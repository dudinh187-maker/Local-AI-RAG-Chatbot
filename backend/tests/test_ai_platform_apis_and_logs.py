from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from backend.tests import LocalASGITestClient, patched_postgres


def _fake_ollama_tags(models: list[str]):
    def _get(url, *args, **kwargs):
        resp = MagicMock()
        resp.status_code = 200
        resp.raise_for_status = MagicMock()
        resp.json.return_value = {"models": [{"name": m} for m in models]}
        return resp

    return _get


def _fake_ollama_chat_and_embed():
    def _post(url, *args, **kwargs):
        resp = MagicMock()
        resp.status_code = 200
        resp.raise_for_status = MagicMock()
        if str(url).endswith("/api/embed"):
            payload = kwargs.get("json") or {}
            inp = payload.get("input")
            n = len(inp) if isinstance(inp, list) else 1
            resp.json.return_value = {"embeddings": [[0.01] * 1024 for _ in range(n)]}
        else:
            resp.json.return_value = {
                "message": {"content": "Cloud VPS A có giá 150.000 ₫/tháng (2 vCPU, 2GB RAM, 40GB SSD)."},
                "prompt_eval_count": 42,
                "eval_count": 18,
                "eval_duration": 900_000_000,
            }
        return resp

    return _post


class TestAIPlatformAPIsAndLogs(unittest.TestCase):
    def test_mask_pii_redacts_phone_email_cccd_and_secrets(self):
        from backend.services.ai_observability_service import mask_pii

        raw = (
            "Khách 0961689989, email test.user@168winwin.vn, CCCD 012345678901, "
            "key sk-proj-abc123456789 và Bearer mySecretTokenXYZ123"
        )
        masked = mask_pii(raw)
        self.assertNotIn("0961689989", masked)
        self.assertNotIn("test.user@168winwin.vn", masked)
        self.assertNotIn("012345678901", masked)
        self.assertNotIn("sk-proj-abc123456789", masked)
        self.assertNotIn("mySecretTokenXYZ123", masked)
        self.assertIn("[PHONE]", masked)
        self.assertIn("[EMAIL]", masked)
        self.assertIn("[ID]", masked)
        self.assertIn("[SECRET]", masked)

    def test_chat_records_masked_ai_log_and_metrics(self):
        from backend.services.ai_observability_service import get_ai_metrics, record_ai_log

        with patched_postgres() as fake_db, patch(
            "requests.get", side_effect=_fake_ollama_tags(["qwen2.5:3b", "bge-m3:latest"])
        ), patch("requests.post", side_effect=_fake_ollama_chat_and_embed()):
            from backend.services.chat_service import process_chat_message

            res = process_chat_message("web-" + "1a" * 24, "Tôi 0961689989 cần gói Cloud VPS giá rẻ")
            self.assertTrue(res["ok"])
            self.assertGreaterEqual(len(fake_db.tables["ai_logs"]), 1)
            last_log = fake_db.tables["ai_logs"][-1]
            self.assertNotIn("0961689989", last_log["masked_query"])
            self.assertIn("[PHONE]", last_log["masked_query"])
            self.assertEqual(last_log["prompt_tokens"], 42)
            self.assertEqual(last_log["completion_tokens"], 18)
            self.assertEqual(last_log["tokens_per_sec"], 20.0)

            record_ai_log(
                model_name="qwen2.5:3b",
                prompt_tokens=100,
                completion_tokens=40,
                tokens_per_sec=20.5,
                latency_ms=1200,
                status="error",
                error_message="Timeout contact@example.com",
                query="test sk-1234567890",
            )
            metrics = get_ai_metrics(hours=24)
            self.assertGreaterEqual(metrics["totalRequests"], 2)
            self.assertEqual(metrics["errorCount"], 1)
            self.assertGreaterEqual(metrics["totalTokens"], 200)
            self.assertEqual(metrics["avgTokensPerSec"], 20.25)

    def test_public_apis_services_knowledge_feedback_support_and_ai_status(self):
        import backend.main as app_main

        with patched_postgres() as fake_db, patch(
            "requests.get", side_effect=_fake_ollama_tags(["qwen2.5:3b", "bge-m3:latest"])
        ), patch("requests.post", side_effect=_fake_ollama_chat_and_embed()):
            fake_db.tables["rag_documents"].append(
                {
                    "document_id": 1,
                    "file_name": "sla.md",
                    "status": "approved",
                    "uploaded_at": "2026-12-18T00:00:00+00:00",
                }
            )
            fake_db.tables["rag_chunks"].append(
                {
                    "chunk_id": 1,
                    "document_id": 1,
                    "chunk_index": 1,
                    "source_page": 1,
                    "chunk_content": "Cam kết uptime 99.9% SLA cho Cloud Server.",
                    "embedding_json": [0.01] * 1024,
                }
            )

            client = LocalASGITestClient(app_main.app)

            # 1 & 2. /api/services & /api/services/{id}
            r_list = client.get("/api/services?category=CLOUD_VPS&max_price=400000")
            self.assertEqual(r_list.status_code, 200)
            data_list = r_list.json()
            self.assertTrue(data_list["ok"])
            self.assertGreaterEqual(data_list["total"], 1)
            first_code = data_list["services"][0]["plan_code"]

            r_detail = client.get(f"/api/services/{first_code}")
            self.assertEqual(r_detail.status_code, 200)
            self.assertEqual(r_detail.json()["service"]["plan_code"], first_code)
            self.assertEqual(client.get("/api/services/KHONG_TON_TAI_999").status_code, 404)

            # 3. /api/knowledge/search
            self.assertEqual(client.get("/api/knowledge/search?q=").status_code, 400)
            r_search = client.get("/api/knowledge/search?q=uptime%20SLA&top_k=3")
            self.assertEqual(r_search.status_code, 200)
            self.assertEqual(r_search.json()["status"], "success")
            self.assertGreaterEqual(r_search.json()["total"], 1)

            # 4. /api/feedback
            self.assertEqual(client.post("/api/feedback", json={"rating": 9}).status_code, 400)
            r_fb = client.post(
                "/api/feedback",
                json={"rating": 5, "comment": "Rất hữu ích, liên hệ 0961689989"},
            )
            self.assertEqual(r_fb.status_code, 201)
            self.assertEqual(len(fake_db.tables["ai_feedback"]), 1)
            self.assertIn("[PHONE]", fake_db.tables["ai_feedback"][0]["comment"])

            # 5. /api/support/ticket
            self.assertEqual(client.post("/api/support/ticket", json={"issueSummary": "err"}).status_code, 400)
            r_tkt = client.post(
                "/api/support/ticket",
                json={
                    "customerName": "Nguyen Van A",
                    "phone": "0961689989",
                    "serviceInterest": "Cloud VPS",
                    "issueSummary": "Không thể kết nối SSH vào VPS port 22",
                    "priority": "high",
                },
            )
            self.assertEqual(r_tkt.status_code, 201)
            self.assertTrue(r_tkt.json()["ticketCode"].startswith("TKT-"))
            self.assertEqual(len(fake_db.tables["support_tickets"]), 1)

            # 7 & 8. /api/ai/status & /api/ai/models
            r_status = client.get("/api/ai/status")
            self.assertEqual(r_status.status_code, 200)
            self.assertTrue(r_status.json()["ragConnected"])
            r_models = client.get("/api/ai/models")
            self.assertEqual(r_models.status_code, 200)
            self.assertIn("qwen2.5:3b", r_models.json()["models"])

    def test_admin_ai_apis_evaluate_switch_metrics_and_rag_sync(self):
        from backend.services.rag_admin_service import sync_raw_markdown_documents

        saved_env = {
            k: os.environ.get(k)
            for k in ("ACTIVE_MODEL_MODE", "GENERATION_MODEL", "FINETUNED_GENERATION_MODEL")
        }
        try:
            import backend.main as app_main

            with patched_postgres() as fake_db, patch(
                "requests.get", side_effect=_fake_ollama_tags(["qwen2.5:3b", "qwen2.5:7b", "bge-m3:latest"])
            ), patch("requests.post", side_effect=_fake_ollama_chat_and_embed()):
                client = LocalASGITestClient(app_main.app)
                client.cookies["admin_session"] = app_main.create_admin_token(app_main.ADMIN_USER)
                anon_client = LocalASGITestClient(app_main.app)

                # Auth guard (401)
                self.assertEqual(anon_client.get("/api/ai/metrics").status_code, 401)
                self.assertEqual(anon_client.post("/api/ai/evaluate", json={}).status_code, 401)
                self.assertEqual(anon_client.post("/api/ai/models/switch", json={"model": "qwen2.5:7b"}).status_code, 401)

                # 9. /api/ai/models/switch
                self.assertEqual(
                    client.post("/api/ai/models/switch", json={"model": "../bad"}).status_code,
                    400,
                )
                self.assertEqual(
                    client.post("/api/ai/models/switch", json={"model": "missing:99b"}).status_code,
                    503,
                )
                r_sw = client.post(
                    "/api/ai/models/switch",
                    json={"mode": "base", "model": "qwen2.5:7b"},
                )
                self.assertEqual(r_sw.status_code, 200)
                self.assertEqual(r_sw.json()["activeModel"], "qwen2.5:7b")

                # 6. /api/ai/evaluate
                r_eval = client.post(
                    "/api/ai/evaluate",
                    json={
                        "tag": "unit_eval",
                        "mode": "offline",
                        "cases": [{"id": "c1", "question": "Bảng giá Cloud VPS", "expected_keywords": ["Cloud VPS"]}],
                    },
                )
                self.assertEqual(r_eval.status_code, 200)
                self.assertEqual(r_eval.json()["summary"]["totalCases"], 1)
                self.assertEqual(r_eval.json()["summary"]["passedCases"], 1)
                self.assertEqual(len(fake_db.tables["ai_evaluations"]), 1)

                # 10. /api/ai/metrics
                r_met = client.get("/api/ai/metrics?hours=24")
                self.assertEqual(r_met.status_code, 200)
                self.assertIsNotNone(r_met.json()["metrics"]["latestEvaluation"])

                # Mục 8: sync_raw_markdown_documents (with mock BGE-M3)
                raw_dir = Path(__file__).resolve().parents[2] / "02_Data" / "raw"
                sync_res = sync_raw_markdown_documents(raw_dir=raw_dir)
                self.assertEqual(len(sync_res["ingested"]), 5)
                self.assertFalse(sync_res["hnswIndex"]["created"])
                sync_res_2 = sync_raw_markdown_documents(raw_dir=raw_dir)
                self.assertEqual(len(sync_res_2["ingested"]), 0)
                self.assertEqual(len(sync_res_2["skipped"]), 5)
        finally:
            for k, v in saved_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


if __name__ == "__main__":
    unittest.main()
