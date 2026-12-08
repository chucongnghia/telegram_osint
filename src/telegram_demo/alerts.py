"""Opt-in metadata alerts, private configuration and a durable delivery outbox.

Collection databases are always read-only. The sidecar lease covers scanning,
queueing and delivery, including tests. Providers do not offer exactly-once
send: a process death after acceptance and before the receipt can repeat a send.
"""
from __future__ import annotations

from contextlib import closing
from email.message import EmailMessage
import fcntl
import json
import os
from pathlib import Path
import re
import smtplib
import sqlite3
import ssl
import time
from urllib import request
from urllib.parse import urlsplit

from . import incitement, paths, reviews
from .private_io import write_private_json
from .storage import APPLICATION_ID

DEFAULTS = dict(enabled=False, telegram_enabled=False, email_enabled=False,
                chat_ids=[], recipients=[], source_ids=[], min_score=60,
                cooldown_seconds=600, hourly_cap=30, include_snippet=False,
                smtp_host='', smtp_port=587, smtp_security='starttls', smtp_user='', smtp_from='')
SECRET_KEYS = frozenset(('bot_token', 'smtp_password'))
SCHEMA = """
CREATE TABLE IF NOT EXISTS alert_state (
 db_name TEXT PRIMARY KEY, cursor_message_id INTEGER NOT NULL, initial_message_id INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS alert_seen (
 db_name TEXT, message_row_id INTEGER, PRIMARY KEY(db_name,message_row_id));
CREATE TABLE IF NOT EXISTS alert_sources (
 db_name TEXT, source_id INTEGER, last_queued REAL, PRIMARY KEY(db_name,source_id));
CREATE TABLE IF NOT EXISTS alert_pending (
 db_name TEXT, message_row_id INTEGER, source_id INTEGER, title TEXT, kind TEXT, due REAL,
 PRIMARY KEY(db_name,message_row_id));
CREATE TABLE IF NOT EXISTS alert_batches (
 id INTEGER PRIMARY KEY, db_name TEXT, message_row_id INTEGER, payload TEXT, created_at REAL);
CREATE TABLE IF NOT EXISTS alert_log (
 id INTEGER PRIMARY KEY, db_name TEXT NOT NULL, message_row_id INTEGER,
 channel TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('sent','failed','suppressed')),
 error_code TEXT, created_at REAL NOT NULL, sent_at REAL,
 batch_id INTEGER REFERENCES alert_batches(id), destination TEXT,
 attempts INTEGER NOT NULL DEFAULT 0, retry_at REAL);
CREATE INDEX IF NOT EXISTS alert_retry ON alert_log(status,retry_at);
"""


def secrets_path():
    return paths.JSON_DIR / 'dashboard_secrets.json'


def validate_config(config):
    """Reject unknown keys/types with constant errors (never interpolate input)."""
    if not isinstance(config, dict) or set(config) - (set(DEFAULTS) | SECRET_KEYS):
        raise ValueError('Cấu hình cảnh báo không hợp lệ.')
    result = {**DEFAULTS, **config}
    for key in ('enabled', 'telegram_enabled', 'email_enabled', 'include_snippet'):
        if type(result[key]) is not bool:
            raise ValueError('Công tắc cảnh báo phải là true/false.')
    for key, low, high in (('min_score', 0, 100), ('cooldown_seconds', 0, 86400),
                           ('hourly_cap', 1, 10000), ('smtp_port', 1, 65535)):
        if type(result[key]) is not int or not low <= result[key] <= high:
            raise ValueError('Giới hạn cảnh báo không hợp lệ.')
    for key in ('chat_ids', 'recipients', 'source_ids'):
        if not isinstance(result[key], list) or len(result[key]) > 100:
            raise ValueError('Danh sách cảnh báo tối đa 100 mục.')
        result[key] = list(dict.fromkeys(result[key])) if all(isinstance(x, (str, int)) for x in result[key]) else None
        if result[key] is None:
            raise ValueError('Danh sách cảnh báo không hợp lệ.')
    if any(type(x) is not int or x <= 0 for x in result['source_ids']):
        raise ValueError('ID nguồn phải là số nguyên dương.')
    if any(not re.fullmatch(r'-?[0-9]{1,20}|@[A-Za-z][A-Za-z0-9_]{0,31}', str(x)) for x in result['chat_ids']):
        raise ValueError('Chat ID Telegram không hợp lệ.')
    result['chat_ids'] = [str(x) for x in result['chat_ids']]
    for key in ('smtp_host', 'smtp_user', 'smtp_from', *SECRET_KEYS):
        value = result.get(key, '')
        if not isinstance(value, str) or len(value) > 512 or any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise ValueError('Trường cấu hình cảnh báo không hợp lệ.')
    if result.get('bot_token') and not re.fullmatch(r'[0-9]+:[A-Za-z0-9_-]+', result['bot_token']):
        raise ValueError('Bot token không hợp lệ.')
    if any(not isinstance(x, str) or not x for x in result['recipients']):
        raise ValueError('Địa chỉ email không hợp lệ.')
    for address in [*result['recipients'], result['smtp_from']]:
        if address and (not isinstance(address, str) or not re.fullmatch(r'[^\s@<>]+@[^\s@<>]+', address)):
            raise ValueError('Địa chỉ email không hợp lệ.')
    if result['smtp_security'] not in ('ssl', 'starttls'):
        raise ValueError('SMTP cần ssl hoặc starttls.')
    return result


