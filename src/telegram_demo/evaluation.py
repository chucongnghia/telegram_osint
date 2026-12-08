"""Offline evaluation of incitement.assess; standard library only.

Rates with no denominator are None, never evidence of perfect performance.
Gold votes are independent for label and flag; a tie in either excludes the id.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timezone
import hashlib
from itertools import combinations
import json
import math
from pathlib import Path
import random
import sqlite3
from statistics import NormalDist, mean

from . import incitement
from . import reviews

NO_CATEGORY = "__none__"


def review_labels(database, *, since=None, reviewer=None) -> tuple[list[dict], dict]:
    """Read each reviewer's latest vote per message, without creating/migrating a DB.

    Filters apply after latest-per-reviewer selection. Hash mismatches exclude
    old judgements even when a message version with that text is still available.
    """
    if since is not None:
        try:
            instant = datetime.fromisoformat(since.replace('Z', '+00:00'))
            if instant.tzinfo is None:
                instant = instant.replace(tzinfo=timezone.utc)
            since = instant.astimezone(timezone.utc).isoformat()
        except (ValueError, TypeError, AttributeError):
            raise ValueError('--since phải là thời gian ISO hợp lệ') from None
    if reviewer is not None:
        reviewer = reviews.validate_review(status='confirmed', reviewer=reviewer)
    uri = Path(database).expanduser().resolve().as_uri() + '?mode=ro'
    rows = []
    counts = dict.fromkeys(('exported', 'skipped_text_changed', 'skipped_no_label', 'skipped_no_flag'), 0)
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA query_only=ON')
        conn.execute('BEGIN')
        if not reviews.supported(conn):
            raise ValueError('Database chưa hỗ trợ duyệt; cần nâng cấp schema v8 bằng thao tác ghi')
        sql = """SELECT r.*,m.text FROM message_reviews r JOIN messages m ON m.id=r.message_row_id
            WHERE r.id=(SELECT MAX(r2.id) FROM message_reviews r2
                WHERE r2.message_row_id=r.message_row_id AND r2.reviewer=r.reviewer)"""
        args = []
        if since is not None:
            sql += ' AND julianday(r.created_at)>=julianday(?)'
            args.append(since)
        if reviewer is not None:
            sql += ' AND r.reviewer=?'
            args.append(reviewer)
        for row in conn.execute(sql + ' ORDER BY r.message_row_id,r.reviewer', args):
            if hashlib.sha256(row['text'].encode('utf-8')).hexdigest() != row['text_sha256']:
                counts['skipped_text_changed'] += 1
                continue
            if row['label'] is None:
                counts['skipped_no_label'] += 1
                continue
            flag = row['flag']
            if flag is None:
                if row['status'] == 'needs_more_info':
                    counts['skipped_no_flag'] += 1
                    continue
                flag = row['status'] in ('confirmed', 'escalated')
            rows.append({'id': f"db:{row['message_row_id']}", 'text': row['text'],
                         'label': row['label'], 'flag': bool(flag),
                         'annotator': row['reviewer'], 'notes': row['note']})
    counts['exported'] = len(rows)
    return rows, counts


def load_labels(paths) -> list[dict]:
    """Validate JSONL, including cross-file text consistency and unique raters."""
    rows = []
    texts = {}
    seen = set()
    for path in paths:
        with Path(path).open(encoding="utf-8") as stream:
            for number, line in enumerate(stream, 1):
                if not line.strip():
                    continue
                location = f"{path}:{number}"
                try:
                    row = json.loads(line)
                except ValueError as exc:
                    raise ValueError(f"{location}: JSON không hợp lệ") from exc
                if not isinstance(row, dict):
                    raise ValueError(f"{location}: cần một object JSON")
                for key in ("id", "text", "annotator"):
                    if not isinstance(row.get(key), str):
                        raise ValueError(f"{location}: {key} phải là chuỗi")
                if not row["id"].strip() or not row["annotator"].strip():
                    raise ValueError(f"{location}: id và annotator không được rỗng")
                if row.get("label") not in incitement.LABELS:
                    raise ValueError(f"{location}: label phải thuộc incitement.LABELS")
                if type(row.get("flag")) is not bool:
                    raise ValueError(f"{location}: flag phải là true/false (chưa gán nhãn?)")
                if "notes" in row and not isinstance(row["notes"], str):
                    raise ValueError(f"{location}: notes phải là chuỗi")
                identity = (row["id"], row["annotator"])
                if identity in seen:
                    raise ValueError(f"{location}: trùng id/annotator {identity!r}")
                if row["id"] in texts and texts[row["id"]] != row["text"]:
                    raise ValueError(f"{location}: cùng id nhưng text khác nhau")
                seen.add(identity)
                texts[row["id"]] = row["text"]
                rows.append(row)
    return rows


def majority_vote(rows) -> tuple[list[dict], dict]:
    """Use the unique most frequent vote; exclude ties in either gold field."""
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["id"]].append(row)
    gold, excluded = [], []
    label_ties = flag_ties = 0
    for identity, annotations in grouped.items():
        winners = {}
        tied = []
        for field in ("label", "flag"):
            counts = Counter(row[field] for row in annotations)
            choices = [value for value, count in counts.items() if count == max(counts.values())]
            if len(choices) != 1:
                tied.append(field)
            else:
                winners[field] = choices[0]
        if tied:
            label_ties += "label" in tied
            flag_ties += "flag" in tied
            excluded.append({"id": identity, "fields": tied})
        else:
            gold.append({"id": identity, "text": annotations[0]["text"], **winners})
    return gold, {"total_ids": len(grouped), "included_ids": len(gold),
                  "excluded_ties": len(excluded), "label_ties": label_ties,
                  "flag_ties": flag_ties, "excluded": excluded}


def wilson_interval(successes: int, total: int, confidence: float = 0.95):
    """Two-sided Wilson score interval; no observations -> None."""
    if not 0 <= successes <= total or not 0 < confidence < 1:
        raise ValueError("invalid Wilson interval arguments")
    if total == 0:
        return None
    z = NormalDist().inv_cdf(0.5 + confidence / 2)
    p = successes / total
    denominator = 1 + z * z / total
    center = (p + z * z / (2 * total)) / denominator
    radius = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denominator
    return [max(0.0, center - radius), min(1.0, center + radius)]


def _harmonic(precision, recall):
    return 2 * precision * recall / (precision + recall) if precision + recall else 0.0


def binary_metrics(gold, predicted) -> dict:
    """Confusion counts, P/R/F1 and Wilson-based intervals (see report methods)."""
    gold, predicted = list(gold), list(predicted)
    if len(gold) != len(predicted):
        raise ValueError("gold and predicted lengths differ")
    counts = Counter((bool(g), bool(p)) for g, p in zip(gold, predicted))
    tp, fp = counts[True, True], counts[False, True]
    fn, tn = counts[True, False], counts[False, False]
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    f1 = 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else None
    # F1 is not binomial. Combine simultaneous P/R Wilson intervals using
    # Bonferroni (97.5% each) and monotonicity of the harmonic mean.
    p_bounds = wilson_interval(tp, tp + fp, 0.975)
    r_bounds = wilson_interval(tp, tp + fn, 0.975)
    f_bounds = ([_harmonic(p_bounds[i], r_bounds[i]) for i in (0, 1)]
                if p_bounds is not None and r_bounds is not None else None)
    return {"tp": tp, "fp": fp, "fn": fn, "tn": tn,
            "precision": precision, "recall": recall, "f1": f1,
            "precision_ci95": wilson_interval(tp, tp + fp),
            "recall_ci95": wilson_interval(tp, tp + fn), "f1_ci95": f_bounds}


def threshold_sweep(scored) -> dict:
    scored = list(scored)
    rows = [{"threshold": threshold, **binary_metrics(
        (row["flag"] for row in scored),
        (row["score"] >= threshold for row in scored))}
        for threshold in range(0, 101, 5)]
    defined = [row for row in rows if row["f1"] is not None]
    best = max(defined, key=lambda row: row["f1"]) if defined else None
    precise = next((row for row in rows if row["precision"] is not None
                    and row["precision"] >= 0.9), None)
    return {"rows": rows, "best_f1_threshold": best["threshold"] if best else None,
            "lowest_precision_90_threshold": precise["threshold"] if precise else None}


def inter_annotator_agreement(rows) -> dict:
    """Cohen's kappa on shared ids per rater pair, then unweighted pair means."""
    grouped = defaultdict(dict)
    for row in rows:
        grouped[row["id"]][row["annotator"]] = row["flag"]
    tables = defaultdict(Counter)
    for annotations in grouped.values():
        for a, b in combinations(sorted(annotations), 2):
            tables[a, b][annotations[a], annotations[b]] += 1
    pairs = []
    for (a, b), table in sorted(tables.items()):
        n = sum(table.values())
        observed = (table[False, False] + table[True, True]) / n
        a_positive = sum(count for (x, _), count in table.items() if x) / n
        b_positive = sum(count for (_, y), count in table.items() if y) / n
        expected = a_positive * b_positive + (1 - a_positive) * (1 - b_positive)
        kappa = (observed - expected) / (1 - expected) if expected < 1 else None
        pairs.append({"annotators": [a, b], "shared_ids": n,
                      "table": [[table[False, False], table[False, True]],
                                [table[True, False], table[True, True]]],
                      "percent_agreement": observed * 100, "kappa": kappa})
    kappas = [pair["kappa"] for pair in pairs if pair["kappa"] is not None]
    return {"multi_annotator_ids": sum(len(a) >= 2 for a in grouped.values()),
            "pairs": pairs,
            "percent_agreement": mean(p["percent_agreement"] for p in pairs) if pairs else None,
            "kappa": mean(kappas) if kappas else None,
            "defined_kappa_pairs": len(kappas)}


