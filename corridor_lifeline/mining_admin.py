"""Local demo database seed/backup/restore. Restore never overwrites a file."""
import argparse
import hashlib
import json
from pathlib import Path
import sqlite3
from .mining_server import Store
from .mining_domain import Domain
from .sqlite_backup import BackupError, backup_database


def copy_database(source, target):
    source, target = Path(source).absolute(), Path(target).absolute()
    if not source.is_file() or target.exists() or target.is_symlink():
        raise ValueError('Source must exist and destination must not exist')
    target.parent.mkdir(parents=True, exist_ok=True)
    backup_database(source, target)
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
    except (ValueError, OSError, sqlite3.Error, BackupError) as exc:
        parser.exit(1, 'Database operation failed: ' + str(exc) + '\n')


if __name__ == '__main__':
    main()