def load_config(path=None):
    try:
        data = json.loads(Path(path or secrets_path()).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return validate_config({})
    if not isinstance(data, dict):
        raise ValueError('File cấu hình không hợp lệ.')
    return validate_config(data.get('alerts', {}))


def save_config(changes, path=None):
    path = Path(path or secrets_path())
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        data = {}
    if not isinstance(data, dict) or not isinstance(changes, dict):
        raise ValueError('File cấu hình không hợp lệ.')
    existing = data.get('alerts', {})
    if not isinstance(existing, dict):
        raise ValueError('File cấu hình không hợp lệ.')
    config = validate_config({**existing, **changes})
    data['alerts'] = config
    write_private_json(path, data, indent=None)
    return config


def public_config(config):
    return {**{key: config[key] for key in DEFAULTS},
            'bot_token_set': bool(config.get('bot_token')),
            'smtp_password_set': bool(config.get('smtp_password'))}


class Transport:
    def send(self, channel, destination, text, config):
        if channel == 'telegram':
            data = json.dumps(dict(chat_id=destination, text=text,
                                   link_preview_options={'is_disabled': True})).encode()
            req = request.Request('https://api.telegram.org/bot' + config['bot_token'] + '/sendMessage',
                                  data=data, headers={'Content-Type': 'application/json'}, method='POST')
            with request.urlopen(req, timeout=15) as response:
                if json.loads(response.read(65536)).get('ok') is not True:
                    raise RuntimeError('provider_rejected')
        elif channel == 'email':
            message = EmailMessage()
            message['From'], message['To'] = config['smtp_from'], destination
            message['Subject'] = 'Cảnh báo: tin mới cần duyệt'
            message.set_content(text)
            context = ssl.create_default_context()
            factory = smtplib.SMTP_SSL if config['smtp_security'] == 'ssl' else smtplib.SMTP
            kwargs = {'timeout': 15}
            if config['smtp_security'] == 'ssl':
                kwargs['context'] = context
            with factory(config['smtp_host'], config['smtp_port'], **kwargs) as client:
                if config['smtp_security'] == 'starttls':
                    client.ehlo()
                    client.starttls(context=context)
                    client.ehlo()
                if config['smtp_user']:
                    client.login(config['smtp_user'], config.get('smtp_password', ''))
                client.send_message(message)


def _clean(value, limit=200):
    return ' '.join(str(value or '').split())[:limit]


def message_payload(row, config):
    title = _clean(row['title'] or row['username'] or str(row['entity_id']))
    username = _clean(row['username'], 64).lstrip('@')
    mid = str(row['message_id'])
    link = f'https://t.me/{username}/{mid}' if re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,31}', username) and mid.isdecimal() else f'#message {row["id"]}'
    # Preserve public/private t.me links already captured by the collector.
    try:
        saved = urlsplit(row['url'] or '')
        if (saved.scheme == 'https' and saved.netloc == 't.me' and not saved.query and not saved.fragment
                and re.fullmatch(r'/(?:[A-Za-z][A-Za-z0-9_]{0,31}|c/[0-9]+)/[0-9]+', saved.path)):
            link = saved.geturl()
    except ValueError:
        pass
    category = row['category']
    try:
        data = json.loads(row['analysis_json'] or '{}')
        category = data.get('incitement_category') or data.get('scam_category') or category
    except (ValueError, AttributeError):
        pass
    score = row['score'] or 0
    text = (f'{title}' + (f' / @{username}' if username else '') + f'\n{link}\n'
            f'Đăng: {_clean(row["posted_at"])}\nĐiểm: {score} / {incitement.level_of(score)}\n'
            f'Nhóm: {_clean(incitement.LABELS_VI.get(category, category))}')
    if row['jev_label']:
        text += '\nJev: ' + _clean(row['jev_label'])
    if config['include_snippet']:
        text += '\n' + _clean(row['text'], 120)
    return text + '\nDashboard: mở tab Duyệt'


