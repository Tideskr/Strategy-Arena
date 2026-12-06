from datetime import datetime
import os
from pathlib import Path
import runpy
import sqlite3
import stat
import tempfile
import unittest
from unittest.mock import Mock, patch

from arena.store import Store


@unittest.skipUnless(os.name=='posix','POSIX ownership and permissions')
class StorePermissions(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'arena.sqlite3'

    def test_private_mode_remains_owner_only(self):
        with patch.dict(os.environ,{'ARENA_DB_GROUP':''}):
            Store(self.path)
            self.assertEqual(stat.S_IMODE(self.path.stat().st_mode),0o600)
            self.path.chmod(0o660)
            with self.assertRaisesRegex(RuntimeError,'owner-only'):
                Store(self.path)

    def test_shared_database_requires_explicit_group_and_restricted_mode(self):
        import grp
        self.path.touch()
        gid = self.path.stat().st_gid
        group = grp.getgrgid(gid).gr_name
        other_group = next(g.gr_name for g in grp.getgrall() if g.gr_gid!=gid)
        self.path.chmod(0o660)
        with patch.dict(os.environ,{'ARENA_DB_GROUP':other_group}):
            with self.assertRaisesRegex(RuntimeError,'shared database'):
                Store(self.path)
        with patch.dict(os.environ,{'ARENA_DB_GROUP':group}):
            with Store(self.path).tx(True) as db:
                db.execute('INSERT INTO teams(id) VALUES(1)')
                for suffix in ('-wal','-shm'):
                    metadata = Path(str(self.path)+suffix).stat()
                    self.assertEqual(stat.S_IMODE(metadata.st_mode),0o660)
                    self.assertEqual(metadata.st_gid,gid)
            for mode in (0o661,0o670):
                self.path.chmod(mode)
                with self.assertRaisesRegex(RuntimeError,'shared database'):
                    Store(self.path)

    def test_online_backup_reads_wal_and_escapes_source_name(self):
        script=Path(__file__).resolve().parents[1]/'deploy'/'backup-sqlite.py'
        backup_db=runpy.run_path(str(script))['backup_db']
        source=self.path.with_name('arena?#%.sqlite3')
        store=Store(source)
        with store.tx() as hold_wal:
            hold_wal.execute('SELECT COUNT(*) FROM teams').fetchone()
            store.invite(123)
            self.assertTrue(Path(str(source)+'-wal').exists())
            live=backup_db(source,source.parent/'live',0)
        self.assertFalse(Path(str(source)+'-wal').exists())
        idle=backup_db(source,source.parent/'idle',0)
        for path in (live,idle):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode),0o600)
            with sqlite3.connect(path) as backup:
                self.assertEqual(backup.execute('SELECT id FROM teams').fetchone()[0],123)

    def test_two_backups_in_same_second_keep_both_snapshots(self):
        script=Path(__file__).resolve().parents[1]/'deploy'/'backup-sqlite.py'
        backup_db=runpy.run_path(str(script))['backup_db']
        store=Store(self.path)
        out=self.path.parent/'backups'
        with patch.dict(backup_db.__globals__,{'datetime':Mock(now=lambda tz:datetime(2026,11,1,tzinfo=tz))}):
            store.invite(8)
            first=backup_db(self.path,out,0)
            store.invite(9)
            second=backup_db(self.path,out,0)
        self.assertNotEqual(first,second)
        for path, expected in ((first,1),(second,2)):
            with sqlite3.connect(path) as backup:
                self.assertEqual(backup.execute('SELECT COUNT(*) FROM teams').fetchone()[0],expected)
