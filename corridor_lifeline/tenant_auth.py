"""Per-user auth + tenant isolation core (P0-1, chief-of-staff loop).

Replaces the shared ATLASIQ_ACCESS_TOKEN model for pilot customers: every
pilot user belongs to exactly one tenant (operator), passwords are stored
only as PBKDF2-HMAC-SHA256 hashes, session tokens are stored only as
SHA-256 hashes, and every tenant-scoped access must pass
``require_tenant`` so a tampered URL/id cannot cross tenants.

Stdlib only. HTTP callers must retain Host/Origin/CSRF checks and derive
principals from resolve_session, never from caller-supplied identity fields.
Secrets never leave this module; audit rows record who did what, never
passwords or raw tokens.
"""
import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import threading
import time
from functools import wraps

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_DEFAULT_ITERATIONS = 600_000
_SESSION_TTL = 12 * 3600
_MAX_FAILURES = 5
_LOCK_SECONDS = 900
_MAX_PASSWORD_BYTES = 4096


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


class AuthError(Exception):
    """Authentication or tenant-isolation failure (safe to show generically)."""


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
    def __init__(self, db_path, *, iterations=_DEFAULT_ITERATIONS, now=time.time):
        if type(iterations) is not int or not 1000 <= iterations <= 2_000_000:
            raise ValueError("iterations must be between 1000 and 2000000")
        self._iterations = iterations
        self._now = now
        self._dummy_hash = _hash_password("dummy-password-for-timing", iterations)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(db_path, check_same_thread=False)
        if str(db_path) != ":memory:":
            # Password/session hashes must not be readable by other local users.
            os.chmod(db_path, 0o600)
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
                locked_until REAL NOT NULL DEFAULT 0, created_at REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS sessions(
                token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
                expires_at REAL NOT NULL, revoked INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS auth_audit(
                id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL,
                event TEXT NOT NULL, user_id TEXT, tenant_id TEXT, detail TEXT);
        """)
        self._db.commit()

    def _audit(self, event, user_id=None, tenant_id=None, detail=""):
        self._db.execute(
            "INSERT INTO auth_audit(at,event,user_id,tenant_id,detail) VALUES(?,?,?,?,?)",
            (self._now(), event, user_id, tenant_id, detail[:200]))

    @_synchronized
    def create_tenant(self, name):
        if not isinstance(name, str) or not name.strip() or len(name) > 200:
            raise AuthError("Tenant name is required")
        tenant_id = "ten_" + secrets.token_hex(8)
        self._db.execute("INSERT INTO tenants VALUES(?,?,?)",
                         (tenant_id, name.strip(), self._now()))
        self._audit("tenant_created", tenant_id=tenant_id)
        return tenant_id

    @_synchronized
    def create_user(self, tenant_id, email, password, role="member"):
        email = _email(email)
        if not _EMAIL.match(email):
            raise AuthError("A valid email is required")
        if not _password_valid(password) or len(password) < 12:
            raise AuthError("Password must be 12 characters or more and at most 4096 bytes")
        if role not in ("admin", "member"):
            raise AuthError("Unknown role")
        if not self._db.execute("SELECT 1 FROM tenants WHERE id=?", (tenant_id,)).fetchone():
            raise AuthError("Unknown tenant")
        user_id = "usr_" + secrets.token_hex(8)
        try:
            self._db.execute(
                "INSERT INTO users(id,tenant_id,email,password_hash,role,created_at)"
                " VALUES(?,?,?,?,?,?)",
                (user_id, tenant_id, email,
                 _hash_password(password, self._iterations), role, self._now()))
        except sqlite3.IntegrityError:
            raise AuthError("That email already has an account") from None
        self._audit("user_created", user_id, tenant_id)
        return user_id

    @_synchronized
    def authenticate(self, email, password):
        """Return (session_token, principal) or raise AuthError generically."""
        email = _email(email)
        if not _password_valid(password):
            password = ""
        # Protect the read/increment lockout sequence across store instances too.
        self._db.execute("BEGIN IMMEDIATE")
        row = self._db.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        if row is None:
            _verify_password(password, self._dummy_hash)
            self._audit("login_failed", detail="unknown_email")
            raise AuthError("Invalid email or password")
        if row["locked_until"] > self._now():
            _verify_password(password, self._dummy_hash)
            self._audit("login_locked", row["id"], row["tenant_id"])
            raise AuthError("Account temporarily locked; try again later")
        if not _verify_password(password or "", row["password_hash"]):
            failures = row["failed_attempts"] + 1
            locked_until = self._now() + _LOCK_SECONDS if failures >= _MAX_FAILURES else 0
            self._db.execute(
                "UPDATE users SET failed_attempts=?, locked_until=? WHERE id=?",
                (0 if locked_until else failures, locked_until, row["id"]))
            self._audit("login_failed", row["id"], row["tenant_id"])
            raise AuthError("Invalid email or password")
        self._db.execute(
            "UPDATE users SET failed_attempts=0, locked_until=0 WHERE id=?", (row["id"],))
        token = secrets.token_urlsafe(32)
        self._db.execute(
            "INSERT INTO sessions VALUES(?,?,?,0)",
            (hashlib.sha256(token.encode()).hexdigest(), row["id"],
             self._now() + _SESSION_TTL))
        self._audit("login_succeeded", row["id"], row["tenant_id"])
        return token, self._principal(row)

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
            " WHERE s.token_hash=? AND s.revoked=0 AND s.expires_at>?",
            (hashlib.sha256(token.encode()).hexdigest(), self._now())).fetchone()
        if row is None:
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
            "SELECT tenant_id FROM users WHERE id=?", (principal.get("user_id"),)).fetchone()
        if (not tenant_id or principal.get("tenant_id") != tenant_id
                or user is None or user["tenant_id"] != tenant_id):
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
