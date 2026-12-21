"""Streaming, authenticated SQLite backups. Secrets never enter argv or metadata.

TGOBK1 framing: magic, one UTF-8 JSON line, then records containing big-endian
u32 ciphertext length, u8 final flag, 12-byte nonce and ciphertext (including
the 16-byte GCM tag). AAD is the exact magic/header plus u64 index/u8 final.
The last record authenticates an empty plaintext; EOF alone never ends a file.
"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import getpass
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import struct
import tempfile

from .private_io import private_directory
from .sqlite_util import readonly_connection

MAGIC = b'TGOBK1\n'
CHUNK_SIZE = 1024 * 1024


def _aes():
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError:
        raise ValueError('Sao lưu mã hóa cần cryptography: dùng .venv-api/bin/python hoặc cài telegram-demo[backup].') from None
    return AESGCM


def read_passphrase_file(path):
    path = Path(path).expanduser().absolute()
    with private_directory(path.parent) as directory:
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o177:
                raise ValueError('File mật khẩu phải là file thường với quyền 0600 hoặc chặt hơn.')
            raw = stream.read(65537)
            if len(raw) > 65536:
                raise ValueError('File mật khẩu quá lớn.')
            value = raw.decode('utf-8').rstrip('\r\n')
            if not value:
                raise ValueError('Mật khẩu sao lưu không được trống.')
            return value


def passphrase(file=None, *, confirm=False, interactive=True):
    if file:
        return read_passphrase_file(file)
    value = os.environ.get('TGO_BACKUP_PASSPHRASE')
    if value:
        return value
    if not interactive:
        return None
    value = getpass.getpass('Mật khẩu sao lưu: ')
    if not value or (confirm and value != getpass.getpass('Nhập lại mật khẩu: ')):
        raise ValueError('Mật khẩu trống hoặc xác nhận không khớp.')
    return value


def _key(secret, salt):
    if not isinstance(secret, str) or not secret:
        raise ValueError('Cần mật khẩu sao lưu.')
    return hashlib.scrypt(secret.encode('utf-8'), salt=salt, n=2**15, r=8, p=1,
                          dklen=32, maxmem=128 * 1024 * 1024)


def _erase(path):
    """Best effort only: flash, CoW, and filesystem snapshots may retain blocks."""
    try:
        with open(path, 'r+b') as stream:
            remaining = os.fstat(stream.fileno()).st_size
            block = bytes(CHUNK_SIZE)
            while remaining:
                size = min(remaining, len(block))
                stream.write(block[:size])
                remaining -= size
            stream.flush()
            os.fsync(stream.fileno())
    except OSError:
        pass
    finally:
        Path(path).unlink(missing_ok=True)


def _target(path):
    path = Path(path).expanduser().absolute()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with private_directory(path.parent):
        if os.path.lexists(path):
            raise FileExistsError('Đích phải là file mới; không ghi đè.')
    return path


def create_encrypted_backup(db_path, out_path, passphrase):
    AESGCM = _aes()
    source, target = Path(db_path).expanduser().absolute(), _target(out_path)
    fd, temporary = tempfile.mkstemp(prefix='.tgo-plaintext-', dir=target.parent)
    os.close(fd)
    output_created = False
    try:
        with readonly_connection(source) as conn:
            with closing(sqlite3.connect(temporary)) as dest:
                conn.backup(dest)
                dest.execute('PRAGMA journal_mode=DELETE')
        digest = hashlib.sha256()
        with open(temporary, 'rb') as plain:
            while block := plain.read(CHUNK_SIZE):
                digest.update(block)
        salt = os.urandom(16)
        header = dict(version=1, kdf=dict(name='scrypt', n=2**15, r=8, p=1), salt=salt.hex(),
                      created_at=datetime.now(timezone.utc).isoformat(), source=source.name,
                      plaintext_sha256=digest.hexdigest(), chunk_size=CHUNK_SIZE)
        raw = json.dumps(header, sort_keys=True, separators=(',', ':')).encode() + b'\n'
        aad = MAGIC + raw
        cipher = AESGCM(_key(passphrase, salt))
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        output_created = True
        with os.fdopen(fd, 'wb') as output, open(temporary, 'rb') as plain:
            os.fchmod(output.fileno(), 0o600)
            output.write(aad)
            index = 0
            while True:
                block = plain.read(CHUNK_SIZE)
                final = not block
                nonce = os.urandom(12)
                encrypted = cipher.encrypt(nonce, block, aad + struct.pack('>QB', index, final))
                output.write(struct.pack('>IB', len(encrypted), final) + nonce + encrypted)
                if final:
                    break
                index += 1
            output.flush()
            os.fsync(output.fileno())
        return header
    except BaseException:
        if output_created:
            target.unlink(missing_ok=True)
        raise
    finally:
        for suffix in ('', '-wal', '-shm', '-journal'):
            if os.path.exists(temporary + suffix):
                _erase(temporary + suffix)


def _decrypt(path, secret, output=None):
    AESGCM = _aes()
    try:
        with open(Path(path).expanduser(), 'rb') as stream:
            if stream.read(len(MAGIC)) != MAGIC:
                raise ValueError()
            raw = stream.readline(8193)
            if len(raw) > 8192 or not raw.endswith(b'\n'):
                raise ValueError()
            header = json.loads(raw)
            if (header['version'] != 1 or header['kdf'] != dict(name='scrypt', n=2**15, r=8, p=1)
                    or header['chunk_size'] != CHUNK_SIZE):
                raise ValueError()
            salt = bytes.fromhex(header['salt'])
            if len(salt) != 16:
                raise ValueError()
            cipher, aad = AESGCM(_key(secret, salt)), MAGIC + raw
            digest, index = hashlib.sha256(), 0
            while True:
                frame = stream.read(5)
                if len(frame) != 5:
                    raise ValueError()
                size, final = struct.unpack('>IB', frame)
                if final not in (0, 1) or not 16 <= size <= CHUNK_SIZE + 16:
                    raise ValueError()
                nonce, encrypted = stream.read(12), stream.read(size)
                if len(nonce) != 12 or len(encrypted) != size:
                    raise ValueError()
                block = cipher.decrypt(nonce, encrypted, aad + struct.pack('>QB', index, final))
                if (final and block) or (not final and not block):
                    raise ValueError()
                digest.update(block)
                if output is not None:
                    output.write(block)
                if final:
                    if stream.read(1) or digest.hexdigest() != header['plaintext_sha256']:
                        raise ValueError()
                    return header
                index += 1
    except (ValueError, KeyError, TypeError, UnicodeError, struct.error):
        raise ValueError('Không xác minh được sao lưu: sai mật khẩu hoặc file bị hỏng/cắt cụt.') from None
    except Exception as exc:
        from cryptography.exceptions import InvalidTag
        if isinstance(exc, InvalidTag):
            raise ValueError('Không xác minh được sao lưu: sai mật khẩu hoặc file bị thay đổi.') from None
        raise


def verify_encrypted_backup(path, passphrase):
    return _decrypt(path, passphrase)


def restore_encrypted_backup(path, out_db, passphrase):
    target = _target(out_db)
    fd, temporary = tempfile.mkstemp(prefix='.tgo-restore-', dir=target.parent)
    try:
        with os.fdopen(fd, 'wb') as output:
            header = _decrypt(path, passphrase, output)
            output.flush()
            os.fsync(output.fileno())
        with closing(sqlite3.connect(Path(temporary).as_uri() + '?mode=ro&immutable=1', uri=True)) as conn:
            if conn.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
                raise ValueError('Database khôi phục không vượt qua integrity_check.')
        # Atomic no-clobber publication, even if another process creates target.
        os.link(temporary, target)
        os.unlink(temporary)
        return header
    finally:
        for suffix in ('', '-wal', '-shm', '-journal'):
            if os.path.exists(temporary + suffix):
                _erase(temporary + suffix)
