import csv
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from backend import eval as evaluator
from backend.scripts import haidv_eval_kit as kit


CASE = dict(id=1, question="Backup khi nào?", expected_source="sla.md",
            expected_keywords=["Thứ 7"], expected_route="rag", expected_answer="Thứ 7")


class EvalKitTests(unittest.TestCase):
    def test_metrics(self):
        sources = [{"file_name": n} for n in ("service_plans (SQL)", "other", "A.md", "A.md", "B.md")]
        scores = evaluator.retrieval_metrics(sources, ["a.md", "b.md"])
        self.assertFalse(scores["hit_rate_at_1"])
        self.assertTrue(scores["hit_rate_at_3"])
        self.assertEqual(scores["true_recall_at_3"], .5)
        self.assertEqual(scores["precision_at_3"], 1/3)
        self.assertEqual(scores["mrr"], .5)
        self.assertAlmostEqual(scores["ndcg_at_3"], 1 / (math.log2(3) + 1))
        self.assertIsNone(evaluator.check_recall_at_k(sources, []))
        self.assertEqual(evaluator.ir_metrics([], ["a"])["ndcg"], 0)
        self.assertEqual(evaluator.ir_metrics(["x","y","z","a"], ["a"])["mrr"], .25)

    def test_summary(self):
        rows = []
        for ms in (0, 10):
            rows.append(dict(category="rag", latency_ms=20, error="", kw_ok=True, route_ok=True,
                             faithfulness_ok=None, recall_at_3=True, phase_timings={"llm": ms},
                             **evaluator.retrieval_metrics(["a"], ["a", "b"])))
        with tempfile.TemporaryDirectory() as folder, patch("builtins.print"):
            evaluator._save_and_print_summary("test", rows, Path(folder))
            summary = json.loads(next(Path(folder).glob("*.json")).read_text(encoding="utf8"))["summary"]
        self.assertEqual(summary["recall_at_3"], 100)
        self.assertEqual(summary["hit_rate_at_3"], 100)
        self.assertEqual(summary["true_recall_at_3"], 50)
        self.assertEqual(summary["phase_timings"]["llm"], {"all_avg": 5, "positive_only_avg": 10})

    def test_hygiene(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            raw = root / "02_Data/raw"
            raw.mkdir(parents=True)
            for name in ("a.md", "b.md"):
                (raw / name).write_text("Vietnix GCN 15 ngày/lần đã gồm VAT\nCHƯA bao gồm thuế VAT", encoding="utf8")
            seed = root / "data/rag_seed/service_plans.csv"
            seed.parent.mkdir(parents=True)
            seed.write_bytes("GiÃ¡".encode() + b"\xff")
            report = kit.data_hygiene(root)
        issues = [x["issue"] for x in report["findings"]]
        self.assertEqual(set(issues), {"vietnix", "gcn", "backup", "vat", "invalid_utf8", "mojibake"})
        self.assertEqual(issues.count("vat"), 2)
        self.assertEqual(len(report["near_duplicates"]), 1)

    def test_validator(self):
        for key in CASE:
            with self.subTest(key=key), self.assertRaises(ValueError):
                kit.validate_heldout([{k: v for k, v in CASE.items() if k != key}])
        for other in (dict(CASE, id=2, question="  BACKUP  khi nào?"), dict(CASE, question="Other")):
            with self.assertRaises(ValueError):
                kit.validate_heldout([CASE, other])

    def test_heldout_and_dry_run(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(kit, "post") as post:
            path = Path(folder) / "cases.csv"
            with path.open("w", newline="", encoding="utf8") as stream:
                writer = csv.DictWriter(stream, list(CASE))
                writer.writeheader()
                writer.writerow(dict(CASE, expected_keywords="Thứ 7"))
            cases = kit.read_cases(path)
            result = kit.evaluate(cases, kit.Offline({"sla.md": "Backup Thứ 7"}))
            self.assertTrue(result[0]["hit_at_3"])
            self.assertEqual(result[0]["keyword_recall"], 1)
            with patch.object(sys, "argv", ["kit", "--task", "ab-finetune", "--dry-run",
                                            "--base-model", "a", "--ft-model", "b",
                                            "--file", str(path), "--out-dir", folder]):
                kit.main()
            with (Path(folder) / "ab-finetune.csv").open(encoding="utf-8-sig") as stream:
                self.assertEqual([r["model"] for r in csv.DictReader(stream)], ["a", "b"])
            post.assert_not_called()


if __name__ == "__main__":
    unittest.main()
