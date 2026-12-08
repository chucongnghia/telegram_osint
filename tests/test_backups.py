"""Encrypted backup fixtures are private, temporary and entirely offline."""
from contextlib import closing, redirect_stdout, redirect_stderr
import importlib.util
import io
import json
import os
from pathlib import Path
import sqlite3
import stat
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from telegram_demo import backups
from telegram_demo.cli import database
from telegram_demo.retention import backup_plan


class BackupPermissionsTests(unittest.TestCase):
    def test_file_permissions_and_symlinks(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / 'secret'
            file.write_text('PRIVATE_PASSPHRASE\n')
            for mode in (0o644, 0o640, 0o601, 0o700):
                file.chmod(mode)
                with self.assertRaises(ValueError):
                    backups.read_passphrase_file(file)
            for mode in (0o600, 0o400):
                file.chmod(mode)
                self.assertEqual(backups.read_passphrase_file(file), 'PRIVATE_PASSPHRASE')
            link = Path(tmp) / 'link'
            link.symlink_to(file)
            with self.assertRaises(OSError):
                backups.read_passphrase_file(link)

    def test_backup_plan_encrypted_and_active_protection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            names = ['a-backup.sqlite3.enc', 'b-backup.sqlite3', 'active-backup.sqlite3.enc']
            for i, name in enumerate(names):
                file = root / name
                file.write_bytes(b'x')
                os.utime(file, (i + 1, i + 1))
            self.assertEqual(set(backup_plan(root, root / names[2], 0)), set(names[:2]))
            self.assertEqual(set(backup_plan(root, root / names[2], 1)), {names[0]})

    def test_passphrase_sources_and_confirmation(self):
        with patch.dict(os.environ, {'TGO_BACKUP_PASSPHRASE': 'env-secret'}):
            self.assertEqual(backups.passphrase(interactive=False), 'env-secret')
        with patch.dict(os.environ, {}, clear=True), patch.object(backups.getpass, 'getpass', side_effect=['one', 'two']):
            self.assertIsNone(backups.passphrase(interactive=False))
            with self.assertRaises(ValueError):
                backups.passphrase(confirm=True)

    def test_missing_dependency_has_vietnamese_error(self):
        import builtins
        real_import = builtins.__import__
        def missing(name, *args, **kwargs):
            if name.startswith('cryptography'):
                raise ImportError()
            return real_import(name, *args, **kwargs)
        with patch('builtins.__import__', side_effect=missing), self.assertRaisesRegex(ValueError, 'cần cryptography'):
            backups._aes()


@unittest.skipUnless(importlib.util.find_spec('cryptography'), 'cryptography chỉ có trong .venv-api')
class EncryptedBackupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root / 'source.sqlite3'
        # Keep committed WAL frames live while snapshotting, and span >2 chunks.
        self.conn = sqlite3.connect(self.db)
        self.addCleanup(self.conn.close)
        self.conn.execute('PRAGMA journal_mode=WAL')
        self.conn.execute('CREATE TABLE evidence(id INTEGER, value BLOB)')
        self.conn.execute('INSERT INTO evidence VALUES(1, randomblob(?))', (2 * backups.CHUNK_SIZE + 800,))
        self.conn.commit()
        self.enc = self.root / 'source-backup.sqlite3.enc'
        backups.create_encrypted_backup(self.db, self.enc, 'secret')

    def test_round_trip_hash_permissions_and_metadata(self):
        header = backups.verify_encrypted_backup(self.enc, 'secret')
        self.assertEqual(header['source'], self.db.name)
        self.assertNotIn(str(self.root), json.dumps(header))
        self.assertEqual(stat.S_IMODE(self.enc.stat().st_mode), 0o600)
        target = self.root / 'restored.sqlite3'
        backups.restore_encrypted_backup(self.enc, target, 'secret')
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
        with closing(sqlite3.connect(target)) as restored:
            self.assertEqual(restored.execute('SELECT * FROM evidence').fetchall(), self.conn.execute('SELECT * FROM evidence').fetchall())
        self.assertEqual(list(self.root.glob('.tgo-*')), [])

    def test_wrong_passphrase_no_plaintext_or_partial_output(self):
        with self.assertRaises(ValueError):
            backups.verify_encrypted_backup(self.enc, 'wrong')
        target = self.root / 'failed.sqlite3'
        with self.assertRaises(ValueError):
            backups.restore_encrypted_backup(self.enc, target, 'wrong')
        self.assertFalse(target.exists())
        self.assertEqual(list(self.root.glob('.tgo-*')), [])

    def test_tamper_truncate_reorder_duplicate_and_header_changes(self):
        raw = self.enc.read_bytes()
        start = raw.index(b'\n', len(backups.MAGIC)) + 1
        frames, offset = [], start
        while offset < len(raw):
            size = struct.unpack('>I', raw[offset:offset + 4])[0]
            end = offset + 5 + 12 + size
            frames.append(raw[offset:end])
            offset = end
        self.assertGreater(len(frames), 3)
        tampered = bytearray(raw)
        tampered[start + 50] ^= 1
        altered_header = raw[:start].replace(b'source.sqlite3', b'change.sqlite3') + raw[start:]
        for name, damaged in {
            'byte': bytes(tampered), 'truncate': raw[:-1], 'whole-final': raw[:-len(frames[-1])],
            'reorder': raw[:start] + b''.join([frames[1], frames[0], *frames[2:]]),
            'duplicate': raw[:start] + b''.join([frames[0], *frames]),
            'header': altered_header, 'trailing': raw + b'x',
        }.items():
            with self.subTest(name=name):
                damaged_path = self.root / f'{name}.enc'
                damaged_path.write_bytes(damaged)
                with self.assertRaises(ValueError):
                    backups.verify_encrypted_backup(damaged_path, 'secret')

    def test_refuse_overwrite_including_symlinks(self):
        before = self.enc.read_bytes()
        with self.assertRaises(FileExistsError):
            backups.create_encrypted_backup(self.db, self.enc, 'secret')
        with self.assertRaises(FileExistsError):
            backups.restore_encrypted_backup(self.enc, self.db, 'secret')
        link = self.root / 'broken'
        link.symlink_to(self.root / 'nonexistent')
        with self.assertRaises(FileExistsError):
            backups.restore_encrypted_backup(self.enc, link, 'secret')
        self.assertEqual(self.enc.read_bytes(), before)

    def test_plaintext_erased_on_encryption_exception(self):
        output = self.root / 'fail.enc'
        real_erase = backups._erase
        seen = []
        def erase(path):
            path = Path(path)
            seen.append(path)
            self.assertEqual(path.parent, output.parent)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            real_erase(path)
        with patch.object(backups, '_key', side_effect=ValueError('injected')), patch.object(backups, '_erase', side_effect=erase):
            with self.assertRaises(ValueError):
                backups.create_encrypted_backup(self.db, output, 'secret')
        self.assertEqual(len(seen), 1)
        self.assertFalse(output.exists())
        self.assertEqual(list(self.root.glob('.tgo-*')), [])

    def test_output_failure_cleans_plaintext_and_verify_never_writes_temp(self):
        class BrokenCipher:
            def __init__(self, key):
                pass
            def encrypt(self, *_):
                raise RuntimeError('injected encryption failure')
        output = self.root / 'partial.enc'
        with patch.object(backups, '_aes', return_value=BrokenCipher):
            with self.assertRaises(RuntimeError):
                backups.create_encrypted_backup(self.db, output, 'secret')
        self.assertFalse(output.exists())
        self.assertEqual(list(self.root.glob('.tgo-*')), [])
        with patch.object(backups.tempfile, 'mkstemp', side_effect=AssertionError('verify must stream')), \
                patch.object(backups.sqlite3, 'connect', side_effect=AssertionError('verify must not open SQLite')):
            backups.verify_encrypted_backup(self.enc, 'secret')

    def test_cli_create_verify_restore_and_all(self):
        secret_file = self.root / 'password'
        secret_file.write_text('secret\n')
        secret_file.chmod(0o600)
        dashboard = self.root / 'dashboard.sqlite3'
        with closing(sqlite3.connect(dashboard)) as conn:
            conn.execute('CREATE TABLE policy(id INTEGER)')
        output, error = io.StringIO(), io.StringIO()
        with patch.object(database, 'DATA_DIR', self.root), redirect_stdout(output), redirect_stderr(error):
            for args in (
                ['backup', str(self.root / 'new'), '--encrypt'],
                ['verify-backup', str(self.enc)],
                ['restore', str(self.enc), str(self.root / 'from-cli.sqlite3')],
                ['backup', '--all', str(self.root / 'all'), '--encrypt'],
            ):
                code = database.main(['--db', str(self.db), *args, '--passphrase-file', str(secret_file)])
                self.assertEqual(code, 0, error.getvalue())
        self.assertTrue((self.root / 'new.sqlite3.enc').exists())
        self.assertEqual(len(list((self.root / 'all').glob('*.sqlite3.enc'))), 2)
        self.assertNotIn('secret', output.getvalue())


if __name__ == '__main__':
    unittest.main()
