"""Per-user auth + tenant isolation core (P0-1, chief-of-staff loop).

Replaces the shared ATLASIQ_ACCESS_TOKEN model for pilot customers: every
pilot user belongs to exactly one tenant (operator), passwords are stored
only as PBKDF2-HMAC-SHA256 hashes, session tokens are stored only as
SHA-256 hashes, and every tenant-scoped access must pass
``require_tenant`` so a tampered URL/id cannot cross tenants.

Stdlib only. HTTP callers must retain Host/Origin/CSRF checks and derive
principals from resolve_session, never from caller-supplied identity fields.
Secrets never leave this module; audit rows record who did what, never
passwords or raw tokens. ``auth_audit`` rows are append-only at the SQLite
level (no-update/no-delete triggers) and hash-chained for tamper evidence.
"""
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import threading
import time
from functools import wraps

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_TENANT_ID_DIGIT_RUN = re.compile(r"\d{9,}")
_DEFAULT_ITERATIONS = 600_000
_SESSION_TTL = 12 * 3600
_MAX_FAILURES = 5
_LOCK_SECONDS = 900
_MAX_PASSWORD_BYTES = 4096
_CODE_TTL_SECONDS = 600  # 10 minutes
_CODE_MAX_ATTEMPTS = 5
_CODE_RESEND_COOLDOWN_SECONDS = 60
_CODE_ISSUE_WINDOW_SECONDS = 900
_CODE_MAX_ISSUES_PER_WINDOW = 3
_CODE_PURPOSES = ('email_confirmation', 'password_reset')


def _synchronized(method):
    """Serialize the shared connection and roll back unexpected failures."""
    @wraps(method)
    def wrapper(self, *args, **kwargs):
        with self._lock:
            try:
                result = method(self, *args, **kwargs)
            except AuthError:
                # Login failures and tenant denials deliberately persist audit
                # and lockout state, while exposing only a controlled error.
                self._db.commit()
                raise
            except Exception:
                self._db.rollback()
                raise
            self._db.commit()
            return result
    return wrapper


def _email(value):
    if not isinstance(value, str) or len(value) > 254:
        return ""
    try:
        value.encode("utf-8")
    except UnicodeError:
        return ""
    return value.strip().lower()


def _password_valid(value):
    try:
        return (isinstance(value, str) and len(value) <= _MAX_PASSWORD_BYTES
                and len(value.encode("utf-8")) <= _MAX_PASSWORD_BYTES)
    except UnicodeError:
        return False


def _new_tenant_id():
    """Return an opaque hex tenant id that opaque PII/phone filters accept.

    Downstream tenant-scoped registries reject phone-like/secret-like text in
    tenant ids (for example a run of 9+ digits). Random 16-hex ids can contain
    such a run; reject those draws rather than changing the format or weakening
    downstream validation. The fallback is unreachable with normal CSPRNG draws
    and still preserves the ``ten_`` prefix/hex alphabet with short chunks.
    """
    for _ in range(64):
        candidate = "ten_" + secrets.token_hex(8)
        if _TENANT_ID_DIGIT_RUN.search(candidate) is None:
            return candidate
    raw = candidate[4:]
    return "ten_" + "a".join(raw[index:index + 4]
                             for index in range(0, len(raw), 4))


class AuthError(Exception):
    """Authentication or tenant-isolation failure (safe to show generically)."""


class AuthRateLimitError(AuthError):
    """A one-time code request exceeded its cooldown/window limit."""


class MailSender:
    """Interface for delivering one-time email codes.

    Production wiring must supply a real implementation only when authorized.
    Tests use a fake in-memory transport recording ``send_code`` calls; this
    module never sends email, opens a socket or includes a provider client.
    The ``code`` parameter is the only plaintext copy and must never be logged
    or persisted by transports.
    """

    def send_code(self, *, to_email, code, purpose, expires_at):
        raise NotImplementedError


class PrivateStoragePathError(ValueError, OSError):
    """Private pilot storage path failure compatible with ValueError/OSError.

    ``prepare_private_directory``/``prepare_private_sqlite`` historically let
    OSError escape to callers that map it to fixed storage errors, while A551
    tightened messages to fixed ValueError text. Inheriting both keeps the
    fixed secret-free message and lets either existing handler contract catch
    it without leaking paths.
    """


def prepare_private_directory(directory):
    """Ensure a private data directory exists with mode 0700; refuse symlinks."""
    path = Path(directory)
    if path.is_symlink():
        raise PrivateStoragePathError(
            "Private data directory must not be a symlink")
    if path.exists():
        if not path.is_dir():
            raise PrivateStoragePathError(
                "Private data path must be a directory")
    else:
        try:
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
        except OSError:
            raise PrivateStoragePathError(
                "Private data directory could not be created") from None
    if path.is_symlink():
        raise PrivateStoragePathError(
            "Private data directory must not be a symlink")
    try:
        info = path.stat()
    except OSError:
        raise PrivateStoragePathError(
            "Private data directory is unavailable") from None
    if info.st_uid != os.geteuid():
        raise PrivateStoragePathError(
            "Private data directory must belong to the service user")
    try:
        os.chmod(path, 0o700)
    except OSError:
        raise PrivateStoragePathError(
            "Private data directory permissions could not be set") from None
    return path


