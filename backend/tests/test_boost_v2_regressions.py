from __future__ import annotations

import csv
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.core.context_manager import ContextManager, CustomerContext, TopicState, is_recall_or_verification_query
from backend.core.dialogue_manager import DialogueAction, DialogueDecision, decide_action
from backend.core.memory_facts import verify_summary_against_grounded_facts
from backend.core.response_generator import (
    _build_deterministic_context_recall_reply,
    generate_contextual_response,
)
from backend.core.response_validator import validate_response
from backend.nlp.entity_extractor import extract_entities
from backend.nlp.intent_classifier import classify_intent
from backend.services.chat_service import process_chat_message
from backend.services.sql_service import _detect_all_extended_categories, try_query_service_plans_sql
from backend.services.unmet_note_service import detect_unmet_request
from backend.tests import patched_postgres


class TestBoostV2Regressions(unittest.TestCase):
    def test_bst01_email_knowledge_example_address_not_blocked_as_cross_customer(self) -> None:
        with patched_postgres():
            ctx = CustomerContext(session_id="sid-bst01", session_token="tok-bst01")
            decision = DialogueDecision(
                action=DialogueAction.RETRIEVE_RAG,
                reason="Email knowledge",
                confidence=0.9,
                needs_rag=True,
            )
            rag_src = [
                {
                    "file_name": "gcn_kien_thuc_vps_email_rag.md",
                    "source_page": 1,
                    "text": "Email doanh nghiệp dùng tenemail@tenmien; email cá nhân dùng tenemail@gmail.com.",
                }
            ]
            res = validate_response(
                user_message="Email doanh nghiệp là gì và khác gì email cá nhân như Gmail?",
                draft_answer="Email doanh nghiệp có dạng tenemail@tenmien.com, còn email cá nhân dùng tenemail@gmail.com.",
                ctx=ctx,
                decision=decision,
                sql_plans=[],
                rag_sources=rag_src,
            )
            self.assertTrue(res.is_valid, msg=f"Violations: {res.violations}")
            self.assertNotIn("cross_customer_access", res.violations)

            # Real stranger email NOT in RAG / ctx MUST STILL be blocked!
            bad = validate_response(
                user_message="Cho xem email khách khác",
                draft_answer="Email của khách hàng kia là nguyenvana.vip@company-real.vn.",
                ctx=ctx,
                decision=decision,
                sql_plans=[],
                rag_sources=rag_src,
            )
            self.assertFalse(bad.is_valid)
            self.assertIn("cross_customer_access", bad.violations)

    def test_bst02_educational_vps_vs_shared_hosting_not_short_circuited_as_unmet(self) -> None:
        self.assertIsNone(detect_unmet_request("VPS là gì và khác gì với Shared Hosting?"))
        self.assertIsNone(detect_unmet_request("So sánh VPS với Shared Hosting"))
        # Buying/availability ask MUST STILL trigger unmet note!
        unmet = detect_unmet_request("Vậy còn Shared Hosting cPanel giá rẻ thì sao?")
        self.assertIsNotNone(unmet)
        self.assertTrue(unmet["should_short_circuit"])

    def test_bst03_budget_contradiction_repaired_and_cjk_sanitized(self) -> None:
        with patched_postgres():
            ctx = CustomerContext(
                session_id="sid-bst03",
                session_token="tok-bst03",
                active_service="Cloud VPS",
                budget_text="400k",
                budget_vnd=400_000,
            )
            decision = DialogueDecision(
                action=DialogueAction.CONSULT_SERVICE,
                reason="consult",
                confidence=0.9,
                needs_sql=True,
            )
            plans = [
                {"plan_code": "VPS_A", "service_category": "CLOUD_VPS", "plan_name": "SSD Cloud VPS A", "price_vnd": 86_000, "vcpu": 1, "ram_base_gb": 1.0, "ram_bonus_gb": 0.5, "storage_gb": 15, "source_page": 1},
                {"plan_code": "VPS_B", "service_category": "CLOUD_VPS", "plan_name": "SSD Cloud VPS B", "price_vnd": 180_000, "vcpu": 2, "ram_base_gb": 1.5, "ram_bonus_gb": 0.5, "storage_gb": 25, "source_page": 1},
            ]
            # Contradiction + Chinese leakage
            res = validate_response(
                user_message="Quay lại nhu cầu Cloud VPS lúc nãy, với ngân sách 400k của tôi thì chọn gói nào?",
                draft_answer="Dưới ngân sách 400k, tôi không thể lựa chọn bất kỳ gói Cloud VPS nào. Tôi建议您考虑其他选项。",
                ctx=ctx,
                decision=decision,
                sql_plans=plans,
                rag_sources=[],
            )
            self.assertTrue(res.is_valid)
            self.assertTrue(res.replaced)
            self.assertIn("SSD Cloud VPS A", res.final_answer)
            self.assertIn("SSD Cloud VPS B", res.final_answer)
            self.assertNotIn("建议", res.final_answer)

            # Standalone CJK leakage on normal answer
            res_cjk = validate_response(
                user_message="Tư vấn Cloud VPS",
                draft_answer="Bạn có thể chọn SSD Cloud VPS A giá 86.000 ₫/tháng. 建议您考虑其他选项。",
                ctx=ctx,
                decision=decision,
                sql_plans=plans,
                rag_sources=[],
            )
            self.assertTrue(res_cjk.is_valid)
            self.assertNotIn("建议", res_cjk.final_answer)
            self.assertIn("SSD Cloud VPS A", res_cjk.final_answer)

            # K11-T4 phrasing: "không có gói Cloud VPS nào dưới 350.000đ/tháng"
            res_350 = validate_response(
                user_message="Vậy bên bạn có gói Cloud VPS nào phù hợp dưới 350k không?",
                draft_answer="Dựa trên bảng giá CSDL, không có gói Cloud VPS nào dưới 350.000đ/tháng.",
                ctx=ctx,
                decision=decision,
                sql_plans=plans,
                rag_sources=[],
            )
            self.assertTrue(res_350.is_valid)
            self.assertTrue(res_350.replaced)
            self.assertIn("SSD Cloud VPS A", res_350.final_answer)

            # K4-T5 rejected_plans enforcement in validator
            ctx_rej = CustomerContext(
                session_id="sid-rej",
                session_token="tok-rej",
                active_service="Cloud VPS",
                rejected_plans=["SSD Cloud VPS A", "SSD Cloud VPS C"],
            )
            res_rej = validate_response(
                user_message="Vậy còn gói Cloud VPS nào phù hợp 600k?",
                draft_answer="Tôi gợi ý bạn dùng gói SSD Cloud VPS C.",
                ctx=ctx_rej,
                decision=decision,
                sql_plans=[plans[1]],
                rag_sources=[],
            )
            self.assertTrue(res_rej.is_valid)
            self.assertTrue(res_rej.replaced)
            self.assertNotIn("SSD Cloud VPS C", res_rej.final_answer)
            self.assertIn("SSD Cloud VPS B", res_rej.final_answer)

    def test_bst04_recent_assistant_catalog_prices_grounded_and_multi_extended_sql(self) -> None:
        with patched_postgres():
            ctx = CustomerContext(
                session_id="sid-bst04",
                session_token="tok-bst04",
                active_service="Colocation",
                recent_messages=[
                    {"message_id": 1, "role": "user", "content": "bảng giá thế nào?"},
                    {"message_id": 2, "role": "assistant", "content": "Colocation 1U Standard: 1.300.000 ₫/tháng; Colo A - 200: 1.500.000 ₫/tháng"},
                ],
            )
            decision = DialogueDecision(
                action=DialogueAction.RETRIEVE_RAG,
                reason="datacenter",
                confidence=0.9,
                needs_rag=True,
            )
            res = validate_response(
                user_message="đặt máy chủ ở đâu?",
                draft_answer="Đặt máy chủ tại HAN-DC01 (Hà Nội): Colocation 1U Standard 1.300.000 ₫/tháng.",
                ctx=ctx,
                decision=decision,
                sql_plans=[],
                rag_sources=[{"file_name": "datacenter_nodes_168winwin.txt", "text": "HAN-DC01 Nam Thăng Long Hà Nội"}],
            )
            self.assertTrue(res.is_valid, msg=f"Violations: {res.violations}")

            cats = _detect_all_extended_categories("cho toi xem cac goi dedicated server va gpu server")
            self.assertIn("DEDICATED_SERVER", cats)
            self.assertIn("GPU_SERVER", cats)

            # Multi-disk RAID notation "2 x 480GB SSD" == 960GB must validate cleanly
            ded_plan = {
                "plan_code": "DEDICATED_1",
                "service_category": "DEDICATED_SERVER",
                "plan_name": "Dedicated Server 1",
                "price_vnd": None,
                "vcpu": 8,
                "ram_base_gb": 48.0,
                "ram_bonus_gb": 0.0,
                "storage_gb": 960,
                "service_details": "8 Cores / 16 Threads | Ổ cứng: 2 x 480GB SSD Enterprise",
                "source_page": 1,
            }
            res_ded = validate_response(
                user_message="Cho tôi xem các gói Dedicated Server",
                draft_answer="• Dedicated Server 1 (Mã: DEDICATED_1): Liên hệ báo giá | 8 vCPU | 48GB RAM | 960GB SSD | Hạ tầng: 8 Cores / 16 Threads | Ổ cứng: 2 x 480GB SSD Enterprise",
                ctx=ctx,
                decision=DialogueDecision(action=DialogueAction.QUERY_DATABASE, reason="sql", confidence=0.95, needs_sql=True),
                sql_plans=[ded_plan],
                rag_sources=[],
            )
            self.assertTrue(res_ded.is_valid, msg=f"Violations: {res_ded.violations}")

    def test_bst05_k3_t6_topic_budget_recall_and_k2_t5_cheaper_no_rag(self) -> None:
        q = "Quay lại Cloud Server lúc nãy, ngân sách tôi báo là bao nhiêu?"
        self.assertTrue(is_recall_or_verification_query(q))
        ctx = CustomerContext(
            session_id="sid-bst05",
            session_token="tok-bst05",
            active_service="Email Server",
            interested_services=["Cloud Server", "Colocation", "Email Server"],
            topics={
                "Cloud Server": TopicState(service="Cloud Server", budget_text="2 triệu", budget_vnd=2_000_000, updated_at="2026-12-25T00:00:00Z"),
                "Email Server": TopicState(service="Email Server", updated_at="2026-12-25T00:00:00Z"),
            },
        )
        ans = _build_deterministic_context_recall_reply(q, ctx)
        self.assertIn("Cloud Server", ans)
        self.assertIn("2 triệu", ans)

        ctx2 = CustomerContext(
            session_id="sid-k2t5",
            session_token="tok-k2t5",
            active_service="Cloud VPS",
            last_mentioned_plans=["SSD Cloud VPS C"],
        )
        with patched_postgres():
            d = decide_action("có gói nào rẻ hơn không?", ctx2, classify_intent("có gói nào rẻ hơn không?"), extract_entities("có gói nào rẻ hơn không?"))
        self.assertEqual(d.action, DialogueAction.QUERY_DATABASE)
        self.assertTrue(d.needs_sql)
        self.assertFalse(d.needs_rag)

    def test_bst06_pure_ticket_and_escalation_deterministic_fast_reply(self) -> None:
        with patched_postgres(), patch(
            "requests.get", side_effect=ConnectionError("offline")
        ), patch("requests.post", side_effect=ConnectionError("offline")):
            tok = "bst06-tkt"
            process_chat_message(tok, "VPS hiện tại của tôi đang bị lỗi 502 không vào được web")
            r_tkt = process_chat_message(tok, "SĐT của tôi là 0933334455, gắn vào phiếu vừa rồi giúp tôi")
            self.assertEqual(r_tkt["action"], "create_support_ticket")
            self.assertEqual(r_tkt["modelInfo"]["generationMethod"], "deterministic")
            self.assertIn("TKT-", r_tkt["reply"])
            self.assertIn("0933334455", r_tkt["reply"])
            self.assertNotIn("Cần bổ sung liên hệ", r_tkt["reply"])

            r_esc = process_chat_message(tok, "Cho tôi gặp nhân viên hỗ trợ trực tiếp ngay")
            self.assertEqual(r_esc["action"], "escalate_to_human")
            self.assertEqual(r_esc["modelInfo"]["generationMethod"], "deterministic")
            self.assertIn("ESC-", r_esc["reply"])

    def test_bst07_scale_1000_plans_fast_cdn_category_and_unlisted_code_clarification(self) -> None:
        plans_1000 = [
            {
                "plan_code": f"WWN-BG-{i:04d}",
                "service_category": "CDN" if i > 910 else "CLOUD_VPS",
                "plan_name": f"CDN Gói {i}TB (1 tháng)" if i > 910 else f"VPS NVMe Pro {i}C (1 tháng)",
                "price_vnd": 100_000 + i * 1000,
                "vcpu": 2 if i <= 910 else None,
                "ram_base_gb": 2.0 if i <= 910 else None,
                "ram_bonus_gb": 0.0,
                "storage_gb": 40 if i <= 910 else None,
                "service_details": "Chi tiết",
                "promotion": "Ưu đãi",
                "source_page": 1,
            }
            for i in range(1, 1001)
        ]
        with patched_postgres(), patch("backend.services.sql_service.get_all_service_plans", return_value=plans_1000):
            t0 = time.perf_counter()
            res_cdn = try_query_service_plans_sql("Bảng giá CDN gói 1TB")
            dt_sql = (time.perf_counter() - t0) * 1000.0
            self.assertTrue(res_cdn.get("matched"))
            self.assertTrue(all(p["service_category"] == "CDN" for p in res_cdn["plans"]))
            self.assertLess(dt_sql, 50.0)

        t1 = time.perf_counter()
        ok, viol, _ = verify_summary_against_grounded_facts(
            "• Gói VPS NVMe Pro 1C (1 tháng) giá 999.000₫/tháng.",
            catalog_plans=plans_1000,
        )
        dt_ver = (time.perf_counter() - t1) * 1000.0
        self.assertFalse(ok)
        self.assertTrue(viol)
        self.assertLess(dt_ver, 30.0)

        # Unlisted external code clarification
        with patched_postgres(), patch(
            "requests.get", side_effect=ConnectionError("offline")
        ), patch("requests.post", side_effect=ConnectionError("offline")):
            r_unlisted = process_chat_message(
                "bst07-unlisted",
                "Bên bạn có gói GCN-BG-0001 VPS NVMe Pro 1C-1G giá 95.000đ không?",
            )
            self.assertIn("GCN-BG-0001", r_unlisted["reply"])
            self.assertIn("không nằm trong bảng giá chính thức", r_unlisted["reply"].lower())


if __name__ == "__main__":
    unittest.main()
