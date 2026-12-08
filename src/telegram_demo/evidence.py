"""Portable, hash-checked evidence snapshots. No network or optional dependencies."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import zipfile

from . import cases, incitement, paths, reviews, versions
from .private_io import private_directory

FORMAT_VERSION = 1
MEDIA_LIMIT = 2 * 1024**3
MAX_MANIFEST_BYTES = 64 * 1024**2
MAX_CHECKSUM_BYTES = 16 * 1024**2
EXPORT_PATTERN = re.compile(r'case-(?:[1-9][0-9]*|messages)-[0-9]{8}T[0-9]{12}Z\.zip')
HASH = re.compile(r'[a-f0-9]{64}')


def _digest(stream):
    digest = hashlib.sha256()
    while chunk := stream.read(1024 * 1024):
        digest.update(chunk)
    return digest.hexdigest()


def _media_path(raw):
    target = Path(os.path.abspath(Path(raw) if Path(raw).is_absolute() else paths.PROJECT_ROOT / raw))
    roots = (paths.MEDIA_DIR, paths.IMAGE_ARTIFACT_DIR, paths.VIDEO_ARTIFACT_DIR)
    if not any(target.is_relative_to(Path(os.path.abspath(root))) and target != Path(os.path.abspath(root)) for root in roots):
        raise ValueError('Media nằm ngoài thư mục media của dự án')
    return target


@contextmanager
def _open_media(target):
    # Descriptor traversal refuses symlinks in every component, including roots.
    with private_directory(target.parent) as parent:
        fd = os.open(target.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError('Media phải là file thường, không phải symlink')
            stream = os.fdopen(fd, 'rb')
            fd = None
            with stream:
                yield stream
        finally:
            if fd is not None:
                os.close(fd)


def _artifact_files(raw):
    target = _media_path(raw)
    try:
        with private_directory(target) as fd:
            names = sorted(os.listdir(fd))
            entries = [(name, os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode) for name in names]
    except FileNotFoundError:
        yield target
        return
    for name, mode in entries:
        child = target / name
        if stat.S_ISLNK(mode) or not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
            raise ValueError('Từ chối symlink hoặc file đặc biệt trong artifact')
        if stat.S_ISDIR(mode):
            yield from _artifact_files(str(child))
        else:
            yield child


def _rows(conn, sql, args):
    return [dict(r) for r in conn.execute(sql, args)]


def _message(conn, mid):
    row = conn.execute('SELECT * FROM messages WHERE id=?', (mid,)).fetchone()
    if row is None:
        raise LookupError('Không tìm thấy tin nhắn')
    data = dict(row)
    record = json.loads(data.pop('record_json'))
    data.pop('search_text', None)
    source = dict(conn.execute('SELECT namespace,peer_type,telegram_id,username,title FROM entities WHERE id=?',
                               (row['entity_id'],)).fetchone())
    analyses = _rows(conn, 'SELECT * FROM analyses WHERE message_id=? ORDER BY run_id DESC LIMIT 1', (mid,))
    analysis = analyses[0] if analyses else None
    if analysis:
        analysis['snapshot'] = json.loads(analysis.pop('analysis_json'))
    history = _rows(conn, 'SELECT * FROM message_versions WHERE message_id=? ORDER BY id', (mid,))
    media_refs = []
    for saved in (record, *(json.loads(row['record_json']) for row in history)):
        if saved.get('media_path'):
            media_refs.append(_media_path(saved['media_path']))
    artifacts = {}
    for kind in ('image', 'video'):
        rows = _rows(conn, f'SELECT * FROM {kind}_analyses WHERE message_row_id=? ORDER BY id', (mid,))
        for artifact in rows:
            if artifact['source_path']:
                media_refs.append(_media_path(artifact['source_path']))
            if artifact['artifact_dir']:
                media_refs.extend(_artifact_files(artifact['artifact_dir']))
            artifact['classifications'] = _rows(conn, f'SELECT * FROM {kind}_classifications WHERE {kind}_analysis_id=? ORDER BY id', (artifact['id'],))
        artifacts[kind] = rows
    return {**data, 'source': source, 'analysis': analysis,
            'classifications': _rows(conn, 'SELECT * FROM message_classifications WHERE message_row_id=? ORDER BY id', (mid,)),
            'reviews': _rows(conn, 'SELECT * FROM message_reviews WHERE message_row_id=? ORDER BY id', (mid,)),
            'message_versions': history,
            'runs': _rows(conn, '''SELECT r.id,r.import_key,r.created_at,r.tool,r.backend,r.namespace
                FROM runs r JOIN run_messages rm ON rm.run_id=r.id WHERE rm.message_id=? ORDER BY r.id''', (mid,)),
            'artifacts': artifacts, 'media': []}, list(dict.fromkeys(media_refs))


def build_evidence_package(db, case_id=None, *, message_ids=None, actor, out_dir=None, allow_large=False):
    """Export one case or explicit collection row IDs; return ZIP path and SHA256.

    An explicit out_dir is a CLI destination override. Dashboard always uses the
    fixed exports directory and never accepts an output path from a request.
    """
    cases.actor_name(actor)
    if isinstance(case_id, (list, tuple)) and message_ids is None:
        message_ids, case_id = case_id, None
    if (case_id is None) == (message_ids is None):
        raise ValueError('Chọn một hồ sơ hoặc danh sách tin')
    if message_ids is not None:
        if not isinstance(message_ids, (list, tuple)) or not message_ids:
            raise ValueError('Cần ít nhất một tin')
        for mid in message_ids:
            cases.positive_id(mid)
    directory = Path(out_dir) if out_dir is not None else paths.JSON_DIR / 'exports'
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = None
    published = None
    try:
        with private_directory(directory) as out_fd, db.conn:
            if out_dir is None:
                os.fchmod(out_fd, 0o700)
            db.conn.execute('BEGIN IMMEDIATE')
            case = db.get_case(case_id) if case_id is not None else None
            selected = case['items'] if case else [{'message_row_id': mid} for mid in dict.fromkeys(message_ids)]
            generated_at = datetime.now(timezone.utc)
            manifest = {'format_version': FORMAT_VERSION, 'generated_at': generated_at.isoformat(),
                        'generated_by': actor, 'analyzer_version': versions.ANALYZER_VERSION,
                        'rubric_version': incitement.RUBRIC_VERSION, 'source_database': Path(db.path).name,
                        'case': case, 'items': []}
            name = f"case-{case_id if case else 'messages'}-{generated_at.strftime('%Y%m%dT%H%M%S%fZ')}.zip"
            # Keep all writes anchored to the checked directory descriptor.
            temporary = '.evidence-' + os.urandom(16).hex() + '.tmp'
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=out_fd)
            sums, total_media = {}, 0
            with os.fdopen(fd, 'wb') as output, zipfile.ZipFile(output, 'w', compression=zipfile.ZIP_DEFLATED) as package:
                for item in selected:
                    mids = ([item['message_row_id']] if item.get('message_row_id') is not None else
                            [r[0] for r in db.conn.execute('SELECT id FROM messages WHERE entity_id=? ORDER BY id', (item['entity_id'],))]
                            if item.get('entity_id') is not None and item.get('removed_message_id') is None else [])
                    if not mids:
                        source = db.conn.execute('SELECT * FROM entities WHERE id=?', (item.get('entity_id'),)).fetchone()
                        manifest['items'].append({'case_item': item, 'message': None, 'source': dict(source) if source else None})
                    for mid in mids:
                        message, references = _message(db.conn, mid)
                        for target in references:
                            entry = {'reference': str(target.relative_to(paths.PROJECT_ROOT)) if target.is_relative_to(paths.PROJECT_ROOT) else target.name}
                            try:
                                with _open_media(target) as stream:
                                    size = os.fstat(stream.fileno()).st_size
                                    if not allow_large and size > MEDIA_LIMIT:
                                        raise ValueError('Tổng media vượt 2 GB; dùng --allow-large')
                                    digest = _digest(stream)
                                    ext = target.suffix.lower().lstrip('.')
                                    ext = ext if re.fullmatch(r'[a-z0-9]{1,10}', ext) else 'bin'
                                    member = f'media/{digest}.{ext}'
                                    if member not in sums:
                                        if not allow_large and total_media + size > MEDIA_LIMIT:
                                            raise ValueError('Tổng media vượt 2 GB; dùng --allow-large')
                                        stream.seek(0)
                                        actual = hashlib.sha256()
                                        count = 0
                                        with package.open(member, 'w', force_zip64=True) as dest:
                                            while chunk := stream.read(1024 * 1024):
                                                count += len(chunk)
                                                if not allow_large and total_media + count > MEDIA_LIMIT:
                                                    raise ValueError('Tổng media vượt 2 GB; dùng --allow-large')
                                                actual.update(chunk)
                                                dest.write(chunk)
                                        if count != size or actual.hexdigest() != digest:
                                            raise ValueError('Media thay đổi trong lúc xuất; hãy thử lại')
                                        total_media += count
                                        sums[member] = digest
                                    entry.update(status='included', path=member, sha256=digest, size=size)
                            except FileNotFoundError:
                                entry['status'] = 'missing'
                            message['media'].append(entry)
                        manifest['items'].append({'case_item': item, 'message': message})
                raw = json.dumps(manifest, ensure_ascii=False, allow_nan=False, indent=2).encode('utf-8')
                if len(raw) > MAX_MANIFEST_BYTES:
                    raise ValueError('Manifest vượt 64 MB; hãy xuất một tập tin nhắn nhỏ hơn')
                package.writestr('manifest.json', raw)
                sums['manifest.json'] = hashlib.sha256(raw).hexdigest()
                checksums = ''.join(f'{digest}  {member}\n' for member, digest in sorted(sums.items()))
                if len(checksums.encode('utf-8')) > MAX_CHECKSUM_BYTES:
                    raise ValueError('Danh sách checksum vượt 16 MB; hãy chia nhỏ gói')
                package.writestr('SHA256SUMS', checksums)
            with os.fdopen(os.open(temporary, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=out_fd), 'rb') as stream:
                digest = _digest(stream)
                os.fsync(stream.fileno())
            # Publish without replacing an existing package, even on a timestamp collision.
            os.link(temporary, name, src_dir_fd=out_fd, dst_dir_fd=out_fd, follow_symlinks=False)
            published = name
            os.unlink(temporary, dir_fd=out_fd)
            temporary = None
            os.fsync(out_fd)
            if case:
                db._case_event(case_id, 'exported', {'sha256': digest}, actor)
        return {'path': str(directory / name), 'sha256': digest}
    except BaseException:
        # Only our unique names, and only within the symlink-free output folder.
        with private_directory(directory) as fd:
            for name in (temporary, published):
                if name:
                    try:
                        os.unlink(name, dir_fd=fd)
                    except FileNotFoundError:
                        pass
        raise


def _validate_manifest(manifest):
    def require(condition, reason):
        if not condition:
            raise ValueError('Manifest không hợp lệ: ' + reason)
    require(isinstance(manifest, dict), 'object')
    require(type(manifest.get('format_version')) is int and manifest['format_version'] == FORMAT_VERSION, 'format_version')
    for key in ('generated_at', 'generated_by', 'analyzer_version', 'rubric_version', 'source_database'):
        require(isinstance(manifest.get(key), str) and bool(manifest[key]), key)
    require(datetime.fromisoformat(manifest['generated_at'].replace('Z', '+00:00')).utcoffset().total_seconds() == 0, 'UTC')
    require(Path(manifest['source_database']).name == manifest['source_database'] and '\\' not in manifest['source_database'], 'source_database')
    case = manifest.get('case')
    require(case is None or isinstance(case, dict), 'case')
    if case is not None:
        require(type(case.get('id')) is int and case['id'] > 0, 'case.id')
        cases.text(case.get('title'), 'title', 200, 1)
        cases.text(case.get('description'), 'description', 5000)
        cases.status_value(case.get('status'))
        require(isinstance(case.get('events'), list) and isinstance(case.get('items'), list), 'case history')
        for event in case['events']:
            require(isinstance(event, dict) and isinstance(event.get('action'), str)
                    and isinstance(event.get('detail'), dict) and isinstance(event.get('at'), str), 'event')
            require(type(event.get('id')) is int and event['id'] > 0 and event.get('case_id') == case['id'], 'event ID')
            require(isinstance(event.get('detail_json'), str) and json.loads(event['detail_json']) == event['detail'], 'event detail')
    require(isinstance(manifest.get('items'), list), 'items')
    media = {}
    for item in manifest['items']:
        require(isinstance(item, dict) and isinstance(item.get('case_item'), dict) and 'message' in item, 'item')
        if case is not None:
            case_item = item['case_item']
            require(type(case_item.get('id')) is int and case_item['id'] > 0 and case_item.get('case_id') == case['id'], 'case item ID')
            for key in ('message_row_id', 'entity_id'):
                require(key in case_item and (case_item[key] is None or (type(case_item[key]) is int and case_item[key] > 0)), 'case item.' + key)
            cases.text(case_item.get('note'), 'item note', 2000)
        message = item['message']
        if message is None:
            continue
        require(isinstance(message, dict), 'message')
        require(type(message.get('id')) is int and message['id'] > 0, 'message.id')
        for key in ('message_id', 'text'):
            require(isinstance(message.get(key), str), key)
        for key in ('url', 'posted_at', 'collected_at', 'edited_at', 'deleted_at'):
            require(key in message and (message[key] is None or isinstance(message[key], str)), key)
        require(isinstance(message.get('source'), dict), 'source')
        for key in ('namespace', 'peer_type', 'telegram_id', 'username', 'title'):
            require(key in message['source'] and (message['source'][key] is None or isinstance(message['source'][key], str)), 'source.' + key)
        require('analysis' in message and (message['analysis'] is None or isinstance(message['analysis'], dict)), 'analysis')
        for key in ('classifications', 'reviews', 'message_versions', 'runs', 'media'):
            require(isinstance(message.get(key), list), key)
        if message['analysis'] is not None:
            require('analyzer_version' in message['analysis']
                    and (message['analysis']['analyzer_version'] is None or isinstance(message['analysis']['analyzer_version'], str))
                    and isinstance(message['analysis'].get('snapshot'), dict), 'analysis snapshot/version')
        for row in message['classifications']:
            require(isinstance(row, dict) and type(row.get('id')) is int and row['id'] > 0, 'classification')
            for key in ('model', 'rubric_version', 'created_at', 'status'):
                require(isinstance(row.get(key), str), 'classification.' + key)
            require(row['status'] in ('success', 'error', 'skipped'), 'classification status')
            require(row.get('label') is None or isinstance(row['label'], str), 'classification label')
        for row in message['reviews']:
            require(isinstance(row, dict) and row.get('status') in reviews.STATUSES, 'review')
            for key in ('reviewer', 'created_at', 'note', 'text_sha256'):
                require(isinstance(row.get(key), str), 'review.' + key)
            require(HASH.fullmatch(row['text_sha256']), 'review hash')
        for row in message['message_versions']:
            require(isinstance(row, dict), 'message version')
            for key in ('text', 'record_json', 'captured_at'):
                require(isinstance(row.get(key), str), 'message version.' + key)
        for row in message['runs']:
            require(isinstance(row, dict) and type(row.get('id')) is int and row['id'] > 0
                    and 'import_key' in row and (row['import_key'] is None or isinstance(row['import_key'], str)), 'run')
        for entry in message['media']:
            require(isinstance(entry, dict) and entry.get('status') in ('included', 'missing') and isinstance(entry.get('reference'), str), 'media')
            if entry['status'] == 'included':
                require(isinstance(entry.get('sha256'), str) and HASH.fullmatch(entry['sha256']), 'media hash')
                require(type(entry.get('size')) is int and entry['size'] >= 0, 'media size')
                require(isinstance(entry.get('path'), str) and re.fullmatch(r'media/' + entry['sha256'] + r'\.[a-z0-9]{1,10}', entry['path']), 'media path')
                require(entry['path'] not in media or media[entry['path']] == (entry['sha256'], entry['size']), 'conflicting media')
                media[entry['path']] = (entry['sha256'], entry['size'])
    return media


def _manifest_json(raw):
    def object_pairs(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('Manifest có khóa JSON trùng')
            result[key] = value
        return result
    def invalid_constant(_):
        raise ValueError('Manifest có số JSON không hợp lệ')
    return json.loads(raw, object_pairs_hook=object_pairs, parse_constant=invalid_constant)


def verify_evidence_package(path):
    """Verify without extracting or trusting ZIP filenames. Invalid input is a report."""
    report = {'valid': False, 'errors': [], 'sha256': None}
    try:
        with open(path, 'rb') as stream:
            report['sha256'] = _digest(stream)
            stream.seek(0)
            with zipfile.ZipFile(stream) as package:
                entries = package.infolist()
                names = [entry.filename for entry in entries]
                if any(stat.S_IFMT(entry.external_attr >> 16) not in (0, stat.S_IFREG) for entry in entries):
                    raise ValueError('ZIP chứa symlink hoặc file đặc biệt')
                if len(names) != len(set(names)) or not {'manifest.json', 'SHA256SUMS'} <= set(names):
                    raise ValueError('ZIP thiếu manifest/checksum hoặc có tên trùng')
                if any(name not in ('manifest.json', 'SHA256SUMS') and not re.fullmatch(r'media/[a-f0-9]{64}\.[a-z0-9]{1,10}', name) for name in names):
                    raise ValueError('Tên file ZIP không hợp lệ')
                if package.getinfo('manifest.json').file_size > MAX_MANIFEST_BYTES or package.getinfo('SHA256SUMS').file_size > MAX_CHECKSUM_BYTES:
                    raise ValueError('Manifest/checksum quá lớn')
                manifest = _manifest_json(package.read('manifest.json'))
                media = _validate_manifest(manifest)
                expected = {}
                for line in package.read('SHA256SUMS').decode('utf-8').splitlines():
                    digest, sep, name = line.partition('  ')
                    if not sep or not HASH.fullmatch(digest) or name in expected:
                        raise ValueError('SHA256SUMS không hợp lệ')
                    expected[name] = digest
                if set(expected) != set(names) - {'SHA256SUMS'} or set(media) != set(names) - {'manifest.json', 'SHA256SUMS'}:
                    raise ValueError('Danh sách checksum/media không khớp')
                for name, digest in expected.items():
                    with package.open(name) as member:
                        if _digest(member) != digest:
                            raise ValueError('SHA256 không khớp: ' + name)
                    if name in media and (digest, package.getinfo(name).file_size) != media[name]:
                        raise ValueError('Media không khớp manifest: ' + name)
                report.update(valid=True, files=len(names), format_version=FORMAT_VERSION)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, zipfile.BadZipFile, RuntimeError, EOFError) as exc:
        report['errors'].append(str(exc))
    return report