def prepare_private_sqlite(db_path):
    """Pre-create a private SQLite file (0600) with O_NOFOLLOW and symlink refusal.

    The parent directory is forced to 0700 before connect, so the creation-time
    window does not expose password/session/reading files under permissive umasks.
    """
    if str(db_path) == ":memory:":
        return Path(db_path)
    path = Path(db_path)
    if path.is_symlink():
        raise PrivateStoragePathError(
            "Private database path must not be a symlink")
    parent = path.parent
    if parent.is_symlink():
        raise PrivateStoragePathError(
            "Private data directory must not be a symlink")
    prepare_private_directory(parent)
    for suffix in ("-journal", "-wal", "-shm"):
        sidecar = Path(str(path) + suffix)
        if sidecar.is_symlink():
            raise PrivateStoragePathError(
                "Private database sidecar must not be a symlink")
    if os.path.lexists(path):
        info = os.lstat(path)
        if not stat.S_ISREG(info.st_mode):
            raise PrivateStoragePathError(
                "Private database path must be a regular file")
    flags = os.O_CREAT | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags, 0o600)
    except FileExistsError:
        info = os.lstat(path)
        if not stat.S_ISREG(info.st_mode):
            raise PrivateStoragePathError(
                "Private database path must be a regular file") from None
        try:
            os.chmod(path, 0o600)
        except OSError:
            raise PrivateStoragePathError(
                "Private database path could not be secured") from None
    except OSError:
        raise PrivateStoragePathError(
            "Private database path could not be created") from None
    else:
        os.close(fd)
        try:
            os.chmod(path, 0o600)
        except OSError:
            raise PrivateStoragePathError(
                "Private database path could not be secured") from None
    return path


def audit_entry_hash(prev_hash, fields):
    """Deterministic SHA-256 link over one canonical audit row."""
    payload = json.dumps({"prev": prev_hash, "row": fields}, sort_keys=True,
                         separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


AUDIT_GENESIS = "0" * 64


def verify_chain_rows(rows):
    """Verify ordered (id, prev_hash, entry_hash, fields) chain tuples."""
    prev = AUDIT_GENESIS
    expected_id = None
    checked = 0
    for row in rows:
        row_id, prev_hash, entry_hash, fields = row
        if prev_hash != prev:
            return {"ok": False, "checked": checked, "broken_at": row_id, "reason": "prev_hash_mismatch"}
        if expected_id is not None and row_id != expected_id:
            return {"ok": False, "checked": checked, "broken_at": row_id, "reason": "id_gap"}
        if entry_hash != audit_entry_hash(prev, fields):
            return {"ok": False, "checked": checked, "broken_at": row_id, "reason": "entry_hash_mismatch"}
        prev = entry_hash
        expected_id = row_id + 1
        checked += 1
    return {"ok": True, "checked": checked, "broken_at": None, "reason": None}


def _hash_password(password, iterations):
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)
    return f"pbkdf2_sha256${iterations}${salt.hex()}${digest.hex()}"


def _verify_password(password, stored):
    try:
        scheme, iterations, salt_hex, digest_hex = stored.split("$")
        iterations = int(iterations)
        if (scheme != "pbkdf2_sha256" or not 1000 <= iterations <= 2_000_000
                or len(salt_hex) != 32 or len(digest_hex) != 64):
            return False
        candidate = hashlib.pbkdf2_hmac(
            "sha256", password.encode(), bytes.fromhex(salt_hex), int(iterations))
    except (ValueError, AttributeError, TypeError, OverflowError, UnicodeError):
        return False
    return hmac.compare_digest(candidate.hex(), digest_hex)


