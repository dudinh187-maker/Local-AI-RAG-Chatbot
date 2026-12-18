import unittest

from backend.nlp import (
    INTENT_LABELS_VI,
    UNKNOWN_VALUE,
    IntentType,
    classify_intent,
    extract_entities,
)


class TestIntentClassifier(unittest.TestCase):
    def test_all_17_intents(self) -> None:
        cases = [
            ("Công ty bạn đang cung cấp những dịch vụ gì?", IntentType.SERVICE_DISCOVERY),
            ("Gói Cloud VPS giá bao nhiêu tiền 1 tháng?", IntentType.PRICING_INQUIRY),
            ("Cấu hình gói này có bao nhiêu vCPU, RAM và SSD?", IntentType.SPEC_INQUIRY),
            ("Tư vấn giúp mình chọn gói phù hợp để chạy web bán hàng", IntentType.CONSULTATION),
            ("So sánh Cloud Server với Cloud VPS khác nhau gì?", IntentType.COMPARISON),
            ("Hệ thống có bảo mật chống DDoS và uptime ổn định không?", IntentType.PERFORMANCE_SECURITY_STABILITY),
            ("Mình muốn đăng ký mua gói Cloud VPS ngay", IntentType.SERVICE_REGISTRATION),
            ("Bên bạn hỗ trợ thanh toán chuyển khoản hay xuất hóa đơn VAT không?", IntentType.PAYMENT),
            ("Mình bị lỗi không kết nối được SSH vào máy chủ, hỗ trợ kỹ thuật giúp", IntentType.TECHNICAL_SUPPORT),
            ("Mình muốn nâng cấp thêm RAM và CPU cho VPS hiện tại", IntentType.UPGRADE_DOWNGRADE),
            ("Gói của mình sắp hết hạn, làm sao để gia hạn tiếp?", IntentType.RENEWAL),
            ("Tôi muốn hủy dịch vụ và hỏi chính sách hoàn tiền", IntentType.CANCELLATION_REFUND),
            ("Tôi đang dùng nhà cung cấp khác, muốn chuyển đổi dữ liệu sang bên bạn", IntentType.PROVIDER_MIGRATION),
            ("Tháng này có chương trình khuyến mãi hay ưu đãi 12 tháng không?", IntentType.PROMOTION),
            ("Dịch vụ quá tệ, chậm chạp và tôi rất bức mình, tôi muốn khiếu nại", IntentType.COMPLAINT),
            ("Cho tôi gặp nhân viên tư vấn trực tiếp nhé", IntentType.HUMAN_AGENT_REQUEST),
            ("Hôm nay thời tiết Hà Nội thế nào và tỷ số bóng đá ra sao?", IntentType.OUT_OF_SCOPE),
        ]
        for text, expected in cases:
            with self.subTest(expected=expected, text=text):
                res = classify_intent(text)
                self.assertIn(expected, res.intents, f"Expected {expected} in {res.intents} for: {text}")
                self.assertEqual(res.primary_intent_label, INTENT_LABELS_VI[res.primary_intent])

    def test_unaccented_abbreviations_and_typos(self) -> None:
        # Unaccented + abbreviations + typos
        res1 = classify_intent("goi clould sever nay gia bn 1 thg vay")
        self.assertIn(IntentType.PRICING_INQUIRY, res1.intents)

        res2 = classify_intent("cho gap nv kt gap, vps ko vao dc ssh")
        self.assertTrue(
            IntentType.HUMAN_AGENT_REQUEST in res2.intents
            or IntentType.TECHNICAL_SUPPORT in res2.intents
        )

        res3 = classify_intent("co chuong trinh khuyem mai giam gia ko")
        self.assertIn(IntentType.PROMOTION, res3.intents)

    def test_multi_intent(self) -> None:
        res = classify_intent(
            "So sánh Cloud Server với Cloud VPS, báo giá và cho biết có khuyến mãi gì không?"
        )
        self.assertTrue(res.is_multi_intent)
        self.assertIn(IntentType.COMPARISON, res.intents)
        self.assertIn(IntentType.PRICING_INQUIRY, res.intents)
        self.assertIn(IntentType.PROMOTION, res.intents)

    def test_context_dependent_followup(self) -> None:
        history = [
            {"role": "user", "content": "Cho mình hỏi gói Cloud Server bên bạn"},
            {"role": "assistant", "content": "Bên mình có nhiều gói Cloud Server..."},
        ]
        res = classify_intent("Gói đó nâng cấp RAM được không?", history=history)
        self.assertTrue(res.context_dependent)
        self.assertIn(IntentType.UPGRADE_DOWNGRADE, res.intents)

        res_inherit = classify_intent("Thế còn gói đó thì sao?", history=history)
        self.assertTrue(res_inherit.context_dependent)
        self.assertNotEqual(res_inherit.primary_intent, IntentType.OUT_OF_SCOPE)