def category_metrics(scored) -> dict:
    categories = [*incitement.LABELS, NO_CATEGORY]
    confusion = {label: dict.fromkeys(categories, 0) for label in incitement.LABELS}
    scored = list(scored)
    for row in scored:
        confusion[row["label"]][row["category"] or NO_CATEGORY] += 1
    per_category = {}
    for label in categories:
        metrics = binary_metrics((r["label"] == label for r in scored),
                                 ((r["category"] or NO_CATEGORY) == label for r in scored))
        per_category[label] = {"support": metrics["tp"] + metrics["fn"],
                               "predicted": metrics["tp"] + metrics["fp"], **metrics}
    return {"gold_labels": list(incitement.LABELS), "predicted_categories": categories,
            "confusion": confusion, "per_category": per_category}


def _worst_errors(scored, threshold, limit=10):
    errors = {}
    for name, flag, reverse in (("false_positives", False, True), ("false_negatives", True, False)):
        wrong = [r for r in scored if r["flag"] == flag
                 and (r["score"] >= threshold) != flag]
        wrong.sort(key=lambda row: (-row["score"] if reverse else row["score"], row["id"]))
        errors[name] = [{key: row[key] for key in ("id", "score", "category")} |
                        {"text": row["text"][:200]} for row in wrong[:limit]]
    return errors