class TenantAuthStore:
    def __init__(self, db_path, *, iterations=_DEFAULT_ITERATIONS, now=time.time,
                 mail_sender=None):
        if type(iterations) is not int or not 1000 <= iterations <= 2_000_000:
            raise ValueError("iterations must be between 1000 and 2000000")
        if mail_sender is not None and not callable(getattr(mail_sender, "send_code", None)):
            raise ValueError("mail_sender must provide send_code")
        self._iterations = iterations
        self._now = now
        self._mail_sender = mail_sender
        self._dummy_hash = _hash_password("dummy-password-for-timing", iterations)
        self._lock = threading.RLock()
        if str(db_path) != ":memory:":
            # Password/session hashes must not be readable by other local users;
            # pre-create 0600 and force its directory 0700 before connect.
            prepare_private_sqlite(db_path)
        self._db = sqlite3.connect(str(db_path), check_same_thread=False)
        if str(db_path) != ":memory:":
            os.chmod(db_path, 0o600)
        # Explicit connection durability/integrity settings (A589): keep the
        # default DELETE rollback journal (do not switch to WAL here), set
        # FULL synchronous, explicit 5000ms busy timeout and enforce FKs.
        self._db.execute("PRAGMA busy_timeout=5000")
        self._db.execute("PRAGMA synchronous=FULL")
        self._db.execute("PRAGMA foreign_keys=ON")
        self._db.row_factory = sqlite3.Row
        self._db.executescript("""
            CREATE TABLE IF NOT EXISTS tenants(
                id TEXT PRIMARY KEY, name TEXT NOT NULL, created_at REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS users(
                id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id),
                email TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'member',
                failed_attempts INTEGER NOT NULL DEFAULT 0,
                locked_until REAL NOT NULL DEFAULT 0,
                disabled INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL,
                email_verified INTEGER NOT NULL DEFAULT 1);
            CREATE TABLE IF NOT EXISTS sessions(
                token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
                expires_at REAL NOT NULL, revoked INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS auth_audit(
                id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL,
                event TEXT NOT NULL, user_id TEXT, tenant_id TEXT, detail TEXT,
                prev_hash TEXT NOT NULL DEFAULT '', entry_hash TEXT NOT NULL DEFAULT '');
            CREATE TABLE IF NOT EXISTS auth_codes(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL REFERENCES users(id),
                tenant_id TEXT NOT NULL REFERENCES tenants(id),
                email TEXT NOT NULL,
                purpose TEXT NOT NULL,
                code_hash TEXT NOT NULL,
                created_at REAL NOT NULL,
                expires_at REAL NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0,
                max_attempts INTEGER NOT NULL DEFAULT 5,
                consumed_at REAL,
                invalidated_at REAL);
            CREATE INDEX IF NOT EXISTS idx_auth_codes_lookup
                ON auth_codes(user_id, purpose, id);
        """)
        self._ensure_user_lifecycle_columns()
        self._ensure_audit_chain()
        self._ensure_append_only_triggers()
        self._db.commit()

    def _ensure_append_only_triggers(self):
        """Reject UPDATE/DELETE on the auth audit table at the SQLite level.

        Created after ``_ensure_audit_chain`` so the one-time legacy empty-chain
        backfill on first open can complete; normal appends remain INSERT-only.
        """
        self._db.execute(
            "CREATE TRIGGER IF NOT EXISTS trg_auth_audit_no_update"
            " BEFORE UPDATE ON auth_audit"
            " BEGIN SELECT RAISE(ABORT, 'auth_audit is append-only'); END")
        self._db.execute(
            "CREATE TRIGGER IF NOT EXISTS trg_auth_audit_no_delete"
            " BEFORE DELETE ON auth_audit"
            " BEGIN SELECT RAISE(ABORT, 'auth_audit is append-only'); END")

    def _ensure_user_lifecycle_columns(self):
        columns = {row[1] for row in self._db.execute("PRAGMA table_info(users)")}
        if "disabled" not in columns:
            self._db.execute("ALTER TABLE users ADD COLUMN disabled INTEGER NOT NULL DEFAULT 0")
        if "email_verified" not in columns:
            # Existing/operator-created accounts predate email verification and
            # remain verified; only registration creates an unverified admin.
            self._db.execute(
                "ALTER TABLE users ADD COLUMN email_verified INTEGER NOT NULL DEFAULT 1")

    def _tenant_disabled_locked(self, tenant_id):
        """Fail closed when optional A296 ``tenant_access_state`` is disabled.

        Legacy databases without the table (or without a row for this tenant)
        remain active. Any storage error while reading the state fails closed.
        Caller must hold ``self._lock`` (or inside a synchronized transaction).
        """
        if not isinstance(tenant_id, str) or not tenant_id:
            return True
        try:
            table = self._db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table'"
                " AND name='tenant_access_state'").fetchone()
            if table is None:
                return False
            row = self._db.execute(
                "SELECT status FROM tenant_access_state WHERE tenant_id=?",
                (tenant_id,)).fetchone()
        except sqlite3.Error:
            return True
        if row is None:
            return False
        return row["status"] != "active"

    @staticmethod
    def _audit_fields(row_id, at, event, user_id, tenant_id, detail):
        return [row_id, at, event, user_id, tenant_id, detail]

    def _ensure_audit_chain(self):
        columns = {row[1] for row in self._db.execute("PRAGMA table_info(auth_audit)")}
        if "prev_hash" not in columns:
            self._db.execute("ALTER TABLE auth_audit ADD COLUMN prev_hash TEXT NOT NULL DEFAULT ''")
        if "entry_hash" not in columns:
            self._db.execute("ALTER TABLE auth_audit ADD COLUMN entry_hash TEXT NOT NULL DEFAULT ''")
        rows = self._db.execute(
            "SELECT id,at,event,user_id,tenant_id,detail,prev_hash,entry_hash"
            " FROM auth_audit ORDER BY id ASC").fetchall()
        # Backfill only legacy rows with empty chain fields; never silently
        # repair a populated-but-invalid chain (tampering must remain detectable).
        if not any(not row["prev_hash"] or not row["entry_hash"] for row in rows):
            return
        prev = AUDIT_GENESIS
        for row in rows:
            if row["prev_hash"] and row["entry_hash"]:
                prev = row["entry_hash"]
                continue
            fields = self._audit_fields(row["id"], row["at"], row["event"],
                                        row["user_id"], row["tenant_id"], row["detail"])
            expected = audit_entry_hash(prev, fields)
            self._db.execute(
                "UPDATE auth_audit SET prev_hash=?, entry_hash=? WHERE id=?",
                (prev, expected, row["id"]))
            prev = expected

    def _append_audit(self, event, user_id=None, tenant_id=None, detail=""):
        # Must run inside the caller's serialized transaction.
        last = self._db.execute(
            "SELECT id, entry_hash FROM auth_audit ORDER BY id DESC LIMIT 1").fetchone()
        next_id = (last["id"] + 1) if last else 1
        prev = last["entry_hash"] if last and last["entry_hash"] else AUDIT_GENESIS
        at = self._now()
        clean_detail = (detail or "")[:200]
        fields = self._audit_fields(next_id, at, event, user_id, tenant_id, clean_detail)
        entry_hash = audit_entry_hash(prev, fields)
        self._db.execute(
            "INSERT INTO auth_audit(id,at,event,user_id,tenant_id,detail,prev_hash,entry_hash)"
            " VALUES(?,?,?,?,?,?,?,?)",
            (next_id, at, event, user_id, tenant_id, clean_detail, prev, entry_hash))
        return next_id

    def _audit(self, event, user_id=None, tenant_id=None, detail=""):
        return self._append_audit(event, user_id, tenant_id, detail)

    def verify_audit_chain(self):
        """Verify the full auth audit hash chain (rows ordered by id)."""
        with self._lock:
            rows = self._db.execute(
                "SELECT id,at,event,user_id,tenant_id,detail,prev_hash,entry_hash"
                " FROM auth_audit ORDER BY id ASC").fetchall()
        tuples = [(row["id"], row["prev_hash"], row["entry_hash"],
                   self._audit_fields(row["id"], row["at"], row["event"],
                                      row["user_id"], row["tenant_id"], row["detail"]))
                  for row in rows]
        return verify_chain_rows(tuples)

    @_synchronized
    def create_tenant(self, name):
        if not isinstance(name, str) or not name.strip() or len(name) > 200:
            raise AuthError("Tenant name is required")
        tenant_id = _new_tenant_id()
        self._db.execute("INSERT INTO tenants VALUES(?,?,?)",
                         (tenant_id, name.strip(), self._now()))
        self._audit("tenant_created", tenant_id=tenant_id)
        return tenant_id

    @_synchronized
    def create_user(self, tenant_id, email, password, role="member", *,
                    email_verified=True):
        email = _email(email)
        if not _EMAIL.match(email):
            raise AuthError("A valid email is required")
        if not _password_valid(password) or len(password) < 12:
            raise AuthError("Password must be 12 characters or more and at most 4096 bytes")
        if role not in ("admin", "member"):
            raise AuthError("Unknown role")
        if not isinstance(email_verified, bool):
            raise AuthError("email_verified must be a boolean")
        if not self._db.execute("SELECT 1 FROM tenants WHERE id=?", (tenant_id,)).fetchone():
            raise AuthError("Unknown tenant")
        if self._tenant_disabled_locked(tenant_id):
            raise AuthError("Tenant is not active")
        user_id = "usr_" + secrets.token_hex(8)
        try:
            self._db.execute(
                "INSERT INTO users(id,tenant_id,email,password_hash,role,created_at,"
                " email_verified) VALUES(?,?,?,?,?,?,?)",
                (user_id, tenant_id, email,
                 _hash_password(password, self._iterations), role, self._now(),
                 1 if email_verified else 0))
        except sqlite3.IntegrityError:
            raise AuthError("That email already has an account") from None
        self._audit("user_created", user_id, tenant_id)
        return user_id

    @staticmethod
    def _operator_target(tenant_id, email):
        if (not isinstance(tenant_id, str) or not tenant_id or tenant_id != tenant_id.strip()
                or len(tenant_id) > 200):
            raise AuthError("User not found")
        clean_email = _email(email)
        if not clean_email:
            raise AuthError("User not found")
        return tenant_id, clean_email

    def _revoke_user_sessions_locked(self, user_id):
        cursor = self._db.execute(
            "UPDATE sessions SET revoked=1 WHERE user_id=? AND revoked=0", (user_id,))
        return cursor.rowcount

    def reset_password(self, tenant_id, email, new_password):
        """Operator password reset: change hash, unlock, revoke all user sessions.

        Targets only a user in the supplied tenant; missing and other-tenant
        emails raise the same generic AuthError. PBKDF2 hashing runs before the
        write transaction so no read/write lock is held across the hash.
        """
        if (not isinstance(new_password, str) or not _password_valid(new_password)
                or len(new_password) < 12):
            raise AuthError("Password must be 12 characters or more and at most 4096 bytes")
        tenant_id, email = self._operator_target(tenant_id, email)
        with self._lock:
            target = self._db.execute(
                "SELECT id, tenant_id, email FROM users WHERE tenant_id=? AND email=?",
                (tenant_id, email)).fetchone()
        if target is None:
            raise AuthError("User not found")
        new_hash = _hash_password(new_password, self._iterations)
        with self._lock:
            try:
                self._db.execute("BEGIN IMMEDIATE")
                row = self._db.execute(
                    "SELECT id, tenant_id, email FROM users WHERE id=? AND tenant_id=?",
                    (target["id"], tenant_id)).fetchone()
                if row is None:
                    self._db.rollback()
                    raise AuthError("User not found")
                revoked = self._revoke_user_sessions_locked(row["id"])
                self._db.execute(
                    "UPDATE users SET password_hash=?, failed_attempts=0, locked_until=0"
                    " WHERE id=? AND tenant_id=?",
                    (new_hash, row["id"], row["tenant_id"]))
                self._audit("password_reset", row["id"], row["tenant_id"],
                            detail=json.dumps({"sessions_revoked": revoked}, sort_keys=True))
                self._db.commit()
                return {"status": "password_reset", "user_id": row["id"],
                        "tenant_id": row["tenant_id"], "email": row["email"],
                        "sessions_revoked": revoked}
            except AuthError:
                raise
            except Exception:
                self._db.rollback()
                raise

    def disable_user(self, tenant_id, email):
        """Operator disable: block login generically and revoke all sessions."""
        tenant_id, email = self._operator_target(tenant_id, email)
        with self._lock:
            try:
                self._db.execute("BEGIN IMMEDIATE")
                row = self._db.execute(
                    "SELECT id, tenant_id, email, disabled FROM users WHERE tenant_id=? AND email=?",
                    (tenant_id, email)).fetchone()
                if row is None:
                    self._db.rollback()
                    raise AuthError("User not found")
                already = bool(row["disabled"])
                revoked = self._revoke_user_sessions_locked(row["id"])
                self._db.execute(
                    "UPDATE users SET disabled=1, failed_attempts=0, locked_until=0"
                    " WHERE id=? AND tenant_id=?", (row["id"], row["tenant_id"]))
                self._audit("user_disabled", row["id"], row["tenant_id"],
                            detail=json.dumps({"already_disabled": already,
                                               "sessions_revoked": revoked}, sort_keys=True))
                self._db.commit()
                return {"status": "disabled", "user_id": row["id"],
                        "tenant_id": row["tenant_id"], "email": row["email"],
                        "already_disabled": already, "sessions_revoked": revoked}
            except AuthError:
                raise
            except Exception:
                self._db.rollback()
                raise

    def enable_user(self, tenant_id, email):
        """Operator re-enable: clear disabled/lockout state, keep sessions revoked."""
        tenant_id, email = self._operator_target(tenant_id, email)
        with self._lock:
            try:
                self._db.execute("BEGIN IMMEDIATE")
                row = self._db.execute(
                    "SELECT id, tenant_id, email, disabled FROM users WHERE tenant_id=? AND email=?",
                    (tenant_id, email)).fetchone()
                if row is None:
                    self._db.rollback()
                    raise AuthError("User not found")
                already = not bool(row["disabled"])
                # For a disabled account revoke any residual row so a pre-disable
                # token can never revive; an idempotent enable of an active user
                # must not log that user out.
                revoked = 0 if already else self._revoke_user_sessions_locked(row["id"])
                self._db.execute(
                    "UPDATE users SET disabled=0, failed_attempts=0, locked_until=0"
                    " WHERE id=? AND tenant_id=?", (row["id"], row["tenant_id"]))
                self._audit("user_enabled", row["id"], row["tenant_id"],
                            detail=json.dumps({"already_enabled": already,
                                               "sessions_revoked": revoked}, sort_keys=True))
                self._db.commit()
                return {"status": "enabled", "user_id": row["id"],
                        "tenant_id": row["tenant_id"], "email": row["email"],
                        "already_enabled": already, "sessions_revoked": revoked}
            except AuthError:
                raise
            except Exception:
                self._db.rollback()
                raise

    def _require_mail_sender(self, mail_sender=None):
        sender = self._mail_sender if mail_sender is None else mail_sender
        if sender is None or not callable(getattr(sender, "send_code", None)):
            raise AuthError("Mail sender is not configured")
        return sender

    def _issue_code_locked(self, user_row, purpose, sender):
        """Create, hash, store and deliver one 6-digit code in an open transaction."""
        if purpose not in _CODE_PURPOSES:
            raise ValueError("unknown code purpose")
        if self._tenant_disabled_locked(user_row["tenant_id"]):
            raise AuthError("Email delivery unavailable")
        now = self._now()
        window_start = now - _CODE_ISSUE_WINDOW_SECONDS
        recent = self._db.execute(
            "SELECT created_at FROM auth_codes WHERE user_id=? AND purpose=?"
            " AND created_at>? ORDER BY created_at DESC, id DESC",
            (user_row["id"], purpose, window_start)).fetchall()
        if len(recent) >= _CODE_MAX_ISSUES_PER_WINDOW:
            raise AuthRateLimitError("Too many verification code requests; try again later")
        if recent and now - recent[0]["created_at"] < _CODE_RESEND_COOLDOWN_SECONDS:
            raise AuthRateLimitError("Too many verification code requests; try again later")
        code = "%06d" % secrets.randbelow(1_000_000)
        code_hash = _hash_password(code, self._iterations)
        expires_at = now + _CODE_TTL_SECONDS
        self._db.execute(
            "UPDATE auth_codes SET invalidated_at=? WHERE user_id=? AND purpose=?"
            " AND consumed_at IS NULL AND invalidated_at IS NULL",
            (now, user_row["id"], purpose))
        self._db.execute(
            "INSERT INTO auth_codes(user_id,tenant_id,email,purpose,code_hash,"
            " created_at,expires_at,attempts,max_attempts)"
            " VALUES(?,?,?,?,?,?,?,0,?)",
            (user_row["id"], user_row["tenant_id"], user_row["email"], purpose,
             code_hash, now, expires_at, _CODE_MAX_ATTEMPTS))
        try:
            sender.send_code(to_email=user_row["email"], code=code,
                             purpose=purpose, expires_at=expires_at)
        except Exception:
            # Caller rolls back the code row/audit; never echo sender details.
            raise AuthError("Email delivery unavailable") from None
        self._audit(
            "email_confirmation_code_issued" if purpose == "email_confirmation"
            else "password_reset_code_issued",
            user_row["id"], user_row["tenant_id"],
            detail=json.dumps({"purpose": purpose,
                               "expires_in_seconds": _CODE_TTL_SECONDS},
                              sort_keys=True))
        return expires_at

    def _check_code_locked(self, email, code, purpose, tenant_id, now):
        """Validate one active code; failed attempts persist before AuthError."""
        invalid = ("Invalid or expired verification code"
                   if purpose == "email_confirmation"
                   else "Invalid or expired password reset code")
        user = self._db.execute(
            "SELECT * FROM users WHERE email=?", (email,)).fetchone()
        candidate = (code if isinstance(code, str)
                     and re.fullmatch(r"[0-9]{6}", code) else "")
        if user is None:
            _verify_password(candidate, self._dummy_hash)
            raise AuthError(invalid)
        if tenant_id is not None and user["tenant_id"] != tenant_id:
            _verify_password(candidate, self._dummy_hash)
            raise AuthError(invalid)
        if user["disabled"] or self._tenant_disabled_locked(user["tenant_id"]):
            _verify_password(candidate, self._dummy_hash)
            raise AuthError(invalid)
        code_row = self._db.execute(
            "SELECT * FROM auth_codes WHERE user_id=? AND purpose=?"
            " AND consumed_at IS NULL AND invalidated_at IS NULL"
            " ORDER BY id DESC LIMIT 1", (user["id"], purpose)).fetchone()
        if code_row is None:
            raise AuthError(invalid)
        if now >= code_row["expires_at"]:
            self._db.execute(
                "UPDATE auth_codes SET invalidated_at=? WHERE id=?",
                (now, code_row["id"]))
            self._audit(
                "code_verification_failed", user["id"], user["tenant_id"],
                detail=json.dumps({"purpose": purpose, "reason": "expired"},
                                  sort_keys=True))
            raise AuthError(invalid)
        if code_row["attempts"] >= code_row["max_attempts"]:
            self._audit(
                "code_verification_failed", user["id"], user["tenant_id"],
                detail=json.dumps({"purpose": purpose, "reason": "attempt_limit"},
                                  sort_keys=True))
            raise AuthError(invalid)
        if not _verify_password(candidate, code_row["code_hash"]):
            attempts = code_row["attempts"] + 1
            invalidated_at = (now if attempts >= code_row["max_attempts"]
                              else code_row["invalidated_at"])
            self._db.execute(
                "UPDATE auth_codes SET attempts=?, invalidated_at=? WHERE id=?",
                (attempts, invalidated_at, code_row["id"]))
            self._audit(
                "code_verification_failed", user["id"], user["tenant_id"],
                detail=json.dumps({"purpose": purpose, "attempts": attempts},
                                  sort_keys=True))
            raise AuthError(invalid)
        return user, code_row

    def register_tenant(self, name, admin_email, password, *, mail_sender=None):
        """Company self-registration: tenant + unverified admin + email code.

        The raw 6-digit code is passed only to the configured mail sender
        interface; SQLite stores a salted PBKDF2 hash (10-minute expiry).
        A mail delivery failure rolls back tenant/user/code creation.
        """
        if not isinstance(name, str) or not name.strip() or len(name) > 200:
            raise AuthError("Tenant name is required")
        tenant_name = name.strip()
        email = _email(admin_email)
        if not _EMAIL.match(email):
            raise AuthError("A valid email is required")
        if not _password_valid(password) or len(password) < 12:
            raise AuthError("Password must be 12 characters or more and at most 4096 bytes")
        sender = self._require_mail_sender(mail_sender)
        password_hash = _hash_password(password, self._iterations)
        with self._lock:
            try:
                self._db.execute("BEGIN IMMEDIATE")
                if self._db.execute(
                        "SELECT 1 FROM users WHERE email=?", (email,)).fetchone():
                    self._db.rollback()
                    raise AuthError("That email already has an account")
                now = self._now()
                tenant_id = _new_tenant_id()
                user_id = "usr_" + secrets.token_hex(8)
                self._db.execute(
                    "INSERT INTO tenants(id,name,created_at) VALUES(?,?,?)",
                    (tenant_id, tenant_name, now))
                self._db.execute(
                    "INSERT INTO users(id,tenant_id,email,password_hash,role,"
                    " created_at,email_verified) VALUES(?,?,?,?,?,?,0)",
                    (user_id, tenant_id, email, password_hash, "admin", now))
                self._audit("tenant_registered", user_id, tenant_id,
                            detail=json.dumps({"role": "admin"}, sort_keys=True))
                user_row = {"id": user_id, "tenant_id": tenant_id, "email": email}
                self._issue_code_locked(user_row, "email_confirmation", sender)
                self._db.commit()
            except AuthError:
                self._db.rollback()
                raise
            except sqlite3.IntegrityError:
                self._db.rollback()
                raise AuthError("That email already has an account") from None
            except Exception:
                self._db.rollback()
                raise
        return {"status": "pending_email_confirmation", "tenant_id": tenant_id,
                "tenant_name": tenant_name, "user_id": user_id, "email": email,
                "role": "admin", "email_verified": False,
                "verification_required": True,
                "code_expires_in_seconds": _CODE_TTL_SECONDS}

    def verify_email_code(self, email, code, *, tenant_id=None):
        """Confirm an unverified admin's 6-digit email code."""
        clean_email = _email(email)
        if not _EMAIL.match(clean_email):
            raise AuthError("A valid email is required")
        with self._lock:
            try:
                self._db.execute("BEGIN IMMEDIATE")
                now = self._now()
                user, code_row = self._check_code_locked(
                    clean_email, code, "email_confirmation", tenant_id, now)
                self._db.execute(
                    "UPDATE auth_codes SET consumed_at=? WHERE id=?",
                    (now, code_row["id"]))
                self._db.execute(
                    "UPDATE auth_codes SET invalidated_at=? WHERE user_id=?"
                    " AND purpose=? AND id<>? AND consumed_at IS NULL"
                    " AND invalidated_at IS NULL",
                    (now, user["id"], "email_confirmation", code_row["id"]))
                self._db.execute(
                    "UPDATE users SET email_verified=1 WHERE id=? AND tenant_id=?",
                    (user["id"], user["tenant_id"]))
                self._audit("email_verified", user["id"], user["tenant_id"])
                self._db.commit()
                return {"status": "email_verified", "user_id": user["id"],
                        "tenant_id": user["tenant_id"], "email": user["email"],
                        "email_verified": True}
            except AuthError:
                # Wrong/expired attempts and their audit rows stay recorded.
                self._db.commit()
                raise
            except Exception:
                self._db.rollback()
                raise

    def resend_email_confirmation(self, email, *, mail_sender=None, tenant_id=None):
        """Issue a fresh confirmation code within cooldown/window limits.

        Unknown, already-verified, disabled or cross-tenant targets get the
        same generic response without sending mail or changing state.
        """
        clean_email = _email(email)
        if not _EMAIL.match(clean_email):
            raise AuthError("A valid email is required")
        sender = self._require_mail_sender(mail_sender)
        generic = {"status": "code_sent",
                   "code_expires_in_seconds": _CODE_TTL_SECONDS}
        with self._lock:
            try:
                self._db.execute("BEGIN IMMEDIATE")
                row = self._db.execute(
                    "SELECT * FROM users WHERE email=?", (clean_email,)).fetchone()
                if (row is None or row["email_verified"] or row["disabled"]
                        or self._tenant_disabled_locked(row["tenant_id"])
                        or (tenant_id is not None and row["tenant_id"] != tenant_id)):
                    self._db.commit()
                    return generic
                self._issue_code_locked(row, "email_confirmation", sender)
                self._db.commit()
                return generic
            except Exception:
                self._db.rollback()
                raise

    def request_password_reset_code(self, email, *, mail_sender=None, tenant_id=None):
        """Email a 6-digit password-reset code; response never reveals accounts."""
        clean_email = _email(email)
        if not _EMAIL.match(clean_email):
            raise AuthError("A valid email is required")
        sender = self._require_mail_sender(mail_sender)
        generic = {"status": "code_sent",
                   "code_expires_in_seconds": _CODE_TTL_SECONDS}
        with self._lock:
            try:
                self._db.execute("BEGIN IMMEDIATE")
                row = self._db.execute(
                    "SELECT * FROM users WHERE email=?", (clean_email,)).fetchone()
                if (row is None or row["disabled"]
                        or self._tenant_disabled_locked(row["tenant_id"])
                        or (tenant_id is not None and row["tenant_id"] != tenant_id)):
                    self._db.commit()
                    return generic
                self._issue_code_locked(row, "password_reset", sender)
                self._db.commit()
                return generic
            except Exception:
                self._db.rollback()
                raise

    def confirm_password_reset_code(self, email, code, new_password, *,
                                    tenant_id=None):
        """Reset password with a valid emailed code; revoke all sessions."""
        clean_email = _email(email)
        if not _EMAIL.match(clean_email):
            raise AuthError("A valid email is required")
        if not _password_valid(new_password) or len(new_password) < 12:
            raise AuthError("Password must be 12 characters or more and at most 4096 bytes")
        new_hash = _hash_password(new_password, self._iterations)
        with self._lock:
            try:
                self._db.execute("BEGIN IMMEDIATE")
                now = self._now()
                user, code_row = self._check_code_locked(
                    clean_email, code, "password_reset", tenant_id, now)
                revoked = self._revoke_user_sessions_locked(user["id"])
                self._db.execute(
                    "UPDATE auth_codes SET consumed_at=? WHERE id=?",
                    (now, code_row["id"]))
                self._db.execute(
                    "UPDATE auth_codes SET invalidated_at=? WHERE user_id=?"
                    " AND id<>? AND consumed_at IS NULL"
                    " AND invalidated_at IS NULL",
                    (now, user["id"], code_row["id"]))
                self._db.execute(
                    "UPDATE users SET password_hash=?, failed_attempts=0,"
                    " locked_until=0, email_verified=1 WHERE id=? AND tenant_id=?",
                    (new_hash, user["id"], user["tenant_id"]))
                self._audit(
                    "password_reset_completed", user["id"], user["tenant_id"],
                    detail=json.dumps({"sessions_revoked": revoked,
                                       "via": "email_code"}, sort_keys=True))
                self._db.commit()
                return {"status": "password_reset", "user_id": user["id"],
                        "tenant_id": user["tenant_id"], "email": user["email"],
                        "email_verified": True, "sessions_revoked": revoked}
            except AuthError:
                # Wrong/expired attempts and their audit rows stay recorded.
                self._db.commit()
                raise
            except Exception:
                self._db.rollback()
                raise

    # Explicit route-style aliases for backend callers.
    register = register_tenant
    confirm_email = verify_email_code
    resend_verification = resend_email_confirmation
    request_password_reset = request_password_reset_code
    reset_password_with_code = confirm_password_reset_code

    def authenticate(self, email, password):
        """Return (session_token, principal) or raise AuthError generically.

        PBKDF2 verification runs outside the store lock and SQLite write
        transaction; the lockout/session update re-reads the user row inside
        BEGIN IMMEDIATE so concurrent failures cannot bypass the lockout.
        """
        email = _email(email)
        if not _password_valid(password):
            password = ""
        with self._lock:
            row = self._db.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
            if row is None:
                stored = self._dummy_hash
                user_id = None
            elif (row["disabled"] or not row["email_verified"]
                  or self._tenant_disabled_locked(row["tenant_id"])):
                # Equalize work with the dummy hash; never verify a disabled,
                # unverified or tenant-disabled account's real hash.
                stored = self._dummy_hash
                user_id = row["id"]
            else:
                stored = row["password_hash"]
                user_id = row["id"]
        # CPU-expensive verification outside the shared lock/write transaction.
        verified = _verify_password(password or "", stored)
        with self._lock:
            try:
                self._db.execute("BEGIN IMMEDIATE")
                current = (self._db.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
                           if user_id is not None else None)
                if current is None:
                    self._audit("login_failed", detail="unknown_email")
                    self._db.commit()
                    raise AuthError("Invalid email or password")
                if (current["disabled"] or not current["email_verified"]
                        or self._tenant_disabled_locked(current["tenant_id"])):
                    # Generic failure, no lockout mutation, no enumeration in
                    # the exception/response; audit uses a neutral detail.
                    self._audit("login_failed", current["id"], current["tenant_id"],
                                detail="credentials_rejected")
                    self._db.commit()
                    raise AuthError("Invalid email or password")
                if current["locked_until"] > self._now():
                    self._audit("login_locked", current["id"], current["tenant_id"])
                    self._db.commit()
                    raise AuthError("Account temporarily locked; try again later")
                if not verified or current["password_hash"] != stored:
                    failures = current["failed_attempts"] + 1
                    locked_until = self._now() + _LOCK_SECONDS if failures >= _MAX_FAILURES else 0
                    self._db.execute(
                        "UPDATE users SET failed_attempts=?, locked_until=? WHERE id=?",
                        (0 if locked_until else failures, locked_until, current["id"]))
                    self._audit("login_failed", current["id"], current["tenant_id"])
                    self._db.commit()
                    raise AuthError("Invalid email or password")
                self._db.execute(
                    "UPDATE users SET failed_attempts=0, locked_until=0 WHERE id=?",
                    (current["id"],))
                token = secrets.token_urlsafe(32)
                self._db.execute(
                    "INSERT INTO sessions VALUES(?,?,?,0)",
                    (hashlib.sha256(token.encode()).hexdigest(), current["id"],
                     self._now() + _SESSION_TTL))
                self._audit("login_succeeded", current["id"], current["tenant_id"])
                self._db.commit()
                principal = self._principal(current)
            except AuthError:
                raise
            except Exception:
                self._db.rollback()
                raise
        return token, principal

    @staticmethod
    def _principal(row):
        return {"user_id": row["id"], "tenant_id": row["tenant_id"],
                "email": row["email"], "role": row["role"]}

    @_synchronized
    def resolve_session(self, token):
        if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            raise AuthError("Not signed in")
        row = self._db.execute(
            "SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id"
            " WHERE s.token_hash=? AND s.revoked=0 AND s.expires_at>? AND u.disabled=0"
            " AND u.email_verified=1",
            (hashlib.sha256(token.encode()).hexdigest(), self._now())).fetchone()
        if row is None or self._tenant_disabled_locked(row["tenant_id"]):
            raise AuthError("Session expired or revoked")
        return self._principal(row)

    @_synchronized
    def revoke_session(self, token):
        if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            return
        row = self._db.execute(
            "SELECT u.id,u.tenant_id FROM sessions s JOIN users u ON u.id=s.user_id"
            " WHERE s.token_hash=? AND s.revoked=0",
            (hashlib.sha256(token.encode()).hexdigest(),)).fetchone()
        self._db.execute(
            "UPDATE sessions SET revoked=1 WHERE token_hash=?",
            (hashlib.sha256((token or "").encode()).hexdigest(),))
        if row:
            self._audit("session_revoked", row["id"], row["tenant_id"])

    @_synchronized
    def require_tenant(self, principal, tenant_id):
        """The isolation guard: call before touching any tenant-scoped record."""
        principal = principal if isinstance(principal, dict) else {}
        user = self._db.execute(
            "SELECT tenant_id, disabled, email_verified FROM users WHERE id=?",
            (principal.get("user_id"),)).fetchone()
        if (not tenant_id or principal.get("tenant_id") != tenant_id
                or user is None or user["tenant_id"] != tenant_id or user["disabled"]
                or not user["email_verified"]
                or self._tenant_disabled_locked(tenant_id)):
            self._audit("tenant_access_denied",
                        (principal or {}).get("user_id"),
                        (principal or {}).get("tenant_id"),
                        detail="tenant_scope_mismatch")
            raise AuthError("Not found")  # never confirm another tenant exists
        return principal

    @_synchronized
    def audit_for_tenant(self, tenant_id, limit=100):
        """Internal API: caller must authorize tenant_id with require_tenant."""
        try:
            limit = max(1, min(int(limit), 500))
        except (ValueError, TypeError, OverflowError):
            limit = 100
        rows = self._db.execute(
            "SELECT at,event,user_id,tenant_id,detail FROM auth_audit"
            " WHERE tenant_id=? ORDER BY id DESC LIMIT ?", (tenant_id, limit)).fetchall()
        return [dict(row) for row in rows]

    def close(self):
        with self._lock:
            self._db.close()


