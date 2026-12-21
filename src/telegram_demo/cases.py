"""Case records contain user annotations and identifiers, never copied message text."""
from __future__ import annotations

import json

from .reviews import positive_id

STATUSES = ('open', 'in_progress', 'closed')
CASE_SCHEMA = """
CREATE TABLE IF NOT EXISTS cases (
 id INTEGER PRIMARY KEY,
 title TEXT NOT NULL CHECK(length(title) BETWEEN 1 AND 200),
 description TEXT NOT NULL DEFAULT '' CHECK(length(description)<=5000),
 status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','in_progress','closed')),
 created_by TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS case_items (
 id INTEGER PRIMARY KEY,
 case_id INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
 message_row_id INTEGER REFERENCES messages(id) ON DELETE SET NULL,
 entity_id INTEGER REFERENCES entities(id) ON DELETE SET NULL,
 removed_message_id TEXT,
 note TEXT NOT NULL DEFAULT '' CHECK(length(note)<=2000),
 added_by TEXT, added_at TEXT NOT NULL,
 UNIQUE(case_id,message_row_id)
);
CREATE INDEX IF NOT EXISTS idx_case_items_entity ON case_items(entity_id);
CREATE INDEX IF NOT EXISTS idx_case_items_message ON case_items(message_row_id);
CREATE INDEX IF NOT EXISTS idx_case_items_case ON case_items(case_id);
CREATE TABLE IF NOT EXISTS case_events (
 id INTEGER PRIMARY KEY,
 case_id INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
 at TEXT NOT NULL, actor TEXT, action TEXT NOT NULL, detail_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_case_events_case ON case_events(case_id,id);
CREATE TRIGGER IF NOT EXISTS case_event_immutable BEFORE UPDATE ON case_events
BEGIN SELECT RAISE(ABORT,'case history is append-only'); END;
CREATE TRIGGER IF NOT EXISTS case_event_no_delete BEFORE DELETE ON case_events
WHEN EXISTS(SELECT 1 FROM cases WHERE id=OLD.case_id)
BEGIN SELECT RAISE(ABORT,'case history is append-only'); END;
CREATE TRIGGER IF NOT EXISTS case_item_requires_source BEFORE INSERT ON case_items
WHEN NEW.message_row_id IS NULL AND NEW.entity_id IS NULL
BEGIN SELECT RAISE(ABORT,'case item requires a message or source'); END;
CREATE TRIGGER IF NOT EXISTS case_message_deleted BEFORE DELETE ON messages BEGIN
 INSERT INTO case_events(case_id,at,actor,action,detail_json)
 SELECT case_id,strftime('%Y-%m-%dT%H:%M:%fZ','now'),'system','item_source_deleted',
 json_object('item_id',id,'message_row_id',OLD.id,'message_id',OLD.message_id,'entity_id',OLD.entity_id)
 FROM case_items WHERE message_row_id=OLD.id;
 UPDATE cases SET updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
 WHERE id IN (SELECT case_id FROM case_items WHERE message_row_id=OLD.id);
 UPDATE case_items SET removed_message_id=OLD.message_id,message_row_id=NULL WHERE message_row_id=OLD.id;
END;
CREATE TRIGGER IF NOT EXISTS case_entity_deleted BEFORE DELETE ON entities BEGIN
 INSERT INTO case_events(case_id,at,actor,action,detail_json)
 SELECT case_id,strftime('%Y-%m-%dT%H:%M:%fZ','now'),'system','item_source_deleted',
 json_object('item_id',id,'entity_id',OLD.id,'telegram_id',OLD.telegram_id)
 FROM case_items WHERE entity_id=OLD.id;
 UPDATE cases SET updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
 WHERE id IN (SELECT case_id FROM case_items WHERE entity_id=OLD.id);
 UPDATE case_items SET removed_message_id=COALESCE(removed_message_id,'entity:' || COALESCE(OLD.telegram_id,CAST(OLD.id AS TEXT))),
 entity_id=NULL WHERE entity_id=OLD.id;
END;
"""


def text(value, name, maximum, minimum=0):
    if not isinstance(value, str) or not minimum <= len(value) <= maximum or '\x00' in value:
        raise ValueError(f'{name}: cần chuỗi {minimum}–{maximum} ký tự, không chứa NUL')
    if minimum and not value.strip():
        raise ValueError(f'{name}: không được để trống')
    return value


def actor_name(actor):
    return text(actor, 'actor', 200, 1)


