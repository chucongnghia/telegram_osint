"""Vietnamese derivatives kept separate from immutable visual evidence."""
from __future__ import annotations

from datetime import datetime, timezone
import json

SCHEMA = """
CREATE TABLE IF NOT EXISTS vision_translations (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL CHECK(kind IN ('image','video')),
    analysis_id INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    provider TEXT, model TEXT,
    frames_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_vision_translations_analysis
    ON vision_translations(kind, analysis_id, id);
"""


def has_text(value):
    return isinstance(value, str) and bool(value.strip())


def frames_of(vision):
    return vision['frames'] if isinstance(vision, dict) and isinstance(vision.get('frames'), list) else []


def latest(conn, kind, ids):
    if not ids or not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='vision_translations'").fetchone():
        return {}
    placeholders = ','.join('?' for _ in ids)
    return dict(conn.execute(f"SELECT analysis_id,frames_json FROM vision_translations WHERE id IN "
        f"(SELECT MAX(id) FROM vision_translations WHERE kind=? AND analysis_id IN ({placeholders}) "
        "GROUP BY analysis_id)", (kind, *ids)).fetchall())


def merge_analyses(conn, kind, analyses):
    translations = latest(conn, kind, [item['id'] for item in analyses])
    for item in analyses:
        item['vision_translatable'] = merge(conn, kind, item['id'], item['vision'],
                                            translations.get(item['id'], '[]'))


def merge(conn, kind, analysis_id, vision, stored=None):
    """Merge only into a decoded projection; older read-only schemas remain usable."""
    frames = frames_of(vision)
    if stored is None:
        stored = latest(conn, kind, [analysis_id]).get(analysis_id, '[]')
    try:
        stored = json.loads(stored)
    except (ValueError, TypeError):
        stored = []
    for text in stored if isinstance(stored, list) else []:
        if not isinstance(text, dict) or type(text.get('index')) is not int:
            continue
        index = text['index']
        if not 0 <= index < len(frames) or not isinstance(frames[index], dict):
            continue
        frame = frames[index]
        if (not has_text(frame.get('description_vi')) and has_text(text.get('description_vi'))
                and text.get('timestamp') == frame.get('timestamp')):
            frame['description_vi'] = text['description_vi']
    return any(isinstance(frame, dict) and has_text(frame.get('description'))
               and not has_text(frame.get('description_vi')) for frame in frames)


def vision_client(args, previous=None):
    from .video_models import VisionClient

    previous = previous or {}
    return VisionClient(provider=args.vision_provider or previous.get('provider', 'openai'),
                        model=args.vision_model or previous.get('model'),
                        endpoint=args.vision_url or (previous.get('endpoint')
                            if not args.vision_provider and not args.vision_model else None),
                        timeout=args.vision_timeout, allow_remote=args.allow_remote)


def add_arguments(parser, positive, timeout):
    parser.add_argument('analysis_id', type=positive)
    parser.add_argument('--vision-provider', choices=('openai', 'gemini', 'deepseek'), default=None)
    parser.add_argument('--vision-model', default=None)
    parser.add_argument('--vision-url', default=None)
    parser.add_argument('--vision-timeout', type=timeout, default=90)
    parser.add_argument('--allow-remote', action='store_true',
                        help='đồng ý gửi riêng văn bản mô tả tới model từ xa, có thể tính phí')


def translate(store, args, kind):
    from . import search_index
    from .video_models import VideoModelError

    analysis = store.analysis(args.analysis_id)
    vision = analysis.get('vision')
    conn = store.db.conn
    if not merge(conn, kind, analysis['id'], vision):
        print('[i] Không còn mô tả cần dịch sang tiếng Việt.')
        return 0
    frames = frames_of(vision)
    pending = [frame for frame in frames if isinstance(frame, dict)
               and has_text(frame.get('description')) and not has_text(frame.get('description_vi'))]
    client = vision_client(args, analysis.get('options', {}).get('vision'))
    try:
        translations, resolved = client.translate_descriptions([frame['description'] for frame in pending])
    except VideoModelError as exc:
        raise ValueError(f'Không dịch được mô tả ({exc.code}); chưa lưu bản dịch. {exc}') from None
    for frame, text in zip(pending, translations):
        frame['description_vi'] = text
    # Carry previous translations forward: the latest row is the complete projection.
    translated = [{'index': index, 'timestamp': frame.get('timestamp'),
                   'description_vi': frame['description_vi']}
                  for index, frame in enumerate(frames)
                  if isinstance(frame, dict) and has_text(frame.get('description_vi'))]
    with store.db.transaction():
        conn.execute('INSERT INTO vision_translations '
                     '(kind,analysis_id,created_at,provider,model,frames_json) VALUES(?,?,?,?,?,?)',
                     (kind, analysis['id'], datetime.now(timezone.utc).isoformat(), client.provider,
                      resolved or client.model, json.dumps(translated, ensure_ascii=False, allow_nan=False)))
        if analysis.get('message_row_id') is not None:
            search_index.reindex_message(conn, analysis['message_row_id'])
    print(f'[i] Đã dịch {len(pending)} mô tả sang tiếng Việt cho bản phân tích #{analysis["id"]}.')
    return 0
