#!/usr/bin/env python3
"""Consistent online SQLite backup for Strategy Arena (WAL-safe, owner-only 0600)."""
import argparse
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import sqlite3
import stat
import sys

SH = timezone(timedelta(hours=8), 'Asia/Shanghai')


def backup_db(source: Path, dest_dir: Path, keep_days: int) -> Path:
    if not source.is_file():
        raise FileNotFoundError(f'source database not found: {source}')
    dest_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(dest_dir, 0o700)

    stamp = datetime.now(SH).strftime('%Y%m%d-%H%M%S')
    tmp_path = dest_dir / f'.arena-{stamp}.sqlite3.tmp'
    final_path = dest_dir / f'arena-{stamp}.sqlite3'

    fd = os.open(tmp_path, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
    os.close(fd)
    try:
        src = sqlite3.connect(f'{source.resolve().as_uri()}?mode=ro', uri=True, timeout=30)
        try:
            dst = sqlite3.connect(tmp_path, timeout=30)
            try:
                src.backup(dst)
            finally:
                dst.close()
        finally:
            src.close()
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, final_path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise

    if keep_days > 0:
        cutoff_ts = (datetime.now(SH) - timedelta(days=keep_days)).timestamp()
        for old in dest_dir.glob('arena-*.sqlite3'):
            if old != final_path and old.stat().st_mtime < cutoff_ts:
                old.unlink(missing_ok=True)
    return final_path


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', default=os.environ.get('ARENA_DB', '/var/lib/strategy-arena/arena.sqlite3'))
    parser.add_argument('--out', required=True, help='owner-only backup directory')
    parser.add_argument('--keep-days', type=int, default=14, help='prune backups older than N days (0 disables)')
    opts = parser.parse_args(argv)
    source = Path(opts.db)
    try:
        os.umask(0o007 if stat.S_IMODE(source.stat().st_mode) == 0o660 else 0o077)
        path = backup_db(source, Path(opts.out), opts.keep_days)
    except Exception as exc:
        print(f'backup failed: {exc}', file=sys.stderr)
        return 1
    print(f'backup created: {path}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
