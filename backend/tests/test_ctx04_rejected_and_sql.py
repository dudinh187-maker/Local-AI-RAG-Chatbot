from __future__ import annotations

import unittest
from unittest.mock import patch

from backend.services.chat_service import process_chat_message
from backend.services.sql_service import try_query_service_plans_sql
from backend.tests import patched_postgres


class TestCTX04RejectedAndSQL(unittest.TestCase):
    def test_k1_t2_sizing_respects_cloud_vps_category(self) -> None:
        with patched_postgres():
            res = try_query_service_plans_sql(
                "Tôi cần thuê Cloud VPS chạy website WordPress khoảng 300 người dùng đồng thời"
            )
            self.assertTrue(res.get("matched"))
            plans = res.get("plans") or []
            self.assertTrue(plans)
            self.assertTrue(all(p["service_category"] == "CLOUD_VPS" for p in plans))

    def test_k1_t6_ram_8gb_never_returns_1gb_vps_a(self) -> None:
        with patched_postgres():
            res = try_query_service_plans_sql(
                "Nếu tôi cần tăng RAM lên 8GB thì nên chọn gói nào?",
                effective_query="Nếu tôi cần tăng RAM lên 8GB thì nên chọn gói nào? (Dịch vụ: Cloud VPS)",
            )
            self.assertTrue(res.get("matched"))
            for p in res.get("plans") or []:
                total_ram = float(p.get("ram_base_gb") or 0) + float(p.get("ram_bonus_gb") or 0)
                self.assertGreaterEqual(total_ram, 8.0)

    def test_k2_t5_cheaper_returns_strictly_cheaper_plan(self) -> None:
        with patched_postgres():
            res = try_query_service_plans_sql(
                "có gói nào rẻ hơn không?",
                effective_query="có gói nào rẻ hơn không? (Gói tham chiếu: SSD Cloud VPS C; Dịch vụ: Cloud VPS)",
            )
            self.assertTrue(res.get("matched"))
            plans = res.get("plans") or []
            self.assertTrue(plans)
            self.assertTrue(all(int(p["price_vnd"]) < 286_000 for p in plans))
            self.assertFalse(any(p["plan_name"] == "SSD Cloud VPS C" for p in plans))

    def test_k6_t5_budget_400k_returns_cloud_vps_plans(self) -> None:
        with patched_postgres():
            res = try_query_service_plans_sql(
                "Quay lại nhu cầu Cloud VPS lúc nãy, với ngân sách 400k của tôi thì chọn gói nào?"
            )
            self.assertTrue(res.get("matched"))
            plans = res.get("plans") or []
            self.assertTrue(len(plans) >= 1)
            self.assertTrue(all(int(p["price_vnd"]) <= 400_000 for p in plans))

    def test_k4_rejected_plans_filtered_on_all_sql_branches(self) -> None:
        with patched_postgres(), patch(
            "requests.get", side_effect=ConnectionError("offline")
        ), patch("requests.post", side_effect=ConnectionError("offline")):
            tok = "ctx04-k4-rej"
            process_chat_message(session_token=tok, message="Tôi cần tư vấn Cloud VPS ngân sách 600k/tháng")
            res2 = process_chat_message(
                session_token=tok,
                message="Gói SSD Cloud VPS A yếu quá, tôi không chọn gói này đâu",
            )
            self.assertNotIn("SSD Cloud VPS A", res2["reply"].split("không chọn")[0])


if __name__ == "__main__":
    unittest.main()
