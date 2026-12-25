from __future__ import annotations

import csv
import re
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from backend.tests import patched_postgres

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _fake_embed_batch():
    def _post(url, *args, **kwargs):
        resp = MagicMock(status_code=200)
        resp.raise_for_status = MagicMock()
        payload = kwargs.get("json") or {}
        inp = payload.get("input")
        n = len(inp) if isinstance(inp, list) else 1
        resp.json.return_value = {"embeddings": [[0.01] * 1024 for _ in range(n)]}
        return resp

    return _post


class TestKnowledgeDataHygiene(unittest.TestCase):
    def test_zero_gcn_brand_in_raw_docs_eval_and_scope_guard(self):
        raw_files = sorted((PROJECT_ROOT / "02_Data" / "raw").glob("*.md"))
        self.assertGreaterEqual(len(raw_files), 5)
        for path in raw_files:
            content = path.read_text(encoding="utf-8")
            self.assertNotRegex(content, r"(?i)\bgcn\b", msg=f"Found legacy GCN brand in {path.name}")

        eval_text = (PROJECT_ROOT / "backend" / "eval_set.json").read_text(encoding="utf-8")
        self.assertNotRegex(eval_text, r"(?i)\bgcn\b", msg="Found legacy GCN brand in eval_set.json")

        scope_text = (PROJECT_ROOT / "backend" / "rag" / "scope_guard.py").read_text(encoding="utf-8")
        self.assertNotRegex(scope_text, r"(?i)\bgcn\b", msg="Found legacy GCN brand in scope_guard.py")

    def test_promotion_md_aligned_with_service_plans_csv(self):
        promo_text = (PROJECT_ROOT / "02_Data" / "raw" / "promotion.md").read_text(encoding="utf-8")
        csv_path = PROJECT_ROOT / "data" / "rag_seed" / "service_plans.csv"
        with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual(len(rows), 20)

        # Verify key aligned promotion terms across SQL seed and promotion.md
        for must_have in ("0.5GB RAM", "1GB RAM", "2GB RAM", "15%", "SSL", "tên miền", "Hà Nội", "TP.HCM"):
            self.assertIn(must_have.lower(), promo_text.lower(), msg=f"Missing '{must_have}' in promotion.md")

        joined_sql_promos = " | ".join(str(r.get("promotion") or "") for r in rows).lower()
        for must_have_sql in ("0.5gb ram", "1gb ram", "2gb ram", "15%", "ssl", ".com/.net", "hà nội", "tp.hcm"):
            self.assertIn(must_have_sql, joined_sql_promos, msg=f"Missing '{must_have_sql}' in service_plans.csv")

    def test_sync_raw_markdown_force_replace_reingests_with_1024_dim_vectors(self):
        from backend.services.rag_admin_service import sync_raw_markdown_documents

        raw_dir = PROJECT_ROOT / "02_Data" / "raw"
        with patched_postgres() as fake_db, patch("requests.post", side_effect=_fake_embed_batch()):
            first = sync_raw_markdown_documents(raw_dir=raw_dir, force_replace=False)
            self.assertEqual(len(first["ingested"]), 5)
            self.assertEqual(len(first["replaced"]), 0)

            second = sync_raw_markdown_documents(raw_dir=raw_dir, force_replace=False)
            self.assertEqual(len(second["ingested"]), 0)
            self.assertEqual(len(second["skipped"]), 5)

            third = sync_raw_markdown_documents(raw_dir=raw_dir, force_replace=True)
            self.assertEqual(len(third["ingested"]), 0)
            self.assertEqual(len(third["replaced"]), 5)
            self.assertEqual(len(fake_db.tables["rag_documents"]), 5)
            self.assertGreater(len(fake_db.tables["rag_chunks"]), 0)
            for ch in fake_db.tables["rag_chunks"]:
                self.assertEqual(len(ch["embedding_json"]), 1024)