def status_value(status):
    if not isinstance(status, str) or status not in STATUSES:
        raise ValueError('Trạng thái hồ sơ không hợp lệ')
    return status


def history(conn, case_id):
    positive_id(case_id, 'case_id')
    return [{**dict(r), 'detail': json.loads(r['detail_json'])} for r in conn.execute(
        'SELECT * FROM case_events WHERE case_id=? ORDER BY id', (case_id,))]


def get_case(conn, case_id):
    positive_id(case_id, 'case_id')
    row = conn.execute('SELECT * FROM cases WHERE id=?', (case_id,)).fetchone()
    if row is None:
        raise LookupError('Không tìm thấy hồ sơ')
    items = [dict(r) for r in conn.execute('''SELECT i.*,m.message_id,m.deleted_at,m.edited_at,
        COALESCE(m.entity_id,i.entity_id) AS source_id,e.title AS source_title,e.username AS source_username
        FROM case_items i LEFT JOIN messages m ON m.id=i.message_row_id
        LEFT JOIN entities e ON e.id=COALESCE(m.entity_id,i.entity_id)
        WHERE i.case_id=? ORDER BY i.id''', (case_id,))]
    return {**dict(row), 'items': items, 'events': history(conn, case_id)}


def list_cases(conn, status=None):
    if status is not None:
        status_value(status)
    return [dict(r) for r in conn.execute('''SELECT c.*,
        (SELECT COUNT(*) FROM case_items i WHERE i.case_id=c.id) AS item_count FROM cases c'''
        + (' WHERE status=?' if status is not None else '') + ' ORDER BY c.updated_at DESC,c.id DESC',
        (status,) if status is not None else ())]