class TestEntityExtractor(unittest.TestCase):
    def test_full_entity_extraction(self) -> None:
        msg = (
            "Công ty mình là doanh nghiệp cần thuê Cloud VPS chạy website bán hàng, "
            "ngân sách khoảng 1.5 triệu/tháng, cần 4 vCPU, 16GB RAM, GPU RTX 4090, 200GB SSD, "
            "cài Ubuntu 22.04 trong 12 tháng. Mình là dev nên rành kỹ thuật, đang cần gấp trong hôm nay và rất hài lòng."
        )
        res = extract_entities(msg)
        self.assertEqual(res.customer_type, "Doanh nghiệp")
        self.assertEqual(res.service_interest, "Cloud VPS")
        self.assertEqual(res.use_case, "Chạy website / Thương mại điện tử")
        self.assertIn("1.5 trieu", res.budget)
        self.assertEqual(res.hardware_requirements.cpu, "4 vcpu")
        self.assertEqual(res.hardware_requirements.ram, "16gb ram")
        self.assertEqual(res.hardware_requirements.gpu, "RTX 4090")
        self.assertEqual(res.hardware_requirements.ssd, "200gb ssd")
        self.assertIn("Ubuntu", res.operating_system)
        self.assertEqual(res.usage_duration, "12 thang")
        self.assertEqual(res.technical_level, "Chuyên sâu / Kỹ thuật viên")
        self.assertEqual(res.customer_sentiment, "Tích cực")
        self.assertEqual(res.urgency_level, "Khẩn cấp / Cao")
        self.assertEqual(res.missing_information, [])

    def test_missing_information_never_hallucinated(self) -> None:
        res = extract_entities("Tôi muốn hỏi giá gói Cloud Server")
        self.assertEqual(res.service_interest, "Cloud Server")
        self.assertEqual(res.customer_type, UNKNOWN_VALUE)
        self.assertEqual(res.use_case, UNKNOWN_VALUE)
        self.assertEqual(res.budget, UNKNOWN_VALUE)
        self.assertEqual(res.hardware_requirements.cpu, UNKNOWN_VALUE)
        self.assertEqual(res.hardware_requirements.ram, UNKNOWN_VALUE)
        self.assertEqual(res.hardware_requirements.gpu, UNKNOWN_VALUE)
        self.assertEqual(res.hardware_requirements.ssd, UNKNOWN_VALUE)
        self.assertEqual(res.operating_system, UNKNOWN_VALUE)
        self.assertEqual(res.usage_duration, UNKNOWN_VALUE)
        self.assertEqual(res.technical_level, UNKNOWN_VALUE)
        self.assertEqual(res.customer_sentiment, UNKNOWN_VALUE)
        self.assertEqual(res.urgency_level, UNKNOWN_VALUE)
        self.assertIn("Ngân sách", res.missing_information)
        self.assertIn("CPU", res.missing_information)
        self.assertIn("RAM", res.missing_information)


if __name__ == "__main__":
    unittest.main()
