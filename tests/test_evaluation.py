"""Offline evaluation arithmetic, voting, sampling, privacy and launcher checks."""
from __future__ import annotations

import ast
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from telegram_demo import evaluation as ev, incitement
from telegram_demo.private_io import write_private_jsonl

SEED = ROOT / "tests" / "fixtures" / "eval_seed.jsonl"


def annotation(identity="1", annotator="a", flag=True, label="threat", text="demo"):
    return {"id": identity, "text": text, "label": label, "flag": flag,
            "annotator": annotator}


class MetricTests(unittest.TestCase):
    def test_known_confusion_counts_and_rates(self):
        result = ev.binary_metrics([True, True, True, False, False, False],
                                   [True, True, False, True, False, False])
        self.assertEqual([result[k] for k in ("tp", "fp", "fn", "tn")], [2, 1, 1, 2])
        for key in ("precision", "recall", "f1"):
            self.assertAlmostEqual(result[key], 2 / 3)
            self.assertLess(result[key + "_ci95"][0], result[key])
            self.assertGreater(result[key + "_ci95"][1], result[key])

    def test_known_wilson_interval(self):
        lower, upper = ev.wilson_interval(5, 10)
        self.assertAlmostEqual(lower, 0.236593090512564, places=12)
        self.assertAlmostEqual(upper, 0.763406909487436, places=12)
        self.assertIsNone(ev.wilson_interval(0, 0))
        self.assertAlmostEqual(ev.wilson_interval(0, 10)[1], 0.277532799862889, places=12)
        with self.assertRaises(ValueError):
            ev.wilson_interval(2, 1)

    def test_empty_and_zero_denominators(self):
        empty = ev.binary_metrics([], [])
        self.assertEqual([empty[k] for k in ("tp", "fp", "fn", "tn")], [0, 0, 0, 0])
        for key in ("precision", "recall", "f1", "precision_ci95", "recall_ci95", "f1_ci95"):
            self.assertIsNone(empty[key])
        missed = ev.binary_metrics([True], [False])
        self.assertIsNone(missed["precision"])
        self.assertEqual(missed["recall"], 0)
        self.assertEqual(missed["f1"], 0)
        with self.assertRaises(ValueError):
            ev.binary_metrics([True], [])

    def test_sweep_best_threshold_and_inclusive_boundary(self):
        scored = [{"score": s, "flag": f} for s, f in
                  ((80, True), (40, True), (35, False), (10, False))]
        result = ev.threshold_sweep(scored)
        self.assertEqual(len(result["rows"]), 21)
        self.assertEqual(result["best_f1_threshold"], 40)
        self.assertEqual(result["lowest_precision_90_threshold"], 40)
        self.assertEqual(result["rows"][8]["f1"], 1)
        self.assertEqual(result["rows"][0]["fp"], 2)
        self.assertEqual(result["rows"][-1]["fn"], 2)
        self.assertIsNone(ev.threshold_sweep([])["best_f1_threshold"])
        self.assertIsNone(ev.threshold_sweep([{"score": 100, "flag": False}])[
            "lowest_precision_90_threshold"])

    def test_best_f1_ties_choose_lowest_threshold(self):
        result = ev.threshold_sweep([{"score": 80, "flag": True}, {"score": 10, "flag": False}])
        self.assertEqual(result["best_f1_threshold"], 15)

    def test_category_confusion_keeps_none_and_unused_labels(self):
        result = ev.category_metrics([
            {"label": "threat", "category": "threat"},
            {"label": "criticism", "category": "threat"},
            {"label": "criticism", "category": None}])
        self.assertEqual(result["confusion"]["criticism"][ev.NO_CATEGORY], 1)
        threat = result["per_category"]["threat"]
        self.assertEqual(threat["precision"], 0.5)
        self.assertEqual(threat["recall"], 1)
        self.assertEqual(result["per_category"]["criticism"]["recall"], 0)
        self.assertIsNone(result["per_category"]["call_to_violence"]["recall"])


