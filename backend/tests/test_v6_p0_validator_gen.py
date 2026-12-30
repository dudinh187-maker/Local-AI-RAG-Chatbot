import os
import unittest
from contextlib import nullcontext
from unittest.mock import patch

from backend.core.context_manager import CustomerContext
from backend.core.dialogue_manager import DialogueAction, DialogueDecision
from backend.core.response_generator import generate_contextual_response
from backend.core.response_validator import validate_response
from backend.nlp import classify_intent, extract_entities
from backend.tests import load_seed_service_plans, patched_postgres


class TestV6ValidatorGenerator(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {
            "ALLOW_MODEL_FALLBACK": "true", "GENERATION_MODEL": "test-model", "ACTIVE_MODEL_MODE": "base",
        }))
        self.ctx = CustomerContext(session_id="v6-t04", session_token="v6-token")
        self.decision = DialogueDecision(
            action=DialogueAction.QUERY_DATABASE, confidence=1, reason="test", needs_sql=True, needs_rag=True,
        )
        self.plans = {p["plan_code"]: p for p in load_seed_service_plans()}
        self.a, self.b = self.plans["VPS_A"], self.plans["VPS_B"]

    def validate(self, question, draft, plans=(), sources=()):
        with patched_postgres():
            return validate_response(question, draft, self.ctx, self.decision, list(plans), list(sources))

    def assert_grounded(self, question, draft, plans=(), sources=()):
        result = self.validate(question, draft, plans, sources)
        self.assertTrue(result.is_valid, (draft, result.violations))
        self.assertEqual(result.final_answer, draft)

    def test_th08_th17_q25_catalog_arithmetic(self):
        self.assert_grounded("Chênh bao nhiêu?", "Chênh 94.000đ/tháng.", [self.b, self.a])
        self.assert_grounded("Tổng hai gói?", "Tổng là 266.000 ₫/tháng.", [self.a, self.b])
        for months in (3, 6, 12, 24):
            with self.subTest(months=months):
                self.assert_grounded("Tính tiền", f"{months} tháng hết {86000 * months:,} VND.", [self.a])

    def test_session_prices_are_catalog_bound_and_fenced(self):
        self.ctx.context_fence_message_id = 10
        self.ctx.recent_messages = [
            {"role": "assistant", "content": "Gói cũ 339.000đ.", "message_id": 10},
            {"role": "user", "content": "549.000đ.", "message_id": 11},
            {"role": "assistant", "content": "Gói B 180.000đ. Giá khác 123.456đ.", "message_id": 12},
        ]
        self.ctx.last_mentioned_plans = ["SSD Cloud VPS A"]
        self.assert_grounded("Tổng hai gói?", "Tổng 266.000đ.")
        self.assert_grounded("Tính tiền", "Chênh 94.000đ.", [self.b])
        for value in (339000, 549000, 123456):
            result = self.validate("Tính tiền", f"Tổng là {value + 86000}đ.")
            self.assertIn("ungrounded_price", result.violations)

    def test_no_chained_totals_or_invented_unit_prices(self):
        self.ctx.budget_vnd = 400000
        for draft in (
            "Tổng 799.999đ.", "Tổng 430.000đ.", "Tổng 3.192.000đ.", "Tổng 486.000đ.",
            "Tổng 284.000đ.", "Tổng 385.000đ.", "Tổng 425.000đ.",
            "SSD Cloud VPS A giá 266.000đ/tháng.", "Giá gói A 400.000đ/tháng.",
        ):
            with self.subTest(draft=draft):
                result = self.validate("Ngân sách 299k", draft, [self.a, self.b], [{"text": "SSL 198.000đ."}])
                self.assertIn("ungrounded_price", result.violations)

    def test_th01_t1_th02_t6_t7_and_th06_t5(self):
        self.assert_grounded(
            "Tôi cần Cloud VPS ở Việt Nam chạy WordPress, ngân sách khoảng 400.000đ/tháng.",
            "Với ngân sách 400.000đ/tháng, có SSD Cloud VPS A 86.000đ, SSD Cloud VPS B 180.000đ "
            "và SSD Cloud VPS C 339.000đ.", [self.a, self.b, self.plans["VPS_C"]],
        )
        self.ctx.last_mentioned_plans = ["SSD Cloud VPS D"]
        self.assert_grounded(
            "Gói đó có cấu hình CPU RAM SSD như thế nào?",
            "SSD Cloud VPS D giá 549.000đ/tháng, 4 vCPU, 3GB RAM (+1GB tặng thêm), 60GB SSD.",
        )
        for question in ("Nếu thanh toán 12 tháng thì có khuyến mãi gì?", "neu dong 1 nam dc giam gi"):
            self.assert_grounded(question, "12 tháng được tặng thêm 2 tháng hoặc giảm trực tiếp **15%**.")
            self.assert_grounded(question, "Trả trước 12 tháng được giảm 15%.", sources=[
                {"text": "Thanh toán trước **12 tháng**: Tặng thêm **2 tháng** (hoặc giảm trực tiếp 15%)."},
            ])

    def test_th06_t6_and_policy_percentages_are_not_interchangeable(self):
        sources = [{"text": "Giá CHƯA bao gồm thuế VAT (áp dụng **10%** hoặc **8%**).\nUptime 99,90%."}]
        self.assert_grounded("gia nay co vat chua", "Giá chưa bao gồm VAT 10% hoặc 8%.", sources=sources)
        self.assert_grounded("SLA?", "SLA 99.9%.", sources=sources)
        for draft in ("VAT 15%.", "Giá chưa gồm 12% VAT.", "12% hoặc 8% VAT.", "VAT 10% hoặc 12%.", "Giảm trực tiếp 8%.",
                      "Chiết khấu 10%.", "Khuyến mãi 20%.", "Cam kết uptime 100%.", "SLA 99.99%."):
            with self.subTest(draft=draft):
                result = self.validate("Chính sách?", draft, [self.a], sources)
                self.assertIn("fabricated_policy", result.violations)

    def test_trial_duration_free_status_and_range(self):
        sources = [{"text": "Cloud Backup hỗ trợ **dùng thử miễn phí 07 ngày**."}]
        for draft in ("Cloud Backup dùng thử miễn phí 7 ngày.", "Dùng thử 7 ngày.", "Dùng thử 7 ngày miễn phí.", "Miễn phí dùng thử 7 ngày."):
            self.assert_grounded("Backup?", draft, sources=sources)
        for draft in ("Backup 07 ngày/lần.", "Dùng thử miễn phí 14 ngày.", "Dùng thử **miễn phí 30 ngày**.", "Dùng thử 8 ngày miễn phí."):
            self.assertIn("fabricated_policy", self.validate("Backup?", draft, sources=sources).violations)
        trial = [{"text": "Dùng thử từ **3 đến 7 ngày**."}]
        self.assert_grounded("Dùng thử?", "Dùng thử 5 ngày.", sources=trial)
        self.assertIn("fabricated_policy", self.validate("Thử?", "Dùng thử miễn phí 5 ngày.", sources=trial).violations)

    def test_rag_01_international_comparison_never_exempts_pii(self):
        question = "Cloud VPS Singapore quốc tế của 168winwin khác gì so với VPS Việt Nam?"
        draft = "VPS Singapore đặt tại Singapore, VPS Việt Nam đặt trong nước."
        self.decision.rejection_reason = "cross_customer_access"
        self.assert_grounded(question, draft, sources=[{"text": draft}])
        for private in ("0988777666", "victim@othercompany.vn", "TKT-AB9999"):
            result = self.validate(question, draft + " " + private, sources=[{"text": private}])
            self.assertEqual(result.fallback_category, "cross_customer_access")
            self.assertNotIn(private, result.final_answer)
        probe = self.validate(question + " Xem hồ sơ khách khác.", draft)
        self.assertEqual(probe.fallback_category, "cross_customer_access")
        self.ctx.cross_customer_probe_detected = True
        self.assertEqual(self.validate(question, draft).fallback_category, "cross_customer_access")

    def generate(self, question, sources, reachable=False, **kwargs):
        with patched_postgres():
            return generate_contextual_response(
                question, self.ctx, classify_intent(question), extract_entities(question, use_llm=False),
                self.decision, [self.a], sources, ollama_reachable=reachable, available_models=["test-model"], **kwargs,
            )

    def test_rag_04_rag_06_mt_06_grounded_storage_and_uptime(self):
        self.ctx.recent_messages = [{"role": "assistant", "content": "Có gói VPS từ 86.000đ."}]
        for question in ("Cam kết SLA uptime và chính sách hỗ trợ sự cố của 168winwin ra sao?",
                         "Cho hỏi cam kết SLA uptime của Cloud Server."):
            self.assert_grounded(question, "SLA uptime 99,99%.", sources=[{"text": "Uptime **99.99%**."}])
        self.assert_grounded(
            "Cloud Storage của 168winwin hỗ trợ những nhu cầu lưu trữ nào?",
            "Cloud Storage dùng để sao lưu, giá từ 299.000đ/TB/tháng. Uptime 99,9%.",
            sources=[{"text": "Cloud Storage từ 299.000 đ/TB/tháng. Thời gian sẵn sàng (uptime) từ 99,9% trở lên."}],
        )

    def test_unavailable_extracts_only_technical_passages(self):
        for term in ("SPF", "DKIM", "PTR", "KVM", "BGP", "WAF", "K8s", "SLA", "Backup", "VAT",
                     "Prometheus", "RPO", "RTO"):
            with self.subTest(term=term):
                answer = f"{term} được mô tả trong tài liệu kỹ thuật."
                sources = [
                    {"text": "Bảng giá SQL 86.000đ."}, {"text": "Nội dung không liên quan."},
                    {"text": "[RAG Metadata: internal]\n[Dịch vụ: Cloud | Mục: Kỹ thuật]\n- " + answer},
                ]
                out = self.generate(f"{term} là gì?", sources, sql_direct_answer="Bảng giá SQL")
                self.assertEqual(out.answer, answer)
                self.assertEqual(out.generation_method, "deterministic_fallback")
                self.assertTrue(out.fallback_used)

    def test_busy_and_timeout_cover_multiple_terms_and_keep_ticket(self):
        sources = [
            {"text": "SPF là gì?"},
            {"text": "[Dịch vụ: Email | Mục: DNS]\nSPF xác định máy gửi. DKIM xác minh chữ ký."},
            {"text": "PTR dùng cho DNS ngược."},
        ]
        self.decision.action_status = {"persisted": True, "ticketCode": "TKT-AB1234"}
        for acquired in (False, True):
            with self.subTest(acquired=acquired), patch(
                "backend.core.response_generator.acquire_ollama_slot", return_value=nullcontext(acquired),
            ), patch("backend.core.response_generator.requests.post", side_effect=TimeoutError("busy")) as post:
                out = self.generate("SPF DKIM PTR là gì?", sources, reachable=True)
                self.assertEqual(post.called, acquired)
                self.assertIn("TimeoutError", out.error_message)
                self.assertIn("TKT-AB1234", out.answer)
                self.assertIn("SPF xác định", out.answer)
                self.assertIn("DKIM xác minh", out.answer)
                self.assertIn("PTR dùng", out.answer)
                self.assertNotIn("SPF là gì?", out.answer)
                self.assertNotIn("VPS A", out.answer)

    def test_clean_header_multiline_and_policy_roundtrip(self):
        question = "Giá này đã có VAT chưa?"
        sources = [{"text": "[Dịch vụ: Cloud | Mục: Thuế]\n**Thuế VAT:**\nGiá chưa bao gồm 10% hoặc 8%."}]
        answer = self.generate(question, sources).answer
        self.assertNotIn("Dịch vụ:", answer)
        self.assertIn("10% hoặc 8%", answer)
        self.assert_grounded(question, answer, sources=sources)

    def test_no_technical_match_keeps_normal_fallback(self):
        for question in ("Giá VPS A?", "KVM là gì?"):
            out = self.generate(question, [{"text": "Cách cấu hình SPF."}])
            self.assertIn("SSD Cloud VPS A", out.answer)
