from __future__ import annotations

import unittest
from unittest.mock import patch

from backend.core.context_manager import CustomerContext
from backend.core.dialogue_manager import DialogueAction, decide_action
from backend.nlp import classify_intent, extract_entities
from backend.services.chat_service import process_chat_message
from backend.services.sql_service import get_all_service_plans, try_query_service_plans_sql
from backend.tests import InMemoryPostgres, patched_postgres


def _extended_db():
    db = InMemoryPostgres()
    for code, category, name, price in (
        ("VPS_SG_A", "CLOUD_VPS", "VPS Global A", 185_000),
        ("CLOUD_BACKUP_A", "CLOUD_BACKUP", "Cloud Backup - Cloud VPS A", 26_000),
        ("168W-SC-0008", "CLOUD_STORAGE", "Object Storage 168W-SC-0008", 297_000),
        ("168W-SC-0010", "CDN", "CDN 168W-SC-0010", 465_000),
        ("168W-SC-0005", "CLOUD_GPU", "Cloud GPU 168W-SC-0005", 4_804_000),
        ("168W-SC-0006", "GPU_SERVER", "GPU Server 168W-SC-0006", 13_480_000),
        ("DED_1", "DEDICATED_SERVER", "Dedicated Server 1", None),
    ):
        db.tables["service_plans"].append(dict(
            plan_code=code, service_category=category, plan_name=name,
            price_vnd=price, source_page=5,
        ))
    return db


def _codes(result):
    return [p["plan_code"] for p in result["plans"]]