def evaluate(rows) -> dict:
    rows = list(rows)
    gold, votes = majority_vote(rows)
    # Assess each unique text/id even when votes tie; only resolved ids enter metrics.
    assessments = {row["id"]: incitement.assess(row["text"])
                   for row in {r["id"]: r for r in rows}.values()}
    scored = [{**row, "score": assessments[row["id"]]["score"],
               "category": assessments[row["id"]]["category"]} for row in gold]
    thresholds = {"suspicious": incitement.THRESHOLD_SUSPICIOUS,
                  "high_risk": incitement.THRESHOLD_HIGH_RISK}
    binary = {name: {"threshold": value, **binary_metrics(
        (r["flag"] for r in scored), (r["score"] >= value for r in scored)),
        **_worst_errors(scored, value)} for name, value in thresholds.items()}
    return {"schema_version": 1, "rubric_version": incitement.RUBRIC_VERSION,
            "annotation_count": len(rows), "votes": votes,
            "methods": {
                "gold": "Unique most frequent label and flag; either tie excludes the whole id.",
                "undefined": "null means zero denominator or undefined kappa; F1 uses 2TP/(2TP+FP+FN).",
                "precision_recall_ci95": "Two-sided Wilson score intervals, 95%.",
                "f1_ci95": "Approximate conservative Wilson-derived envelope: harmonic mean of "
                             "97.5% P/R interval endpoints (Bonferroni); F1 is not binomial.",
                "agreement": "Unweighted mean across annotator pairs on their shared ids before "
                             "tie exclusion; undefined kappas omitted from mean.",
                "sweep": "Inclusive score >= threshold; best F1 ties choose lowest threshold; "
                         "precision target uses point estimate, not CI lower bound.",
                "no_category": f"{NO_CATEGORY} represents assess category=None, not a gold label.",
                "errors": "At most 10 per error type per configured threshold; text cut to 200 characters."},
            "binary": binary, "categories": category_metrics(scored),
            "threshold_sweep": threshold_sweep(scored),
            "agreement": inter_annotator_agreement(rows)}


