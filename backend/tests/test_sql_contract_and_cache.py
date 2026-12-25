from __future__ import annotations

import time
import unittest
from unittest.mock import patch

import backend.services.chat_service as chat_service
from backend.core.fast_cache import SQL_PLANS_CACHE
from backend.services.sql_service import get_all_service_plans, try_query_service_plans_sql
from backend.tests import InMemoryPostgres, patched_postgres


def _seed_contracts(fake_db: InMemoryPostgres) -> None:
    fake_db.tables["customer_contracts"].extend(
        [
            {
                "contract_id": 1,
                "contract_code": "HNSV260101",
                "customer_name": "Công ty TNHH Alpha",
                "customer_phone": "0901234567",
                "customer_email": "alpha@example.vn",
                "plan_code": "VPS_B",
                "service_summary": "SSD Cloud VPS B",
                "start_date": "2026-01-01",
                "end_date": "2027-01-01",
                "billing_cycle": "yearly",
                "total_amount": 2160000,
                "status": "active",
                "notes": "Hợp đồng đang hoạt động",
            },
        ]
    )


class TestSqlContractAndCache(unittest.TestCase):
    def test_contract_lookup_valid_missing_phone_and_not_found(self):
        from unittest.mock import MagicMock

        fake_db = InMemoryPostgres()
        _seed_contracts(fake_db)

        def _fake_tags_get(url, *args, **kwargs):
            resp = MagicMock(status_code=200)
            resp.raise_for_status = lambda: None
            resp.json = lambda: {"models": [{"name": "qwen2.5:3b"}, {"name": "bge-m3:latest"}]}
            return resp

        with patched_postgres(fake_db), patch("requests.get", side_effect=_fake_tags_get):
            # 1. Valid contract_code + phone (must NOT be hijacked by CREATE_SUPPORT_TICKET)
            t0 = time.perf_counter()
            res_ok = chat_service.process_chat_message(
                "ctr-ok-1",
                "Kiểm tra hợp đồng HNSV260101 số điện thoại 0901234567.",
            )
            elapsed_ms = (time.perf_counter() - t0) * 1000
            self.assertEqual(res_ok["retrievalMode"], "sql-contract")
            self.assertEqual(res_ok["intentType"], "CONTRACT_LOOKUP")
            self.assertIn("HNSV260101", res_ok["reply"])
            self.assertIn("Công ty TNHH Alpha", res_ok["reply"])
            self.assertEqual(res_ok["modelInfo"]["generationMethod"], "deterministic")
            self.assertLess(elapsed_ms, 300.0)
            self.assertEqual(len(fake_db.tables["support_tickets"]), 0)

            # 2. Missing phone -> CONTRACT_AUTH_REQUIRED
            res_auth = chat_service.process_chat_message(
                "ctr-auth-2",
                "Kiểm tra giúp tôi hợp đồng mã HNSV260101 xem còn hiệu lực đến khi nào?",
            )
            self.assertEqual(res_auth["retrievalMode"], "sql-contract")
            self.assertEqual(res_auth["intentType"], "CONTRACT_AUTH_REQUIRED")
            self.assertIn("Số điện thoại", res_auth["reply"])

            # 3. Not found -> CONTRACT_NOT_FOUND
            res_nf = chat_service.process_chat_message(
                "ctr-nf-3",
                "Tra cứu hợp đồng HNSV999999 SĐT 0909999999.",
            )
            self.assertEqual(res_nf["retrievalMode"], "sql-contract")
            self.assertEqual(res_nf["intentType"], "CONTRACT_NOT_FOUND")
            self.assertIn("Không tìm thấy", res_nf["reply"])

    def test_sql_service_uses_sql_plans_cache(self):
        fake_db = InMemoryPostgres()
        with patched_postgres(fake_db):
            SQL_PLANS_CACHE.clear()
            calls = {"n": 0}
            orig_get = fake_db.get_connection

            def counting_conn():
                calls["n"] += 1
                return orig_get()

            with patch("backend.services.sql_service.get_connection", side_effect=counting_conn):
                p1 = get_all_service_plans()
                self.assertEqual(len(p1), 20)
                self.assertEqual(calls["n"], 1)

                r1 = try_query_service_plans_sql("Có những gói Cloud VPS nào dưới 500k?")
                r2 = try_query_service_plans_sql("Gói Email Server Mini giá bao nhiêu?")
                r3 = try_query_service_plans_sql("Colocation 300Mbps")
                self.assertTrue(r1["matched"])
                self.assertTrue(r2["matched"])
                self.assertTrue(r3["matched"])
                # Zero extra DB queries after initial warm cache load
                self.assertEqual(calls["n"], 1)

    def test_extended_categories_query_sql_when_present_and_fallback_when_absent(self):
        # Case A: Base 20-plan DB -> CLOUD_GPU yields matched=False (delegates to RAG)
        base_db = InMemoryPostgres()
        with patched_postgres(base_db):
            r_base = try_query_service_plans_sql("Giá gói Cloud GPU bao nhiêu?")
            self.assertFalse(r_base["matched"])

        # Case B: Extended DB with CLOUD_GPU row -> SQL matches immediately
        ext_db = InMemoryPostgres()
        ext_db.tables["service_plans"].append(
            {
                "plan_code": "CLOUD_GPU_A",
                "service_category": "CLOUD_GPU",
                "plan_name": "CLOUD GPU A",
                "price_vnd": 3298000,
                "cpu_model": "vCPU",
                "vcpu": 1,
                "gpu_model": "NVIDIA A100 PCIe (vGPU 6 GB)",
                "ram_base_gb": 4.0,
                "ram_bonus_gb": 0.0,
                "storage_gb": 70,
                "bandwidth": "1 TB",
                "service_details": "70 GB NVMe",
                "promotion": None,
                "source_page": 1,
            }
        )
        with patched_postgres(ext_db):
            r_ext = try_query_service_plans_sql("Giá gói Cloud GPU bao nhiêu?")
            self.assertTrue(r_ext["matched"])
            self.assertEqual(r_ext["plans"][0]["plan_code"], "CLOUD_GPU_A")