AUTH_ROUTES = {
    ("POST", "/api/auth/register"): "register_tenant",
    ("POST", "/api/auth/verify-email"): "verify_email_code",
    ("POST", "/api/auth/resend-verification"): "resend_email_confirmation",
    ("POST", "/api/auth/password-reset/request"): "request_password_reset_code",
    ("POST", "/api/auth/password-reset/confirm"): "confirm_password_reset_code",
}


def dispatch_auth_route(store, method, path, payload=None, *, mail_sender=None):
    """Transport-neutral backend route dispatch for the auth flows.

    Returns ``(http_status, public_body)``. No raw code/password/token is
    ever included in the returned body or error. HTTP server wiring can call
    this from a future route layer; this module performs no network calls.
    """
    if (not isinstance(method, str) or not isinstance(path, str)
            or (method.upper(), path) not in AUTH_ROUTES):
        return 404, {"error": "Not found"}
    if not isinstance(payload, dict):
        return 400, {"error": "Invalid request"}
    action = AUTH_ROUTES[(method.upper(), path)]
    try:
        if action == "register_tenant":
            result = store.register_tenant(
                payload.get("name"), payload.get("email"),
                payload.get("password"), mail_sender=mail_sender)
            return 201, result
        if action == "verify_email_code":
            result = store.verify_email_code(
                payload.get("email"), payload.get("code"),
                tenant_id=payload.get("tenant_id"))
            return 200, result
        if action == "resend_email_confirmation":
            result = store.resend_email_confirmation(
                payload.get("email"), mail_sender=mail_sender,
                tenant_id=payload.get("tenant_id"))
            return 200, result
        if action == "request_password_reset_code":
            result = store.request_password_reset_code(
                payload.get("email"), mail_sender=mail_sender,
                tenant_id=payload.get("tenant_id"))
            return 200, result
        result = store.confirm_password_reset_code(
            payload.get("email"), payload.get("code"),
            payload.get("new_password"), tenant_id=payload.get("tenant_id"))
        return 200, result
    except AuthRateLimitError as exc:
        return 429, {"error": str(exc)}
    except AuthError as exc:
        return 400, {"error": str(exc)}
    except Exception:
        return 500, {"error": "Authentication service unavailable"}
