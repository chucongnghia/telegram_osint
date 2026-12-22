"""Read-only message, source, profile, search, and overview queries."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import unicodedata
from datetime import date, timedelta

from ..analyzer import analysis_category_vi
from ..incitement import LABEL_GROUPS, LABELS_VI, THRESHOLD_HIGH_RISK, THRESHOLD_SUSPICIOUS
from ..message_parts import attach_message_parts
from ..storage import search_text
from .. import reviews

from .common import (
    DashboardError,
    IMAGE_TYPES,
    _COLLECTED_SOURCE_SQL,
    _integer,
    _public_value,
    _safe_url,
    _text,
)


class QueriesMixin:
    @staticmethod
    def trends(conn, params):
        from .. import trends
        if set(params) - {'since', 'until', 'days', 'bucket', 'source', 'min_support', 'limit'}:
            raise DashboardError('Tham số xu hướng không hợp lệ.')
        try:
            args = {key: int(value) if key in ('days', 'source', 'min_support', 'limit') else value
                    for key, value in params.items()}
            return trends.query(conn, **args)
        except (ValueError, TypeError, OverflowError) as exc:
            raise DashboardError(str(exc)) from None

    @staticmethod
    def spread(conn, view, params):
        from .. import operators, propagation
        views = {'graph': (propagation.forward_graph, {'since', 'until', 'min_count'}),
                 'clusters': (propagation.similar_clusters,
                              {'since', 'until', 'min_sources', 'max_hamming', 'limit'}),
                 'operators': (operators.operator_network,
                               {'since', 'until', 'min_sources', 'include_posts', 'limit'})}
        if view not in views or set(params) - views[view][1]:
            raise DashboardError('Tham số lan truyền không hợp lệ.')
        try:
            args = {key: int(value) if key in ('min_count', 'min_sources', 'max_hamming', 'limit') else value
                    for key, value in params.items()}
            if 'include_posts' in args:
                value = args['include_posts']
                if value not in ('0', '1', 'true', 'false'):
                    raise ValueError('include_posts phải là 0, 1, true hoặc false')
                args['include_posts'] = value in ('1', 'true')
            return views[view][0](conn, **args)
        except (ValueError, TypeError) as exc:
            raise DashboardError(str(exc)) from None

    @staticmethod
    def reach(conn, params):
        from ..reach import reach_audit
        if set(params) - {'since', 'until', 'min_posts', 'min_age_hours', 'limit'}:
            raise DashboardError('Tham số kiểm tra lượt xem không hợp lệ.')
        try:
            args = {key: int(value) if key in ('min_posts', 'min_age_hours', 'limit') else value
                    for key, value in params.items()}
            return reach_audit(conn, **args)
        except (ValueError, TypeError, OverflowError) as exc:
            raise DashboardError(str(exc)) from None

    @staticmethod
    def content_searches(conn, params, search_id=None):
        from .. import content_search
        if set(params) - ({'message_id', 'limit'} if search_id is None else set()):
            raise DashboardError('Tham số tìm nội dung không hợp lệ.')
        try:
            args = {key: int(value) for key, value in params.items()}
            if args.get('message_id', 1) < 1:
                raise ValueError('message_id phải là số nguyên dương')
            result = content_search.searches(conn, search_id=search_id, **args)
            if result['supported'] and search_id is not None and result['search'] is None:
                raise DashboardError('Không tìm thấy lượt tìm.', 'not_found', 404)
            return result
        except DashboardError:
            raise
        except (TypeError, ValueError) as exc:
            raise DashboardError(str(exc)) from None

    @staticmethod
    def _tables(conn):
        return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}

    @staticmethod
    def _messages_has_media_search(conn):
        return any(r[1] == "media_search_text" for r in conn.execute("PRAGMA table_info(messages)"))

    @staticmethod
    def _messages_fts_available(conn):
        from .. import dashboard_service as ds

        if "messages_fts" not in ds.DashboardApp._tables(conn):
            return False
        try:
            # Preparing the query also checks that this reader's SQLite can
            # load FTS5/trigram. Never migrate or write through the dashboard.
            conn.execute("SELECT rowid FROM messages_fts WHERE messages_fts MATCH ? LIMIT 0", ('"probe"',))
        except sqlite3.OperationalError:
            return False
        return True

    @staticmethod
    def _message_select(conn):
        from .. import dashboard_service as ds

        tables = ds.DashboardApp._tables(conn)
        columns = {r[1] for r in conn.execute("PRAGMA table_info(messages)")}
        telegram = ",".join(f"m.{name}" if name in columns else f"NULL AS {name}"
                            for name in ("deleted_at", "edited_at"))
        versions = "(SELECT COUNT(*) FROM message_versions v WHERE v.message_id=m.id)" if "message_versions" in tables else "0"
        # Schema v7's (message_id, run_id) index makes the correlated MAX a
        # covering index lookup; retain this query for older read-only schemas.
        classification = "NULL AS label,NULL AS classification_model,NULL AS classification_status,0 AS classification_stale"
        join = ""
        if "message_classifications" in tables:
            classification = "c.label,c.model AS classification_model,c.status AS classification_status,CASE WHEN c.id IS NOT NULL AND c.input_text<>m.text THEN 1 ELSE 0 END AS classification_stale"
            join = " LEFT JOIN message_classifications c ON c.id=(SELECT MAX(c2.id) FROM message_classifications c2 WHERE c2.message_row_id=m.id)"
        return """SELECT m.id,COALESCE(NULLIF(e.title,''),e.username,'') AS channel,e.username,
            substr(m.text,1,16000) AS text,m.message_id,m.posted_at,m.collected_at,
            a.score,a.level,a.category AS heuristic_category,""" + telegram + "," + versions + " AS versions_count," + classification + """,
            CASE WHEN instr(m.record_json,'"video"')>0 THEN 1 ELSE 0 END AS has_video,
            CASE WHEN instr(m.record_json,'"photo"')>0 OR instr(m.record_json,'"image"')>0 THEN 1 ELSE 0 END AS has_photo,
            m.url,e.namespace,e.kind AS entity_kind,
            CASE WHEN json_valid(m.record_json) THEN NULLIF(json_extract(m.record_json,'$.author'),'') END AS message_author
            FROM messages m JOIN entities e ON e.id=m.entity_id
            LEFT JOIN analyses a ON a.message_id=m.id AND a.run_id=(SELECT MAX(a2.run_id) FROM analyses a2 WHERE a2.message_id=m.id)""" + join

    @staticmethod
    def _message_id_select(conn):
        """Same joins as the page query but only the message id, for select-all."""
        from .. import dashboard_service as ds

        tables = ds.DashboardApp._tables(conn)
        join = ""
        if "message_classifications" in tables:
            join = " LEFT JOIN message_classifications c ON c.id=(SELECT MAX(c2.id) FROM message_classifications c2 WHERE c2.message_row_id=m.id)"
        return """SELECT m.id FROM messages m JOIN entities e ON e.id=m.entity_id
            LEFT JOIN analyses a ON a.message_id=m.id AND a.run_id=(SELECT MAX(a2.run_id) FROM analyses a2 WHERE a2.message_id=m.id)""" + join

    def _message_filters(self, conn, query="", label="", level="", username="", ids="", source="", base=None, kind="", telegram_status="", author=""):
        """Build the shared WHERE clause so page rows and selection ids never drift."""
        query = _text(query, "từ khoá", 256)
        label = _text(label, "nhãn", 80)
        level = _text(level, "mức độ", 80)
        base = base or self._message_select(conn)
        folded = search_text(query)
        where, args = [], []
        media_search = bool(folded) and self._messages_has_media_search(conn)
        # NUL terminates FTS5's query parser even inside a quoted phrase. Keep
        # controls on the literal substring path, preserving legacy semantics.
        if (len(folded) >= 3 and not any(unicodedata.category(c) == "Cc" for c in folded)
                and self._messages_fts_available(conn)):
            caption_match = """(m.id IN (SELECT rowid FROM messages_fts WHERE messages_fts MATCH ?
                UNION SELECT id FROM messages WHERE instr(search_text,char(0))>0)
                AND instr(m.search_text,?)>0)"""
            # FTS folds some Unicode characters beyond Python's lower() (e.g.
            # final sigma). Check only the indexed candidates for exact parity.
            where.append(f"({caption_match} OR instr(m.media_search_text,?)>0)" if media_search else caption_match)
            args.extend(['"' + folded.replace('"', '""') + '"', folded])
            if media_search:
                args.append(folded)
        elif folded:
            where.append("(instr(m.search_text,?)>0 OR instr(m.media_search_text,?)>0)"
                         if media_search else "instr(m.search_text,?)>0")
            args.append(folded)
            if media_search:
                args.append(folded)
        author = _text(author, "người gửi", 256)
        if author:
            where.append("INSTR(LOWER(json_extract(m.record_json,'$.author')), LOWER(?)) > 0")
            args.append(author)
        username = _text(username, "nguồn", 256).lstrip("@")
        if username:
            where.append("(e.username=? COLLATE NOCASE OR e.title=? COLLATE NOCASE)")
            args.extend([username, username])
        source = _text(source, "nguồn", 20).strip()
        if source:
            if not re.fullmatch(r"[1-9][0-9]{0,12}", source):
                raise DashboardError("Nguồn phải là ID số nguyên dương.")
            where.append("e.id=?")
            args.append(int(source))
        if label:
            if "message_classifications" not in self._tables(conn):
                where.append("1=1" if label == "unclassified" else "1=0")
            elif label == "unclassified":
                where.append("(c.id IS NULL OR c.status!='success' OR c.input_text<>m.text)")
            elif label in ("error", "skipped"):
                where.append("c.status=?")
                args.append(label)
            elif label.startswith("group:"):
                labels = [name for key, _, names in LABEL_GROUPS if label == "group:" + key for name in names]
                if not labels:
                    raise DashboardError("Nhóm nhãn không hợp lệ.")
                where.append("c.label IN (" + ",".join("?" * len(labels)) + ") AND c.status='success' AND c.input_text=m.text")
                args.extend(labels)
            else:
                where.append("c.label=? AND c.status='success' AND c.input_text=m.text")
                args.append(label)
        if level:
            where.append("a.level=?")
            args.append(level)
        kind = _text(kind, "loại tin nhắn", 10).strip()
        if kind:
            if kind == "text":
                where.append("trim(coalesce(m.text,''))<>''")
            elif kind == "image":
                where.append("(instr(m.record_json,'\"photo\"')>0 OR instr(m.record_json,'\"image\"')>0)")
            elif kind == "video":
                where.append("instr(m.record_json,'\"video\"')>0")
            else:
                raise DashboardError("Loại tin nhắn phải là text, image hoặc video.")
        telegram_status = _text(telegram_status, "trạng thái Telegram", 20)
        if telegram_status:
            if telegram_status not in ("edited", "deleted"):
                raise DashboardError("Trạng thái Telegram phải là edited hoặc deleted.")
            columns = {r[1] for r in conn.execute("PRAGMA table_info(messages)")}
            column = "edited_at" if telegram_status == "edited" else "deleted_at"
            condition = f"m.{column} IS NOT NULL" if column in columns else "0"
            if telegram_status == "edited" and "message_versions" in self._tables(conn):
                condition = f"({condition} OR EXISTS(SELECT 1 FROM message_versions v WHERE v.message_id=m.id))"
            where.append(condition)
        if ids:
            wanted = []
            for token in str(ids).split(","):
                token = token.strip()
                if not token:
                    continue
                if not re.fullmatch(r"[1-9][0-9]{0,12}", token):
                    raise DashboardError("ids chỉ nhận danh sách ID số nguyên dương, phân cách dấu phẩy.")
                wanted.append(int(token))
            if not wanted or len(wanted) > 100:
                raise DashboardError("ids cần từ 1 đến 100 ID.")
            where.append("m.id IN (" + ",".join("?" * len(wanted)) + ")")
            args.extend(wanted)
        return base + (" WHERE " + " AND ".join(where) if where else ""), args

    def messages(self, conn, query="", label="", level="", limit=20, offset=0, username="", ids="", source="", kind="", telegram_status="", author=""):
        _integer(limit, "limit", 1, 100)
        _integer(offset, "offset", 0, 10000000)
        sql, args = self._message_filters(conn, query, label, level, username, ids, source, kind=kind, telegram_status=telegram_status, author=author)
        total = conn.execute("SELECT COUNT(*) FROM (" + sql + ")", args).fetchone()[0]
        rows = [dict(r) for r in conn.execute(sql + " ORDER BY m.posted_at DESC,m.id DESC LIMIT ? OFFSET ?", [*args, limit, offset])]
        self._prepare_message_rows(conn, rows)
        sources = [dict(r) for r in conn.execute(
            """SELECT e.id,COALESCE(NULLIF(e.title,''),e.username,'') AS title,e.username,e.kind
               FROM entities e WHERE EXISTS(SELECT 1 FROM messages m WHERE m.entity_id=e.id)
               ORDER BY title COLLATE NOCASE,e.id LIMIT 1001""")]
        return {"items": rows, "total": total, "limit": limit, "offset": offset,
                "sources": sources[:1000], "sources_truncated": len(sources) > 1000}

    @staticmethod
    def _prepare_message_rows(conn, rows):
        """Keep queue summaries identical to the ordinary message list."""
        for row in rows:
            row["url"] = _safe_url(row["url"])
            row["classification_stale"] = bool(row["classification_stale"])
            author = row.pop("message_author", "") or ""
            entity_kind = row.pop("entity_kind", "") or ""
            # Channels post as themselves; groups need a real sender or nothing.
            row["sender"] = author or (row["channel"] if entity_kind in ("channel", "bot") else "")
        current = reviews.current_reviews(conn, [row["id"] for row in rows], include_stale=True)
        for row in rows:
            row["review"] = current.get(row["id"])
        attach_message_parts(conn, rows)

    def review_queue(self, conn, *, status='pending', source='', min_score=None,
                     order='score', limit=20, offset=0):
        source = _text(source, 'nguồn', 20)
        if source and not re.fullmatch(r'[1-9][0-9]{0,12}', source):
            raise DashboardError('Nguồn phải là ID số nguyên dương.')
        try:
            reviews.pagination(limit, offset)
            ordering = reviews.queue_order(order)
            selected, args = reviews.queue_query(conn, status=status,
                entity_id=int(source) if source else None, min_score=min_score)
        except ValueError as exc:
            raise DashboardError(str(exc)) from None
        total = conn.execute('SELECT COUNT(*) FROM (' + selected + ')', args).fetchone()[0]
        rows = [dict(row) for row in conn.execute(self._message_select(conn) +
            ' WHERE m.id IN (' + selected + ') ORDER BY ' + ordering + ' LIMIT ? OFFSET ?',
            [*args, limit, offset])]
        self._prepare_message_rows(conn, rows)
        return {'items': rows, 'total': total, 'limit': limit, 'offset': offset,
                'review_stats': reviews.stats(conn), 'reviews_supported': reviews.supported(conn),
                'all_total': conn.execute('SELECT COUNT(*) FROM messages').fetchone()[0]}

    def message_ids(self, conn, query="", label="", level="", username="", ids="", source="", limit=5000, kind="", telegram_status="", author=""):
        """Select every message matching the filters, capped so one click stays bounded."""
        sql, args = self._message_filters(conn, query, label, level, username, ids, source, self._message_id_select(conn), kind, telegram_status, author)
        total = conn.execute("SELECT COUNT(*) FROM (" + sql + ")", args).fetchone()[0]
        rows = conn.execute(sql + " ORDER BY m.posted_at DESC,m.id DESC LIMIT ?", [*args, limit + 1]).fetchall()
        wanted = [int(row[0]) for row in rows[:limit]]
        return {"ids": wanted, "total": total, "truncated": len(rows) > limit}

    def message_detail(self, conn, message_id):
        row = conn.execute(self._message_select(conn) + " WHERE m.id=?", (message_id,)).fetchone()
        if row is None:
            raise DashboardError("Không tìm thấy tin nhắn.", "not_found", 404)
        message = dict(row)
        message["url"] = _safe_url(message["url"])
        message["classification_stale"] = bool(message["classification_stale"])
        attach_message_parts(conn, [message])
        entity = dict(conn.execute("SELECT e.id,e.username,e.title,e.kind,e.namespace,e.peer_type,e.telegram_id,e.first_seen,e.last_seen FROM entities e JOIN messages m ON e.id=m.entity_id WHERE m.id=?", (message_id,)).fetchone())
        analyses = []
        for raw in conn.execute(
                "SELECT run_id,score,level,category,analyzer_version,analysis_json FROM analyses "
                "WHERE message_id=? ORDER BY run_id DESC LIMIT 100", (message_id,)):
            item = {key: raw[key] for key in ("run_id", "score", "level", "category", "analyzer_version")}
            try:
                detail = json.loads(raw["analysis_json"] or "{}")
            except (TypeError, ValueError):
                detail = {}
            if not isinstance(detail, dict):
                detail = {}
            item["summary"] = str(detail.get("summary") or "")[:400]
            item["context"] = str(detail.get("context") or "")[:40]
            item["requires_review"] = bool(detail.get("requires_review"))
            item["rubric_version"] = str(detail.get("rubric_version") or "")[:80]
            item["category_vi"] = analysis_category_vi(detail)[:80]
            signals = []
            for signal in detail.get("signals") or []:
                if not isinstance(signal, dict):
                    continue
                points = signal.get("points")
                matched = [str(term)[:80] for term in signal.get("matched") or [] if isinstance(term, str)]
                signals.append({
                    "label": str(signal.get("label_vi") or signal.get("label") or "")[:80],
                    "points": points if isinstance(points, (int, float)) and not isinstance(points, bool) else None,
                    "matched": matched[:6],
                })
            item["signals"] = signals[:10]
            analyses.append(item)
        classifications = []
        if "message_classifications" in self._tables(conn):
            current = conn.execute("SELECT text FROM messages WHERE id=?", (message_id,)).fetchone()[0]
            for r in conn.execute("SELECT id,created_at,model,provider,status,label,error_code,substr(input_text,1,16000) AS input_text,input_sha256 FROM message_classifications WHERE message_row_id=? ORDER BY id DESC LIMIT 100", (message_id,)):
                item = dict(r)
                item["stale"] = item["input_sha256"] != hashlib.sha256(current.encode()).hexdigest()
                classifications.append(item)
        available = reviews.supported(conn)
        message["review"] = reviews.current_reviews(conn, [message_id], include_stale=True).get(message_id)
        history = reviews.history(conn, message_id) if available else []
        text = conn.execute("SELECT text FROM messages WHERE id=?", (message_id,)).fetchone()[0]
        for review in history:
            review["stale"] = review["text_sha256"] != hashlib.sha256(text.encode()).hexdigest()
        versions = [dict(r) for r in conn.execute(
            "SELECT id,captured_at,text FROM message_versions WHERE message_id=? ORDER BY id DESC", (message_id,))] if "message_versions" in self._tables(conn) else []
        return {"versions": versions, "message": message, "analyses": analyses, "classifications": classifications, "entity": entity,
                'reviews': history, 'reviews_supported': available}

    def sources(self, conn):
        joins, classified = reviews._joins(conn)
        fields, args = [], []
        for name, (sql, values) in (('flagged', reviews._flagged(classified)),
                                  ('flagged_heuristic', reviews._heuristic_flagged()),
                                  ('flagged_jev', reviews._jev_flagged(classified))):
            fields.append(f'COALESCE(SUM(CASE WHEN {sql} THEN 1 ELSE 0 END),0) AS {name}')
            args.extend(values)
        # Keep collected sources with zero messages as well as message sources.
        aggregates = 'SELECT m.entity_id,COUNT(*) AS message_count,' + ','.join(fields) + joins + ' GROUP BY m.entity_id'
        return [dict(r) for r in conn.execute(f'''SELECT e.id,e.username,e.title,e.kind,e.namespace,
            COALESCE(s.message_count,0) AS message_count,COALESCE(s.flagged,0) AS flagged,
            COALESCE(s.flagged_heuristic,0) AS flagged_heuristic,COALESCE(s.flagged_jev,0) AS flagged_jev
            FROM entities e LEFT JOIN ({aggregates}) s ON s.entity_id=e.id
            WHERE {_COLLECTED_SOURCE_SQL}
            ORDER BY message_count DESC,e.id DESC LIMIT 500''', args)]

    def runs(self, conn, limit=200):
        return [dict(r) for r in conn.execute("""SELECT r.id,r.created_at,r.tool,r.source,r.backend,COUNT(rm.message_id) AS total
            FROM runs r LEFT JOIN run_messages rm ON rm.run_id=r.id GROUP BY r.id ORDER BY r.id DESC LIMIT ?""", (limit,))]

    def _heuristic_distribution(self, conn):
        """Latest heuristic analysis per message: levels for every message and
        categories for those with a signal (score >= Suspicious threshold).

        One grouped query for all sources, like the Jev distribution."""
        if "analyses" not in self._tables(conn):
            return _heuristic_payload(_empty_heuristic()), {}
        joins, _ = reviews._joins(conn, classifications=False)
        rows = conn.execute(f"""SELECT m.entity_id,
            CASE WHEN a.score IS NULL THEN 'unscored' WHEN a.score>=? THEN 'High-risk'
                 WHEN a.score>=? THEN 'Suspicious' ELSE 'Normal' END AS level,
            CASE WHEN a.score>=? THEN {reviews.HEURISTIC_CATEGORY_SQL} END AS category,
            COUNT(*) AS count{joins} GROUP BY 1,2,3""",
            (THRESHOLD_HIGH_RISK, THRESHOLD_SUSPICIOUS, THRESHOLD_SUSPICIOUS)).fetchall()
        keys = {name: key for key, name in LABELS_VI.items()}
        total, per_source = _empty_heuristic(), {}
        for row in rows:
            source = per_source.setdefault(row["entity_id"], _empty_heuristic())
            category = None
            if row["level"] in ("High-risk", "Suspicious"):
                # Old snapshots stored the Vietnamese name; unknown/empty stays visible as "other".
                category = keys.get(row["category"], row["category"]) or "other"
            for bucket in (total, source):
                bucket["levels"][row["level"]] += row["count"]
                if category:
                    bucket["categories"][category] = bucket["categories"].get(category, 0) + row["count"]
        return _heuristic_payload(total), {key: _heuristic_payload(value) for key, value in per_source.items()}

    def overview(self, conn):
        tables = self._tables(conn)
        counts = {name: conn.execute("SELECT COUNT(*) FROM " + name).fetchone()[0] for name in ("messages", "runs")}
        counts["entities"] = conn.execute(f"SELECT COUNT(*) FROM entities e WHERE {_COLLECTED_SOURCE_SQL}").fetchone()[0]
        labels = []
        source_labels = {}
        if "message_classifications" in tables:
            # Choose the latest attempt before checking validity: a newer error or
            # stale input must never resurrect an older successful judgment.
            current = """ FROM message_classifications c JOIN messages m ON m.id=c.message_row_id
                WHERE c.status='success' AND c.input_text=m.text AND c.id=(SELECT MAX(c2.id) FROM message_classifications c2 WHERE c2.message_row_id=c.message_row_id)
                AND c.message_row_id IS NOT NULL"""
            labels = [dict(r) for r in conn.execute("SELECT c.label,COUNT(*) AS count" + current + " GROUP BY c.label ORDER BY count DESC,c.label")]
            # One grouped query for all entities, never a query per source or a
            # username/title join that could merge different namespaces/entities.
            for row in conn.execute("SELECT m.entity_id,c.label,COUNT(*) AS count" + current + " GROUP BY m.entity_id,c.label ORDER BY count DESC,c.label"):
                source_labels.setdefault(row["entity_id"], []).append({"label": row["label"], "count": row["count"]})
        counts["classified"] = sum(r["count"] for r in labels)
        counts.update(reviews.flagged_counts(conn))
        sources = self.sources(conn)
        for source in sources:
            source["labels"] = source_labels.get(source["id"], [])
            source["classified_count"] = sum(r["count"] for r in source["labels"])
            source["flagged_count"] = source['flagged']
        heuristic, source_heuristic = self._heuristic_distribution(conn)
        for source in sources:
            source["heuristic"] = source_heuristic.get(source["id"]) or _heuristic_payload(_empty_heuristic())
        counts["image_analyses"] = conn.execute("SELECT COUNT(*) FROM image_analyses").fetchone()[0] if "image_analyses" in tables else 0
        counts["video_analyses"] = conn.execute("SELECT COUNT(*) FROM video_analyses").fetchone()[0] if "video_analyses" in tables else 0
        daily_rows = conn.execute("SELECT date(COALESCE(posted_at,collected_at)) AS day,COUNT(*) AS count FROM messages WHERE date(COALESCE(posted_at,collected_at)) IS NOT NULL GROUP BY day ORDER BY day DESC LIMIT 14").fetchall()
        daily = []
        if daily_rows:
            end = date.fromisoformat(daily_rows[0]["day"])
            start = end - timedelta(days=13)
            values = {r["day"]: r["count"] for r in daily_rows}
            daily = [{"day": (start + timedelta(days=i)).isoformat(), "count": values.get((start + timedelta(days=i)).isoformat(), 0)} for i in range(14)]
        return {"counts": counts, "labels": labels, "heuristic": heuristic, "daily": daily, "sources": sources,
                'review_stats': reviews.stats(conn), 'reviews_supported': reviews.supported(conn),
                "recent_runs": self.runs(conn, 10), "recent_messages": self.messages(conn, limit=10)["items"]}

    def profiles(self, conn, query=""):
        from .. import dashboard_service as ds

        query = _text(query, "từ khoá", 256).lower()
        rows = conn.execute("""SELECT p.profile_json,e.username,e.title,e.kind,e.namespace FROM profile_snapshots p
            JOIN entities e ON p.entity_id=e.id WHERE p.run_id=(SELECT MAX(p2.run_id) FROM profile_snapshots p2 WHERE p2.entity_id=p.entity_id)
            AND (instr(lower(COALESCE(e.username,'')),?)>0 OR instr(lower(e.title),?)>0) ORDER BY p.run_id DESC LIMIT 200""", (query, query))
        items = []
        for r in rows:
            raw = ds._json(r["profile_json"], {})
            if not isinstance(raw, dict):
                raw = {}
            item = {k: r[k] for k in ("username", "title", "kind", "namespace")}
            for key in ("phone", "has_photo"):
                if key in raw:
                    item[key] = _public_value(raw[key])
            item["bio"] = _public_value(raw.get("bio") or raw.get("about") or "")
            item["participants_count"] = _public_value(raw.get("participants_count") if raw.get("participants_count") is not None else raw.get("members") if raw.get("members") is not None else raw.get("subscribers"))
            item["common_groups"] = [{k: _public_value(g[k]) for k in ("id", "username", "title", "kind") if k in g}
                                     for g in raw.get("common_groups", [])[:100] if isinstance(g, dict)] if isinstance(raw.get("common_groups", []), list) else []
            item["photo_url"] = self._media_ref(raw.get("photo_path"), IMAGE_TYPES)
            items.append(item)
        return {"items": items, "total": len(items)}

    def search_results(self, conn, limit=100, run_id=None, exclude_collected=True):
        """Nguồn **mới** tìm được theo từ khoá.

        * mặc định chỉ đọc lượt tìm gần nhất (không trộn các lượt cũ),
        * bỏ nguồn đã có tin nhắn hoặc bản tổng kết thu thập trong DB,
        * `run_id` và `exclude_collected` cho phép ghi đè khi cần xem lịch sử.
        """
        from .. import dashboard_service as ds

        limit = max(1, min(int(limit), 200))
        if "search_results" not in self._tables(conn):
            return {"items": [], "total": 0, "run_id": None}
        if run_id is None:
            row = conn.execute("SELECT MAX(run_id) FROM search_results").fetchone()
            run_id = row[0] if row else None
        if run_id is None:
            return {"items": [], "total": 0, "run_id": None}
        query = ("SELECT s.run_id, e.username, e.title, e.peer_type, e.telegram_id, s.keywords_json, s.result_json "
                 "FROM search_results s JOIN entities e ON e.id = s.entity_id WHERE s.run_id = ?")
        public_filter = (" AND CASE WHEN json_valid(s.result_json) THEN "
                         "COALESCE(json_type(s.result_json,'$.public'),'')!='false' ELSE 1 END")
        query += public_filter
        if exclude_collected:
            query += f" AND NOT {_COLLECTED_SOURCE_SQL}"
        query += " ORDER BY e.username LIMIT ?"
        rows = conn.execute(query, (run_id, limit)).fetchall()
        count_query = ("SELECT COUNT(*) FROM search_results s JOIN entities e ON e.id = s.entity_id "
                       "WHERE s.run_id = ?")
        count_query += public_filter
        if exclude_collected:
            count_query += f" AND NOT {_COLLECTED_SOURCE_SQL}"
        total = conn.execute(count_query, (run_id,)).fetchone()[0]
        items = []
        for row in rows:
            username = row["username"] or ""
            result = ds._json(row["result_json"], {})
            if not isinstance(result, dict):
                result = {}
            items.append({"run_id": row["run_id"], "username": username,
                          "title": row["title"] or username,
                          "kind": row["peer_type"] or "unknown",
                          "telegram_id": row["telegram_id"],
                          "keywords": ds._json(row["keywords_json"], []),
                          "subscribers": result.get("subscribers"),
                          "similar_to": result.get("similar_to", [])})
        return {"items": items, "total": total, "run_id": run_id}


def _empty_heuristic():
    return {"levels": {"High-risk": 0, "Suspicious": 0, "Normal": 0, "unscored": 0}, "categories": {}}


def _heuristic_payload(bucket):
    categories = sorted(bucket["categories"].items(), key=lambda item: (-item[1], item[0]))
    return {"levels": dict(bucket["levels"]),
            "signals": bucket["levels"]["High-risk"] + bucket["levels"]["Suspicious"],
            "categories": [{"label": label, "count": count} for label, count in categories]}