def template_rows(database=None, *, limit=300, random_seed=0) -> list[dict]:
    """Sample two strata using bounded reservoirs; never initialize/update the DB.

    Odd limits prefer one extra flagged row. If a stratum is small, backfill from
    the other. Order is shuffled so reviewers cannot infer heuristic judgments.
    """
    if limit < 1:
        raise ValueError("limit phải >= 1")
    if database is None:
        return []
    rng = random.Random(random_seed)
    pools, counts = {True: [], False: []}, Counter()
    uri = Path(database).expanduser().resolve().as_uri() + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    try:
        for identity, text in connection.execute("SELECT id, text FROM messages ORDER BY id"):
            if not isinstance(text, str) or not text.strip():
                continue
            assessment = incitement.assess(text)
            flag = incitement.is_flagged(assessment["score"], assessment["category"])
            counts[flag] += 1
            pool = pools[flag]
            row = {"id": str(identity), "text": text, "label": "", "flag": None,
                   "annotator": "", "notes": ""}
            if len(pool) < limit:
                pool.append(row)
            else:
                index = rng.randrange(counts[flag])
                if index < limit:
                    pool[index] = row
    finally:
        connection.close()
    flagged = min((limit + 1) // 2, len(pools[True]))
    unflagged = min(limit - flagged, len(pools[False]))
    flagged = min(limit - unflagged, len(pools[True]))
    selected = rng.sample(pools[True], flagged) + rng.sample(pools[False], unflagged)
    rng.shuffle(selected)
    return selected


def vietnamese_summary(report) -> str:
    def rate(value):
        return "—" if value is None else f"{value:.3f}"

    votes = report["votes"]
    lines = ["ĐÁNH GIÁ HEURISTIC (ngoại tuyến)",
             f"Phiếu: {report['annotation_count']} | ID: {votes['total_ids']} | "
             f"Dùng: {votes['included_ids']} | Loại do hòa phiếu: {votes['excluded_ties']}",
             "Ngưỡng     TP   FP   FN   TN   Precision  Recall    F1"]
    for metrics in report["binary"].values():
        lines.append(f"≥{metrics['threshold']:<8} {metrics['tp']:4} {metrics['fp']:4} "
                     f"{metrics['fn']:4} {metrics['tn']:4}   {rate(metrics['precision']):>7}  "
                     f"{rate(metrics['recall']):>6}  {rate(metrics['f1']):>6}")
    sweep = report["threshold_sweep"]
    lines.append(f"Quét 0..100/5: F1 tốt nhất tại {sweep['best_f1_threshold']}; "
                 f"ngưỡng thấp nhất precision ≥0.9: {sweep['lowest_precision_90_threshold']}")
    agreement = report["agreement"]
    lines.append(f"Đồng thuận: {rate(agreement['percent_agreement'])}% | "
                 f"Cohen kappa: {rate(agreement['kappa'])} | "
                 f"cặp người gán nhãn: {len(agreement['pairs'])}")
    lines.append("Khoảng Wilson 95%, ma trận nhãn và lỗi điển hình: xem báo cáo JSON (--out).")
    return "\n".join(lines)