class VoteAndAgreementTests(unittest.TestCase):
    def test_majority_and_tie_exclusion(self):
        rows = [annotation("win", "a"), annotation("win", "b"),
                annotation("win", "c", False, "criticism"),
                annotation("label_tie", "a"), annotation("label_tie", "b", True, "criticism"),
                annotation("flag_tie", "a"), annotation("flag_tie", "b", False),
                annotation("both", "a"), annotation("both", "b", False, "criticism")]
        gold, counts = ev.majority_vote(rows)
        self.assertEqual(gold, [{"id": "win", "text": "demo", "label": "threat", "flag": True}])
        self.assertEqual(counts["total_ids"], 4)
        self.assertEqual(counts["excluded_ties"], 3)
        self.assertEqual(counts["label_ties"], 2)
        self.assertEqual(counts["flag_ties"], 2)

    def test_unique_most_frequent_category_wins_without_absolute_majority(self):
        rows = [annotation(annotator=str(i), label=label) for i, label in enumerate(
            ("threat", "threat", "criticism", "call_to_protest"))]
        gold, _ = ev.majority_vote(rows)
        self.assertEqual(gold[0]["label"], "threat")

    def test_kappa_known_two_by_two_table(self):
        rows = []
        identity = 0
        for a, b, count in ((False, False, 20), (False, True, 5),
                            (True, False, 10), (True, True, 15)):
            for _ in range(count):
                rows.extend([annotation(str(identity), "a", a), annotation(str(identity), "b", b)])
                identity += 1
        result = ev.inter_annotator_agreement(rows)
        self.assertEqual(result["multi_annotator_ids"], 50)
        self.assertEqual(result["percent_agreement"], 70)
        self.assertAlmostEqual(result["kappa"], 0.4)
        self.assertEqual(result["pairs"][0]["table"], [[20, 5], [10, 15]])

    def test_three_annotators_average_pairwise_and_missing_annotations(self):
        rows = [annotation(str(i), a, flag) for i, flags in enumerate(
            ((False, False, True), (True, True, False))) for a, flag in zip("abc", flags)]
        rows.append(annotation("only_a", "a"))
        result = ev.inter_annotator_agreement(rows)
        self.assertEqual(len(result["pairs"]), 3)
        self.assertAlmostEqual(result["percent_agreement"], 100 / 3)
        self.assertAlmostEqual(result["kappa"], -1 / 3)
        self.assertTrue(all(pair["shared_ids"] == 2 for pair in result["pairs"]))

    def test_constant_raters_have_undefined_kappa(self):
        result = ev.inter_annotator_agreement([annotation(annotator="a"), annotation(annotator="b")])
        self.assertEqual(result["percent_agreement"], 100)
        self.assertIsNone(result["kappa"])
        self.assertEqual(result["defined_kappa_pairs"], 0)

    def test_full_report_scores_each_id_once_and_ranks_errors(self):
        rows = [annotation("fp1", flag=False, text="x" * 240), annotation("fp2", flag=False),
                annotation("fn1"), annotation("fn2"),
                annotation("tie", "a"), annotation("tie", "b", False)]
        assessments = [{"score": s, "category": "threat"} for s in (90, 60, 0, 20, 40)]
        with patch.object(incitement, "assess", side_effect=assessments) as assess:
            report = ev.evaluate(rows)
        self.assertEqual(assess.call_count, 5)
        suspicious = report["binary"]["suspicious"]
        self.assertEqual([suspicious[k] for k in ("tp", "fp", "fn", "tn")], [0, 2, 2, 0])
        self.assertEqual([r["id"] for r in suspicious["false_positives"]], ["fp1", "fp2"])
        self.assertEqual([r["id"] for r in suspicious["false_negatives"]], ["fn1", "fn2"])
        self.assertEqual(len(suspicious["false_positives"][0]["text"]), 200)
        self.assertEqual(report["votes"]["excluded_ties"], 1)
        self.assertEqual(report["agreement"]["multi_annotator_ids"], 1)
        self.assertEqual(report["binary"]["high_risk"]["fp"], 2)
        json.dumps(report, allow_nan=False)