class AlertDispatcher:
    def __init__(self, store_path, config, clock=time.time, transport=None):
        self.store_path = Path(store_path).expanduser().absolute()
        self.config = validate_config(config)
        self.clock, self.transport = clock, transport or Transport()
        self._lease = None
        self.store_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(self.store_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        os.fchmod(fd, 0o600)
        os.close(fd)
        with closing(self._connect()) as conn:
            conn.executescript(SCHEMA)

    def _connect(self):
        conn = sqlite3.connect(self.store_path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def acquire(self):
        if self._lease is not None:
            return True
        fd = os.open(str(self.store_path) + '.alerts-lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            os.fchmod(fd, 0o600)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            return False
        except BaseException:
            os.close(fd)
            raise
        self._lease = fd
        os.ftruncate(fd, 0)
        os.write(fd, str(os.getpid()).encode())
        return True

    def close(self):
        if self._lease is not None:
            os.close(self._lease)
            self._lease = None

    def _database(self, db_path):
        conn = sqlite3.connect(Path(db_path).expanduser().resolve().as_uri() + '?mode=ro', uri=True)
        conn.row_factory = sqlite3.Row
        if conn.execute('PRAGMA application_id').fetchone()[0] != APPLICATION_ID:
            conn.close()
            raise ValueError('Database không thuộc ứng dụng.')
        return conn

    def init_cursor(self, db_path, db_name):
        if not self.acquire():
            return {'locked': True}
        with closing(self._database(db_path)) as db, closing(self._connect()) as conn, conn:
            newest = db.execute('SELECT COALESCE(MAX(id),0) FROM messages').fetchone()[0]
            conn.execute('INSERT INTO alert_state VALUES(?,?,?) ON CONFLICT(db_name) DO UPDATE SET '
                         'cursor_message_id=excluded.cursor_message_id,initial_message_id=excluded.initial_message_id',
                         (db_name, newest, newest))
            conn.execute('DELETE FROM alert_pending WHERE db_name=?', (db_name,))
        return {'cursor_message_id': newest}

    def _targets(self):
        c = self.config
        targets = []
        if c['telegram_enabled'] and c.get('bot_token'):
            targets.extend(('telegram', x) for x in c['chat_ids'])
        if c['email_enabled'] and c['smtp_host'] and c['smtp_from']:
            targets.extend(('email', x) for x in c['recipients'])
        return targets

    def _batch(self, conn, name, mid, text, now):
        batch = conn.execute('INSERT INTO alert_batches(db_name,message_row_id,payload,created_at) VALUES(?,?,?,?)',
                             (name, mid, text, now)).lastrowid
        for channel, destination in self._targets():
            conn.execute("INSERT INTO alert_log(db_name,message_row_id,channel,status,created_at,batch_id,destination,retry_at) "
                         "VALUES(?,?,?,'suppressed',?,?,?,?)", (name, mid, channel, now, batch, destination, now))

    def _capacity(self, conn, now):
        return conn.execute('SELECT COUNT(*) FROM alert_batches WHERE created_at>?', (now - 3600,)).fetchone()[0] < self.config['hourly_cap']

    def _flush(self, conn, now):
        # A cap summary gets the first newly available slot; at most one per turn.
        rows = conn.execute("SELECT * FROM alert_pending WHERE kind='cap' AND due<=? ORDER BY db_name,source_id", (now,)).fetchall()
        if rows and self._capacity(conn, now):
            counts = {}
            for row in rows:
                key = (row['db_name'], row['source_id'], row['title'])
                counts[key] = counts.get(key, 0) + 1
            text = f'{len(rows)} tin mới cần xem (tổng hợp giới hạn giờ)\n' + '\n'.join(
                f'{count} tin tại {title} ({name})' for (name, _, title), count in counts.items())
            self._batch(conn, '*', None, text[:3500] + '\nDashboard: mở tab Duyệt', now)
            conn.execute("DELETE FROM alert_pending WHERE kind='cap' AND due<=?", (now,))
            for name, source_id, _ in counts:
                conn.execute('INSERT OR REPLACE INTO alert_sources VALUES(?,?,?)', (name, source_id, now))
                conn.execute('UPDATE alert_pending SET due=MAX(due,?) WHERE db_name=? AND source_id=?',
                             (now + self.config['cooldown_seconds'], name, source_id))
        groups = conn.execute("SELECT db_name,source_id,title,COUNT(*) AS n FROM alert_pending "
                              "WHERE kind='source' AND due<=? GROUP BY db_name,source_id", (now,)).fetchall()
        for group in groups:
            if not self._capacity(conn, now):
                conn.execute("UPDATE alert_pending SET kind='cap' WHERE db_name=? AND source_id=?",
                             (group['db_name'], group['source_id']))
                continue
            self._batch(conn, group['db_name'], None,
                        f'{group["n"]} tin mới cần xem tại {group["title"]}\nDashboard: mở tab Duyệt', now)
            conn.execute("DELETE FROM alert_pending WHERE db_name=? AND source_id=? AND kind='source'", (group['db_name'], group['source_id']))
            conn.execute('INSERT OR REPLACE INTO alert_sources VALUES(?,?,?)', (group['db_name'], group['source_id'], now))

    def _deliver(self, conn, now):
        counts = {'sent': 0, 'failed': 0}
        rows = conn.execute('SELECT l.*,b.payload FROM alert_log l JOIN alert_batches b ON b.id=l.batch_id '
                            'WHERE l.retry_at<=? AND l.attempts<5 ORDER BY l.id LIMIT 100', (now,)).fetchall()
        targets = self._targets()
        for row in rows:
            if (row['channel'], row['destination']) not in targets:
                continue
            # A durable attempt marker bounds retries even across a crash during I/O.
            attempt = row['attempts'] + 1
            with conn:
                conn.execute("UPDATE alert_log SET attempts=?,status='failed',error_code='delivery_interrupted',retry_at=? WHERE id=?",
                             (attempt, now + min(900, 30 * 2 ** (attempt - 1)) if attempt < 5 else None, row['id']))
            try:
                self.transport.send(row['channel'], row['destination'], row['payload'], self.config)
            except Exception:
                counts['failed'] += 1
                with conn:
                    conn.execute("UPDATE alert_log SET error_code='delivery_failed' WHERE id=?", (row['id'],))
            else:
                counts['sent'] += 1
                with conn:
                    conn.execute("UPDATE alert_log SET status='sent',error_code=NULL,sent_at=?,retry_at=NULL WHERE id=?", (now, row['id']))
        return counts

    def scan_once(self, db_path, db_name):
        if not self.acquire():
            return {'locked': True}
        if not self.config['enabled'] or not self._targets():
            return {'disabled': True}
        now = self.clock()
        with closing(self._database(db_path)) as db, closing(self._connect()) as conn:
            state = conn.execute('SELECT * FROM alert_state WHERE db_name=?', (db_name,)).fetchone()
            if state is None:
                return {**self.init_cursor(db_path, db_name), 'initialized': True}
            # Recheck pending rows after the initial boundary to catch asynchronous
            # Jev results and later analyses. Seen pairs remain durable forever.
            query, args = reviews.queue_query(db)
            joins, has_jev = reviews._joins(db)
            label = 'c.label' if has_jev else 'NULL'
            sql = ('SELECT m.*,e.title,e.username,a.score,a.category,a.analysis_json,' + label + ' AS jev_label' + joins +
                   ' JOIN entities e ON e.id=m.entity_id WHERE m.id>? AND m.id IN (' + query + ') ORDER BY m.id')
            rows = db.execute(sql, (state['initial_message_id'], *args))
            accepted = 0
            with conn:
                self._flush(conn, now)
                for row in rows:
                    if (row['score'] or 0) < self.config['min_score'] and row['jev_label'] not in incitement.FLAGGED_LABELS:
                        continue
                    if self.config['source_ids'] and row['entity_id'] not in self.config['source_ids']:
                        continue
                    if not conn.execute('INSERT OR IGNORE INTO alert_seen VALUES(?,?)', (db_name, row['id'])).rowcount:
                        continue
                    accepted += 1
                    source = conn.execute('SELECT last_queued FROM alert_sources WHERE db_name=? AND source_id=?',
                                          (db_name, row['entity_id'])).fetchone()
                    due = (source[0] + self.config['cooldown_seconds']) if source else now
                    kind = 'cap' if not self._capacity(conn, now) else 'source' if due > now else None
                    if kind:
                        conn.execute('INSERT INTO alert_pending VALUES(?,?,?,?,?,?)',
                                     (db_name, row['id'], row['entity_id'], _clean(row['title'] or row['username'] or row['entity_id']), kind, due))
                        conn.execute("INSERT INTO alert_log(db_name,message_row_id,channel,status,error_code,created_at) VALUES(?,?,'policy','suppressed',?,?)",
                                     (db_name, row['id'], 'hourly_cap' if kind == 'cap' else 'source_cooldown', now))
                    else:
                        self._batch(conn, db_name, row['id'], message_payload(row, self.config), now)
                        conn.execute('INSERT OR REPLACE INTO alert_sources VALUES(?,?,?)', (db_name, row['entity_id'], now))
                newest = db.execute('SELECT COALESCE(MAX(id),0) FROM messages').fetchone()[0]
                conn.execute('UPDATE alert_state SET cursor_message_id=? WHERE db_name=?', (newest, db_name))
            return {'queued': accepted, **self._deliver(conn, now)}

    def send_summary(self, text):
        """Deliver an explicitly requested report through the same lease/outbox/cap."""
        if not self.config['enabled'] or not self._targets():
            return {'configured': False}
        if not self.acquire():
            return {'locked': True}
        now = self.clock()
        parts = [text[offset:offset + 3500] for offset in range(0, len(text), 3500)]
        with closing(self._connect()) as conn:
            with conn:
                used = conn.execute('SELECT COUNT(*) FROM alert_batches WHERE created_at>?', (now - 3600,)).fetchone()[0]
                if used + len(parts) > self.config['hourly_cap']:
                    return {'capped': True}
                for part in parts:
                    self._batch(conn, '__report__', None, part, now)
            return self._deliver(conn, now)

    def test(self):
        if not self.acquire():
            return {'locked': True}
        now = self.clock()
        if not self._targets():
            return {'configured': False}
        with closing(self._connect()) as conn:
            with conn:
                if not self._capacity(conn, now):
                    return {'capped': True}
                self._batch(conn, '__test__', None, 'Cảnh báo thử nghiệm\nDashboard: mở tab Duyệt', now)
            return self._deliver(conn, now)

    def status(self):
        with closing(self._connect()) as conn:
            fields = 'id,db_name,message_row_id,channel,status,error_code,created_at,sent_at,attempts,retry_at'
            return {'config': public_config(self.config),
                    'cursors': [dict(r) for r in conn.execute('SELECT * FROM alert_state ORDER BY db_name')],
                    'last_sends': [dict(r) for r in conn.execute('SELECT ' + fields + " FROM alert_log WHERE status='sent' ORDER BY id DESC LIMIT 30")],
                    'failures': [dict(r) for r in conn.execute('SELECT ' + fields + " FROM alert_log WHERE status='failed' ORDER BY id DESC LIMIT 30")]}


def collection_paths(directory):
    """Discover only live app collections, with the dashboard's backup exclusion."""
    result = []
    for path in sorted(Path(directory).glob('*.sqlite3')):
        if path.is_symlink() or path.name == 'dashboard.sqlite3' or 'backup' in path.name.lower():
            continue
        try:
            with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as conn:
                if conn.execute('PRAGMA application_id').fetchone()[0] == APPLICATION_ID:
                    result.append(path)
        except (OSError, sqlite3.Error):
            continue
    return result


def runner_scan(store_path, databases, config_path=None):
    """One short-lived lease; called only by the watch runner owner."""
    config = load_config(config_path)
    if not config['enabled']:
        return
    dispatcher = AlertDispatcher(store_path, config)
    try:
        for database in databases:
            try:
                dispatcher.scan_once(database, Path(database).name)
            except (OSError, sqlite3.Error, ValueError):
                continue  # A removed/non-app collection must not stop watches.
    finally:
        dispatcher.close()
