"""Local demo database seed/backup/restore. Restore never overwrites a file."""
import argparse
import hashlib
import json
from pathlib import Path
import sqlite3
from .mining_server import Store
from .mining_domain import Domain


def copy_database(source, target):
    source, target = Path(source).resolve(), Path(target).resolve()
    if not source.is_file() or target.exists():
        raise ValueError('Source must exist and destination must not exist')
    target.parent.mkdir(parents=True, exist_ok=True)
    target.touch(mode=0o600, exist_ok=False)
    try:
        with sqlite3.connect(source.as_uri() + '?mode=ro', uri=True) as src, sqlite3.connect(target) as dst:
            src.backup(dst)
            if dst.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise ValueError('Database integrity check failed')
    except Exception:
        target.unlink(missing_ok=True)
        raise
    return {'path': str(target), 'sha256': hashlib.sha256(target.read_bytes()).hexdigest(),
            'integrity': 'ok', 'encrypted': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['seed', 'backup', 'restore'])
    parser.add_argument('--database', type=Path, required=True)
    parser.add_argument('--file', type=Path)
    args = parser.parse_args()
    try:
        if args.command == 'seed':
            records = Domain(Store(args.database)).network()
            print(json.dumps({'status': 'seeded', 'tenant': records['tenant']['id'], 'sites': len(records['sites'])}))
        elif args.file is None:
            parser.error('backup/restore requires --file')
        else:
            source, target = (args.database, args.file) if args.command == 'backup' else (args.file, args.database)
            print(json.dumps(copy_database(source, target)))
    except (ValueError, OSError, sqlite3.Error) as exc:
        parser.exit(1, 'Database operation failed: ' + str(exc) + '\n')


if __name__ == '__main__':
    main()