class CasesMixin:
    def _case_event(self, case_id, action, detail, actor):
        from .storage import now, dumps
        at = now()
        self.conn.execute('INSERT INTO case_events(case_id,at,actor,action,detail_json) VALUES(?,?,?,?,?)',
                          (case_id, at, actor_name(actor), action, dumps(detail)))
        self.conn.execute('UPDATE cases SET updated_at=? WHERE id=?', (at, case_id))

    def create_case(self, title, *, description='', actor):
        from .storage import now
        text(title, 'title', 200, 1)
        text(description, 'description', 5000)
        actor_name(actor)
        with self.conn:
            at = now()
            cid = self.conn.execute('''INSERT INTO cases(title,description,created_by,created_at,updated_at)
                VALUES(?,?,?,?,?)''', (title, description, actor, at, at)).lastrowid
            self._case_event(cid, 'created', {}, actor)
        return self.get_case(cid)

    def get_case(self, case_id):
        return get_case(self.conn, case_id)

    def list_cases(self, *, status=None):
        return list_cases(self.conn, status)

    def case_history(self, case_id):
        self.get_case(case_id)
        return history(self.conn, case_id)

    def update_case(self, case_id, *, title=None, description=None, status=None, actor):
        actor_name(actor)
        fields = {}
        if title is not None:
            fields['title'] = text(title, 'title', 200, 1)
        if description is not None:
            fields['description'] = text(description, 'description', 5000)
        if status is not None:
            fields['status'] = status_value(status)
        with self.conn:
            self.conn.execute('BEGIN IMMEDIATE')
            before = self.get_case(case_id)
            if fields:
                self.conn.execute('UPDATE cases SET ' + ','.join(k + '=?' for k in fields) + ' WHERE id=?',
                                  (*fields.values(), case_id))
                if status is not None and status != before['status']:
                    self._case_event(case_id, 'status_changed', {'from': before['status'], 'to': status}, actor)
                if set(fields) - {'status'}:
                    self._case_event(case_id, 'updated', {'fields': sorted(set(fields) - {'status'})}, actor)
        return self.get_case(case_id)

    def add_case_item(self, case_id, *, message_row_id=None, entity_id=None, note='', actor):
        from .storage import now
        text(note, 'note', 2000)
        actor_name(actor)
        if message_row_id is None and entity_id is None:
            raise ValueError('Cần message_row_id hoặc entity_id')
        with self.conn:
            self.conn.execute('BEGIN IMMEDIATE')
            self.get_case(case_id)
            for table, value in (('messages', message_row_id), ('entities', entity_id)):
                if value is not None:
                    positive_id(value, table)
                    if self.conn.execute(f'SELECT 1 FROM {table} WHERE id=?', (value,)).fetchone() is None:
                        raise LookupError('Không tìm thấy tin hoặc nguồn')
            if message_row_id is not None and entity_id is not None:
                source = self.conn.execute('SELECT entity_id FROM messages WHERE id=?', (message_row_id,)).fetchone()[0]
                if source != entity_id:
                    raise ValueError('Tin nhắn không thuộc nguồn đã chọn')
            if message_row_id is None and self.conn.execute(
                    'SELECT 1 FROM case_items WHERE case_id=? AND entity_id=? AND message_row_id IS NULL',
                    (case_id, entity_id)).fetchone():
                raise ValueError('Nguồn đã có trong hồ sơ')
            cur = self.conn.execute('''INSERT INTO case_items(case_id,message_row_id,entity_id,note,added_by,added_at)
                VALUES(?,?,?,?,?,?)''', (case_id, message_row_id, entity_id, note, actor, now()))
            item_id = cur.lastrowid
            self._case_event(case_id, 'item_added', {'item_id': item_id, 'message_row_id': message_row_id,
                                                  'entity_id': entity_id}, actor)
        return dict(self.conn.execute('SELECT * FROM case_items WHERE id=?', (item_id,)).fetchone())

    def add_case_items(self, case_id, message_row_ids, *, note='', actor):
        """Atomically add a cluster; retries skip existing case members."""
        from .storage import now
        text(note, 'note', 2000)
        actor_name(actor)
        if not isinstance(message_row_ids, list) or not 1 <= len(message_row_ids) <= 10000:
            raise ValueError('Cần từ 1 đến 10000 ID tin nhắn')
        for mid in message_row_ids:
            positive_id(mid)
        ids = list(dict.fromkeys(message_row_ids))
        with self.conn:
            self.conn.execute('BEGIN IMMEDIATE')
            self.get_case(case_id)
            for mid in ids:
                if not self.conn.execute('SELECT 1 FROM messages WHERE id=?', (mid,)).fetchone():
                    raise LookupError('Không tìm thấy tin nhắn')
            result = []
            for mid in ids:
                existing = self.conn.execute('SELECT * FROM case_items WHERE case_id=? AND message_row_id=?',
                                             (case_id, mid)).fetchone()
                if existing:
                    result.append(dict(existing))
                    continue
                item_id = self.conn.execute("""INSERT INTO case_items
                    (case_id,message_row_id,note,added_by,added_at) VALUES(?,?,?,?,?)""",
                    (case_id, mid, note, actor, now())).lastrowid
                self._case_event(case_id, 'item_added', {'item_id': item_id, 'message_row_id': mid,
                                                      'entity_id': None}, actor)
                result.append(dict(self.conn.execute('SELECT * FROM case_items WHERE id=?', (item_id,)).fetchone()))
        return result

    def remove_case_item(self, case_id, *, message_row_id=None, item_id=None, actor):
        actor_name(actor)
        if (message_row_id is None) == (item_id is None):
            raise ValueError('Chọn đúng một message_row_id hoặc item_id')
        column, value = ('message_row_id', message_row_id) if message_row_id is not None else ('id', item_id)
        positive_id(value, column)
        with self.conn:
            self.conn.execute('BEGIN IMMEDIATE')
            self.get_case(case_id)
            row = self.conn.execute(f'SELECT * FROM case_items WHERE case_id=? AND {column}=?', (case_id, value)).fetchone()
            if row is None:
                raise LookupError('Không tìm thấy mục trong hồ sơ')
            self.conn.execute('DELETE FROM case_items WHERE id=?', (row['id'],))
            self._case_event(case_id, 'item_removed', {'item_id': row['id'], 'message_row_id': row['message_row_id'],
                                                    'entity_id': row['entity_id']}, actor)

    def delete_case(self, case_id, *, actor):
        """Delete a case with its items and history; messages and sources stay untouched."""
        actor_name(actor)
        with self.conn:
            self.conn.execute('BEGIN IMMEDIATE')
            case = self.get_case(case_id)
            # case_items/case_events cascade; the history trigger allows it once the case is gone.
            self.conn.execute('DELETE FROM cases WHERE id=?', (case['id'],))
        return {'id': case['id'], 'title': case['title'], 'item_count': len(case.get('items') or [])}

    def add_case_note(self, case_id, body, *, actor):
        text(body, 'body', 5000, 1)
        actor_name(actor)
        with self.conn:
            self.get_case(case_id)
            self._case_event(case_id, 'note_added', {'body': body}, actor)
        return self.case_history(case_id)[-1]
