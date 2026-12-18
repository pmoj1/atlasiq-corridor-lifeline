"""Offline reachable-Git-blob pattern scan. Never print matching content.

Not a credential validity check or security clearance. No worktree data is read.
Database/archive/media blobs and oversized/binary content are excluded explicitly.
"""
from collections import Counter
import json
from pathlib import PurePosixPath
import re
import subprocess


PATTERNS = {
    "aws_access_key_id": re.compile(rb"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    "github_token": re.compile(rb"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})"),
    "openai_style_token": re.compile(rb"\bsk-[A-Za-z0-9_-]{16,}"),
    "private_key_header": re.compile(rb"-----BEGIN (?:RSA |EC |DSA |OPENSSH |ENCRYPTED )?PRIVATE KEY-----"),
    "literal_secret_assignment": re.compile(
        rb"""(?i)\b(?:api_key|access_token|secret_key|password)\s*[:=]\s*["']([^"'\r\n]{16,})["']"""
    ),
}
EXCLUDED = {
    ".db", ".db3", ".sqlite", ".sqlite3", ".wal", ".shm",
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".pdf",
    ".zip", ".gz", ".tgz", ".tar", ".dmg", ".mp4", ".mp3",
    ".woff", ".woff2", ".ttf", ".icns", ".pyc",
}
MAX_BYTES = 2 * 1024 * 1024


def git(*args):
    return subprocess.check_output(["git", *args], stderr=subprocess.DEVNULL)


def main():
    objects = {}
    for line in git("rev-list", "--objects", "--all").splitlines():
        oid, _, path = line.partition(b" ")
        objects[oid] = path.decode("utf-8", errors="replace")
    metadata = subprocess.run(
        ["git", "cat-file", "--batch-check=%(objectname) %(objecttype) %(objectsize)"],
        input=b"\n".join(objects) + b"\n", stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, check=True,
    ).stdout
    counts = Counter()
    findings = []
    with subprocess.Popen(["git", "cat-file", "--batch"], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as reader:
        try:
            for line in metadata.splitlines():
                oid, kind, size = line.split()
                counts["reachable_" + kind.decode()] += 1
                if kind != b"blob":
                    continue
                path = objects[oid]
                suffix = PurePosixPath(path.lower()).suffix
                if suffix in EXCLUDED or path.lower().endswith(("-wal", "-shm", "-journal")):
                    counts["excluded_extension"] += 1
                    continue
                if int(size) > MAX_BYTES:
                    counts["excluded_oversize"] += 1
                    continue
                reader.stdin.write(oid + b"\n")
                reader.stdin.flush()
                header = reader.stdout.readline().split()
                if len(header) != 3 or header[1] != b"blob":
                    raise RuntimeError("Unexpected Git object response")
                content = reader.stdout.read(int(header[2]))
                if reader.stdout.read(1) != b"\n":
                    raise RuntimeError("Unexpected Git object framing")
                if b"\0" in content:
                    counts["excluded_binary"] += 1
                    continue
                try:
                    content.decode("utf-8")
                except UnicodeDecodeError:
                    counts["excluded_non_utf8"] += 1
                    continue
                counts["scanned_text_blobs"] += 1
                for rule, pattern in PATTERNS.items():
                    matches = list(pattern.finditer(content))
                    if not matches:
                        continue
                    fixture_like = 0
                    if rule == "openai_style_token" and path == "tests/test_mining_credentials.py":
                        fixture_like = sum(
                            match.group().startswith((b"sk-test", b"sk-repl"))
                            for match in matches
                        )
                    findings.append({
                        "path": path, "blob": oid.decode(), "rule": rule,
                        "count": len(matches), "known_fixture_prefix_count": fixture_like,
                    })
        finally:
            reader.stdin.close()
            reader.wait()
    print(json.dumps({
        "scope": "unique objects reachable from local refs via git rev-list --objects --all",
        "head": git("rev-parse", "HEAD").decode().strip(),
        "shallow": git("rev-parse", "--is-shallow-repository").decode().strip(),
        "ref_count": len(git("for-each-ref", "--format=%(refname)").splitlines()),
        "counts": dict(sorted(counts.items())),
        "max_blob_bytes": MAX_BYTES,
        "findings": findings,
        "limitations": [
            "No fetch; remote-only, dangling, reflog-only, LFS payloads and submodule contents not covered.",
            "No worktree scan. One representative path per unique blob; not every historical alias.",
            "Excluded database/media/archive extensions, blobs over size limit, binary/non-UTF8 content.",
            "Pattern candidates are not verified secrets; fixture prefixes are contextual labels only.",
            "No entropy, arbitrary PII, encoded-secret, generic password or provider validity clearance.",
        ],
    }, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        # Avoid raw exception text/tracebacks, which may contain source content.
        raise SystemExit("Redacted history scan failed; no content emitted")