class TestV6SqlDialogue(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("requests.get", side_effect=ConnectionError("offline")))
        self.enterContext(patch("requests.post", side_effect=ConnectionError("offline")))

    def test_q01_overview_uses_cached_categories_and_sql_title(self):
        db = _extended_db()
        with patched_postgres(db):
            get_all_service_plans()
            db.tables["service_plans"].clear()
            for question in ("168winwin hiện cung cấp những nhóm dịch vụ chính nào?", "co nhung dich vu gi"):
                with self.subTest(question=question):
                    result = try_query_service_plans_sql(question, "SSD Cloud VPS A")
                    self.assertEqual(result["intentType"], "CATALOG_OVERVIEW")
                    self.assertTrue(result["sources"])
                    for source in result["sources"]:
                        self.assertEqual(source["file_name"], "Bảng giá dịch vụ 168winwin (SQL)")
                    response = process_chat_message("catalog", question)
                    self.assertEqual(response["action"], "query_database")
                    self.assertEqual(response["reply"], result["sql_direct_answer"])
                    for name in ("Cloud VPS", "Cloud Server", "Email Server", "Colocation",
                                 "Cloud Backup", "Cloud Storage", "Dedicated Server", "Cloud GPU",
                                 "GPU Server", "CDN", "tài liệu"):
                        self.assertIn(name, response["reply"])

    def test_technical_topics_override_recall_and_pending_options(self):
        ctx = CustomerContext(session_id="tech", session_token="tech", is_recall_query_this_turn=True)
        with patched_postgres():
            for topic in ("K8s", "StatefulSet", "PostgreSQL", "TLS 1.3", "SPF RFC 7208",
                          "BGP4", "WAF", "OWASP", "RPO/RTO", "Prometheus"):
                q = f"{topic} là gì?"
                with self.subTest(topic=topic):
                    decision = decide_action(q, ctx, classify_intent(q), extract_entities(q),
                                             pending_resolution={"type": "invalid_option"})
                    self.assertTrue(decision.needs_rag)
                    self.assertEqual(decision.action, DialogueAction.RETRIEVE_RAG)

    def test_q19_asks_for_capacity_and_quotes_live_starting_prices(self):
        db = _extended_db()
        next(p for p in db.tables["service_plans"] if p["plan_code"] == "VPS_A")["price_vnd"] = 91_000
        with patched_postgres(db):
            response = process_chat_message("q19", "Tôi muốn thuê server chạy web bán hàng, tư vấn gói phù hợp.")
            self.assertEqual(response["action"], "ask_more_info")
            for term in ("ngân sách", "lưu lượng", "ram", "91.000", "1.159.000"):
                self.assertIn(term, response["reply"].lower())

    def test_q21_th07_domestic_inclusive_budget_no_six_row_truncation(self):
        db = _extended_db()
        for i in range(5):
            db.tables["service_plans"].append(dict(
                plan_code=f"VN_{i}", plan_name=f"VN {i}", service_category="CLOUD_VPS",
                price_vnd=400_000 - i * 1000, source_page=6,
            ))
        with patched_postgres(db):
            previous = "VPS Singapore (Gói tham chiếu: VPS Global A)"
            result = try_query_service_plans_sql("Cloud VPS ở Việt Nam <= 400k chạy WordPress", previous)
            self.assertEqual(_codes(result), ["VPS_A", "VPS_B", "VPS_C", "VN_4", "VN_3", "VN_2", "VN_1", "VN_0"])
            self.assertIn("tăng dần", result["answer"])
            self.assertIn("VN_0): 400.000", result["answer"])
            for code in _codes(result):
                self.assertIn(code, result["answer"])
            vn = try_query_service_plans_sql("Quay lại VPS VN, tư vấn giúp tôi các gói dưới 350k", previous)
            self.assertEqual(_codes(vn), ["VPS_A", "VPS_B", "VPS_C"])

    def test_q24_and_q26_current_turn_overrides_old_references(self):
        with patched_postgres(_extended_db()):
            upgrade = try_query_service_plans_sql(
                "Nếu tôi tăng ngân sách lên 600.000đ/tháng và cần nhiều RAM hơn thì sao?",
                "Gói tham chiếu: SSD Cloud VPS B; Dịch vụ: Cloud VPS; Ngân sách: 400k",
                budget_vnd=400_000,
            )
            self.assertEqual(_codes(upgrade), ["VPS_D"])
            email = try_query_service_plans_sql(
                "Ngoài VPS, bên bạn có Email Server cho công ty 15 nhân viên không?",
                "Gói tham chiếu: SSD Cloud VPS D", service_category="CLOUD_VPS",
            )
            self.assertTrue(email["plans"])
            self.assertEqual({p["service_category"] for p in email["plans"]}, {"EMAIL_SERVER"})
            combo = try_query_service_plans_sql("So sánh Cloud VPS và Email Server")
            self.assertEqual({p["service_category"] for p in combo["plans"]}, {"CLOUD_VPS", "EMAIL_SERVER"})

    def test_rejected_names_and_codes_filtered_before_ranking(self):
        with patched_postgres():
            for question, expected in (
                ("VPS dưới 400k", ["VPS_B"]),
                ("Gói nào rẻ hơn VPS C?", ["VPS_B"]),
                ("Gói nào mạnh hơn VPS A?", ["VPS_B", "VPS_D"]),
                ("Bảng giá Cloud VPS", ["VPS_B", "VPS_D"]),
                ("VPS RAM 2GB", ["VPS_B", "VPS_D"]),
            ):
                with self.subTest(question=question):
                    result = try_query_service_plans_sql(
                        question, budget_vnd=600_000, rejected_plans=["vps_a", "SSD Cloud VPS C"],
                    )
                    self.assertEqual(_codes(result), expected)
                    self.assertNotIn("SSD Cloud VPS A", result["answer"])
                    self.assertNotIn("VPS_C", result["answer"])
            empty = try_query_service_plans_sql("VPS dưới 100k", rejected_plans=["VPS_A"])
            self.assertEqual(_codes(empty), [])
            self.assertNotIn("VPS_A", str(empty))

    def test_q21_through_q26_across_real_dialogue_steps(self):
        with patched_postgres(_extended_db()):
            first = process_chat_message("wp", "Tôi cần tìm Cloud VPS ở Việt Nam, ngân sách khoảng 400.000đ/tháng để chạy WordPress.")
            self.assertIn("VPS_C", first["reply"])
            self.assertNotIn("VPS_SG_A", first["reply"])
            process_chat_message("wp", "Gói cao nhất trong các gói bạn vừa đề xuất có thông số gì?")
            cheaper = process_chat_message("wp", "Tôi không thích gói đó, còn gói nào khác rẻ hơn không?")
            self.assertNotIn("VPS_C", cheaper["reply"])
            self.assertNotIn("VPS_SG_A", cheaper["reply"])
            upgrade = process_chat_message("wp", "Nếu tôi tăng ngân sách lên 600.000đ/tháng và cần nhiều RAM hơn thì sao?")
            self.assertIn("VPS_D", upgrade["reply"])
            diff = process_chat_message("wp", "Gói mới đó đắt hơn gói rẻ nhất lúc nãy bao nhiêu tiền mỗi tháng?")
            self.assertTrue(diff["validation"]["passed"])
            self.assertEqual(diff["modelInfo"]["generationMethod"], "deterministic")
            self.assertIn("549.000 - 86.000 = 463.000", diff["reply"])
            email = process_chat_message("wp", "Ngoài VPS, bên bạn có Email Server cho công ty 15 nhân viên không?")
            self.assertIn("Email Server", email["reply"])
            self.assertNotIn("VPS", email["reply"])

    def test_th08_difference_both_directions_and_missing_price(self):
        with patched_postgres(_extended_db()):
            for q in ("Gói VPS D có đắt hơn VPS A bao nhiêu tiền mỗi tháng?", "VPS A re hon VPS D bao nhieu?"):
                result = try_query_service_plans_sql(q)
                self.assertIn("549.000 - 86.000 = 463.000", result["sql_direct_answer"])
                self.assertIn("đ/tháng", result["answer"])
            missing = try_query_service_plans_sql("Tổng chi phí 2 gói VPS A và DED_1")
            self.assertIn("Chưa có đủ giá", missing["answer"])
            ambiguous = try_query_service_plans_sql("Tổng chi phí 2 gói", last_mentioned_plans=["VPS_A"])
            self.assertNotIn("=", ambiguous["answer"])

    def test_th17_cross_topic_sum_and_recap(self):
        with patched_postgres(_extended_db()):
            process_chat_message("sum", "Giá gói Object Storage 168W-SC-0008 bao nhiêu?")
            process_chat_message("sum", "Còn giá gói CDN 168W-SC-0010 bao nhiêu?")
            for q in ("Tổng chi phí một tháng nếu tôi dùng cả hai gói vừa hỏi là bao nhiêu?",
                      "Tóm tắt 2 mã gói và tổng tiền tháng."):
                if q.startswith("Tóm tắt"):
                    process_chat_message("sum", "Tại sao không nên Purge toàn bộ cache CDN cùng lúc?")
                response = process_chat_message("sum", q)
                self.assertEqual(response["modelInfo"]["generationMethod"], "deterministic")
                self.assertTrue(response["validation"]["passed"])
                for item in ("168W-SC-0008", "168W-SC-0010", "297.000", "465.000", "+", "= 762.000"):
                    self.assertIn(item, response["reply"])

    def test_rejected_on_discovery_upgrade_and_separate_sessions(self):
        with patched_postgres(_extended_db()):
            constrained = CustomerContext(
                session_id="a", session_token="a", active_service="Cloud VPS",
                rejected_plans=["VPS_D", "SSD Cloud VPS B"],
            )
            other = CustomerContext(session_id="b", session_token="b", active_service="Cloud VPS")
            discovery = try_query_service_plans_sql("Bảng giá VPS Việt Nam", ctx=constrained)
            self.assertEqual(_codes(discovery), ["VPS_A", "VPS_C", "VPS_E", "VPS_F"])
            q = "Tăng ngân sách lên 600k và cần nhiều RAM hơn"
            self.assertEqual(_codes(try_query_service_plans_sql(q, ctx=constrained)), ["VPS_C"])
            self.assertEqual(_codes(try_query_service_plans_sql(q, ctx=other)), ["VPS_D"])

    def test_sum_uses_catalog_prices_and_respects_context_fence(self):
        db = _extended_db()
        next(p for p in db.tables["service_plans"] if p["plan_code"] == "VPS_A")["price_vnd"] = 90_000
        with patched_postgres(db):
            q = "Tổng chi phí 2 gói"
            result = try_query_service_plans_sql(q, "Gói tham chiếu: VPS A, VPS D")
            self.assertIn("90.000 + 549.000 = 639.000", result["sql_direct_answer"])
            ctx = CustomerContext(
                session_id="c", session_token="c", context_fence_message_id=10,
                last_mentioned_plans=["VPS_D"],
                recent_messages=[{"role": "user", "content": "VPS A giá bao nhiêu?", "message_id": 9}],
            )
            self.assertNotIn("=", try_query_service_plans_sql(q, ctx=ctx)["answer"])

    def test_th18_gpu_budget_beats_recall(self):
        with patched_postgres(_extended_db()):
            q = "Tóm tắt gói GPU phù hợp ngân sách 5 triệu của tôi."
            ctx = CustomerContext(session_id="gpu", session_token="gpu", is_recall_query_this_turn=True)
            decision = decide_action(q, ctx, classify_intent(q), extract_entities(q))
            self.assertEqual(decision.action, DialogueAction.QUERY_DATABASE)
            result = try_query_service_plans_sql(q, "GPU Server 168W-SC-0006 và Cloud GPU 168W-SC-0005")
            self.assertEqual(_codes(result), ["168W-SC-0005"])