class FileAndCLITests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)

    def cli(self, *args):
        return subprocess.run([sys.executable, str(ROOT / "main.py"), "eval", *map(str, args)],
                              cwd=self.directory, capture_output=True, text=True, timeout=30,
                              env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1",
                                   "TELEGRAM_DB_PATH": str(self.directory / "must-not-create.sqlite3")})

    def test_cli_seed_and_private_json_report(self):
        target = self.directory / "report.json"
        result = self.cli("run", "--labels", SEED, "--out", target)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ĐÁNH GIÁ HEURISTIC", result.stdout)
        self.assertIn("Precision", result.stdout)
        self.assertIn("Cohen kappa", result.stdout)
        report = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(report["votes"]["excluded_ties"], 0)
        self.assertGreater(report["votes"]["included_ids"], 0)
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
        self.assertEqual(list(self.directory.iterdir()), [target])

    def test_seed_text_is_existing_test_data_and_all_labels_are_valid(self):
        rows = ev.load_labels([SEED])
        source = ast.parse((ROOT / "tests" / "test_incitement.py").read_text(encoding="utf-8"))
        sentences = {node.value for node in ast.walk(source)
                     if isinstance(node, ast.Constant) and isinstance(node.value, str)}
        self.assertTrue(rows)
        self.assertTrue(all(row["text"] in sentences for row in rows))
        self.assertTrue(all(row["annotator"] == "tests" for row in rows))
        self.assertTrue(all(row.get("notes") for row in rows))

    def test_empty_template_is_private_even_when_replacing_public_file(self):
        target = self.directory / "eval_template.jsonl"
        target.write_text("old", encoding="utf-8")
        target.chmod(0o644)
        result = self.cli("template", "--out", target)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(target.read_bytes(), b"")
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
        self.assertEqual(list(self.directory.iterdir()), [target])

    def test_jsonl_writer_atomic_failure_and_symlink(self):
        target = self.directory / "labels.jsonl"
        target.write_text("original", encoding="utf-8")
        with self.assertRaises(TypeError):
            write_private_jsonl(target, [{"ok": True}, {"bad": object()}])
        self.assertEqual(target.read_text(), "original")
        self.assertEqual(list(self.directory.iterdir()), [target])
        link = self.directory / "link.jsonl"
        link.symlink_to(target)
        write_private_jsonl(link, [{"text": "tiếng Việt\nline"}])
        self.assertFalse(link.is_symlink())
        self.assertEqual(target.read_text(), "original")
        self.assertEqual(len(link.read_text().splitlines()), 1)
        self.assertEqual(stat.S_IMODE(link.stat().st_mode), 0o600)

    def test_repeated_labels_cli_and_loader_validation(self):
        first, second = self.directory / "first.jsonl", self.directory / "second.jsonl"
        write_private_jsonl(first, [annotation(annotator="a")])
        write_private_jsonl(second, [annotation(annotator="b")])
        result = self.cli("run", "--labels", first, "--labels", second)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Phiếu: 2 | ID: 1 | Dùng: 1", result.stdout)
        invalid = [annotation(label="not_a_label"), annotation(flag=None), annotation(annotator=""),
                   annotation(text=1), {**annotation(), "notes": None}, []]
        for row in invalid:
            with self.subTest(row=row):
                write_private_jsonl(second, [row])
                with self.assertRaises(ValueError):
                    ev.load_labels([second])
        for row in (annotation(annotator="a"), annotation(annotator="b", text="different")):
            write_private_jsonl(second, [row])
            with self.assertRaises(ValueError):
                ev.load_labels([first, second])
        second.write_text("{bad JSON\n", encoding="utf-8")
        result = self.cli("run", "--labels", second)
        self.assertEqual(result.returncode, 2)
        self.assertIn("second.jsonl:1", result.stderr)

    def make_database(self, flagged=12, unflagged=12):
        path = self.directory / "messages.sqlite3"
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, text TEXT)")
            db.executemany("INSERT INTO messages (text) VALUES (?)",
                           [("Tao sẽ giết mày nếu mày không xin lỗi trước 10h tối nay.",)] * flagged +
                           [("Mình mới mua được cái xe đạp cũ, sửa lại chạy ngon lành.",)] * unflagged +
                           [("",), (None,)])
        return path

    def test_database_template_stratified_reproducible_and_read_only(self):
        database = self.make_database()
        original = database.read_bytes()
        rows = ev.template_rows(database, limit=10, random_seed=42)
        self.assertEqual(rows, ev.template_rows(database, limit=10, random_seed=42))
        self.assertNotEqual(rows, ev.template_rows(database, limit=10, random_seed=43))
        self.assertEqual(len({row["id"] for row in rows}), 10)
        self.assertEqual(sum(incitement.assess(r["text"])["score"] >= 25 for r in rows), 5)
        self.assertTrue(all(r["flag"] is None and r["label"] == r["annotator"] == r["notes"] == ""
                            for r in rows))
        target = self.directory / "eval_template.jsonl"
        result = self.cli("template", "--out", target, "--from-db", database,
                          "--limit", 10, "--random-seed", 42)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([json.loads(line) for line in target.read_text().splitlines()], rows)
        self.assertEqual(database.read_bytes(), original)
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)

    def test_small_stratum_backfills_and_missing_database_is_not_created(self):
        database = self.make_database(flagged=1, unflagged=8)
        rows = ev.template_rows(database, limit=6)
        self.assertEqual(len(rows), 6)
        self.assertEqual(sum(incitement.assess(r["text"])["score"] >= 25 for r in rows), 1)
        self.assertEqual(len(ev.template_rows(database, limit=50)), 9)
        missing = self.directory / "missing.sqlite3"
        with self.assertRaises(sqlite3.OperationalError):
            ev.template_rows(missing)
        self.assertFalse(missing.exists())
        with self.assertRaises(ValueError):
            ev.template_rows(database, limit=0)

    def test_template_treats_protest_as_unflagged_despite_its_score(self):
        database = self.make_database()
        protest = "Anh em hãy xuống đường biểu tình vào sáng Chủ nhật này!"
        self.assertGreaterEqual(incitement.assess(protest)["score"], 25)
        with closing(sqlite3.connect(database)) as db, db:
            db.execute("UPDATE messages SET text=? WHERE text LIKE 'Mình%'", (protest,))
        rows = ev.template_rows(database, limit=10, random_seed=42)
        self.assertEqual(sum(row["text"] == protest for row in rows), 5)
        self.assertEqual(sum(incitement.is_flagged(result["score"], result["category"])
                             for row in rows if (result := incitement.assess(row["text"]))), 5)


if __name__ == "__main__":
    unittest.main()
