from __future__ import annotations

import re
import unittest
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import backend.services.chat_service as chat_service
from backend.core.context_manager import CustomerContext, load_context
from backend.core.datacenter_info import extract_preferred_location
from backend.core.dialogue_manager import DialogueAction, DialogueDecision, decide_action
from backend.core.domain_guard import check_domain_lock
from backend.core.response_generator import build_system_prompt, generate_contextual_response
from backend.core.response_validator import validate_response
from backend.nlp import UNKNOWN_VALUE, IntentType, classify_intent, extract_entities
from backend.services.unmet_note_service import detect_unmet_request
from backend.tests import load_seed_service_plans, patched_postgres

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DOCX_PATH = PROJECT_ROOT / "Tình huống kiểm thử 1.docx"

SCENARIOS_20: list[dict] = [
    {
        "id": 1,
        "title": "Khách hàng hoàn toàn không biết về VPS",
        "turns": [
            "Chào bạn, bên mình có cho thuê máy tính online không?",
            "VPS là gì thế bạn? Nó có giống máy tính mình đang dùng ở nhà không?",
            "Nếu mình tắt máy tính ở nhà thì cái VPS đấy có tắt theo không?",
            "Mình có thể điều khiển nó bằng điện thoại được không?",
            "Mình không biết lập trình thì có sử dụng được không?",
            "Thế bên bạn có cài đặt sẵn cho mình không hay mình phải tự làm?",
            "Nếu mình lỡ xóa nhầm dữ liệu thì có lấy lại được không?",
            "Vậy để dùng thử thì mình cần bỏ ra ít nhất bao nhiêu tiền?",
        ],
    },
    {
        "id": 2,
        "title": "Sinh viên triển khai đồ án website",
        "turns": [
            "Em đang làm đồ án ở trường, bên mình có VPS giá rẻ không ạ?",
            "Website của em viết bằng C# ASP.NET và dùng SQL Server thì thuê gói nào?",
            "Nhóm em có 5 người, tất cả có thể truy cập vào VPS cùng lúc không?",
            "Em chỉ có ngân sách 200k/tháng thôi.",
            "Nếu em chuyển sang Linux thì có tiết kiệm chi phí hơn không?",
            "Bên mình có hỗ trợ cài SQL Server không ạ?",
            "Em chưa mua tên miền thì thầy có truy cập được website không?",
            "Em chỉ cần sử dụng trong 2 tháng, có bắt buộc đăng ký lâu dài không?",
            "Sau khi bảo vệ đồ án xong, em muốn tải toàn bộ dữ liệu về máy thì làm thế nào?",
        ],
    },
    {
        "id": 3,
        "title": "Khách hàng có ngân sách thấp nhưng yêu cầu cao",
        "turns": [
            "Shop có VPS nào dưới 100k không?",
            "Mình muốn chạy website, database và chatbot AI trên cùng một máy.",
            "Website cũng không nhiều người dùng lắm, khoảng 100 người mỗi ngày.",
            "Chatbot mình chạy Ollama, model khoảng 7B.",
            "Gói RAM 2 GB chạy được không?",
            "Nhưng mình không muốn tăng ngân sách.",
            "Nếu chỉ chạy website và database trên VPS, còn AI chạy trên máy tính ở nhà thì sao?",
            "Thế có cách nào kết nối hai máy với nhau không?",
            "Tóm lại với 100k thì mình có thể làm được những gì?",
        ],
    },
    {
        "id": 4,
        "title": "Chủ cửa hàng thương mại điện tử",
        "turns": [
            "Web bán hàng của mình dạo này hay bị chậm, bên bạn có VPS nào cải thiện được không?",
            "Mình đang dùng WordPress với WooCommerce.",
            "Website có khoảng 2.000 sản phẩm và 3.000 lượt truy cập mỗi ngày.",
            "Những ngày chạy quảng cáo thì lượng truy cập có thể tăng gấp 5 lần.",
            "Mình muốn thuê gói khoảng 500k/tháng.",
            "Nếu đang có khách đặt hàng mà VPS bị quá tải thì chuyện gì xảy ra?",
            "Có thể tự động nâng cấu hình khi lượng khách tăng không?",
            "Bên bạn có hỗ trợ chuyển website từ hosting cũ sang VPS không?",
            "Trong lúc chuyển thì khách có đặt hàng được không?",
            "Nếu bị mất dữ liệu đơn hàng thì bên bạn xử lý như thế nào?",
        ],
    },
    {
        "id": 5,
        "title": "Lập trình viên triển khai hệ thống Full Stack",
        "turns": [
            "Tôi cần một VPS Ubuntu để deploy ứng dụng.",
            "Frontend React, backend Node.js, database PostgreSQL và Redis.",
            "Tôi định chạy toàn bộ bằng Docker Compose.",
            "Hệ thống khoảng 500 người dùng, nhưng chỉ có 50 người truy cập đồng thời.",
            "Gói 2 vCPU và 4 GB RAM có ổn không?",
            "Tôi muốn chạy thêm Nginx và GitHub Actions self-hosted runner.",
            "VPS có cấp quyền root đầy đủ không?",
            "Có giới hạn port hoặc lưu lượng outbound không?",
            "Tôi có thể tạo snapshot trước khi deploy phiên bản mới không?",
            "Nếu sau này tách database sang VPS khác thì hai VPS có kết nối qua mạng private được không?",
        ],
    },
    {
        "id": 6,
        "title": "Khách hàng triển khai chatbot AI Local",
        "turns": [
            "Bên bạn có VPS chạy AI được không?",
            "Mình đang xây dựng chatbot bằng Python và Ollama.",
            "Mình muốn chạy model 7B hoặc 8B.",
            "Bên bạn có gói nào sử dụng GPU không?",
            "Nếu không có GPU thì chạy bằng CPU được không?",
            "Mình muốn phục vụ khoảng 10 khách hàng hỏi cùng lúc.",
            "Chatbot cần trả lời trong khoảng 3–5 giây thì cấu hình nào phù hợp?",
            "Mình có thêm database và hệ thống RAG để truy xuất tài liệu doanh nghiệp.",
            "Dữ liệu khách hàng có bị gửi ra ngoài máy chủ không?",
            "Nếu thuê GPU VPS đắt quá, mình có thể chạy AI trên PC ở nhà và thuê VPS để làm backend không?",
            "Nếu máy tính ở nhà mất mạng thì chatbot trên website sẽ hoạt động như thế nào?",
            "Với ngân sách 1 triệu/tháng thì phương án nào hợp lý nhất?",
        ],
    },
    {
        "id": 7,
        "title": "Forex Trader chạy MT4 và MT5",
        "turns": [
            "VPS bên bạn có chạy được MT5 không?",
            "Mình muốn chạy 4 tài khoản giao dịch cùng lúc.",
            "Có 2 tài khoản sử dụng EA tự động.",
            "Nếu dùng RAM 2 GB thì có đủ không?",
            "Mình cần Windows thì bên bạn có tính thêm tiền bản quyền không?",
            "Máy chủ của broker mình đặt tại London thì nên chọn VPS ở đâu?",
            "Có cách nào kiểm tra ping từ VPS đến broker trước khi thuê không?",
            "Nếu VPS tự khởi động lại thì MT5 có tự mở lại không?",
            "Nếu đang có lệnh giao dịch mà VPS mất kết nối thì sao?",
            "Mình có thể đăng nhập bằng laptop ở nhà và điện thoại ở bên ngoài không?",
        ],
    },
    {
        "id": 8,
        "title": "Người quản trị máy chủ Minecraft",
        "turns": [
            "Shop có VPS treo server Minecraft không?",
            "Mình chạy Minecraft Java, khoảng 30 người chơi cùng lúc.",
            "Server có khoảng 40 plugin.",
            "Mình cần CPU mạnh hay RAM nhiều hơn?",
            "Gói 4 vCPU, 8 GB RAM có chạy ổn không?",
            "Nếu người chơi tăng lên 80 người thì sao?",
            "Mình muốn sao lưu map tự động mỗi ngày.",
            "Nếu server bị người khác DDoS thì bên bạn có bảo vệ không?",
            "Mình có thể mở port 25565 được không?",
            "Nếu nâng cấp VPS thì có phải tạo lại server và map không?",
        ],
    },
    {
        "id": 9,
        "title": "Khách hàng triển khai Automation bằng n8n",
        "turns": [
            "Mình muốn thuê VPS chạy n8n 24/24.",
            "Mình có khoảng 30 workflow, trong đó 10 workflow hoạt động thường xuyên.",
            "Một số workflow gọi API AI và xử lý video.",
            "Mình định cài n8n bằng Docker.",
            "Nếu tất cả workflow chạy cùng lúc thì VPS có bị treo không?",
            "Mình cần nhận webhook từ các dịch vụ bên ngoài.",
            "Bên bạn có cấp IP public cố định không?",
            "Mình có cần mua tên miền và SSL riêng không?",
            "Nếu VPS khởi động lại thì workflow có tự hoạt động tiếp không?",
            "Mình muốn chuyển toàn bộ workflow sang VPS khác trong tương lai thì có được không?",
        ],
    },
    {
        "id": 10,
        "title": "Doanh nghiệp triển khai phần mềm quản lý nội bộ",
        "turns": [
            "Công ty tôi cần thuê máy chủ để chạy phần mềm quản lý nhân viên.",
            "Khoảng 50 nhân viên sử dụng trong giờ hành chính.",
            "Phần mềm dùng SQL Server và có dữ liệu lương, thông tin nhân viên.",
            "Bên bạn có giải pháp để chỉ nhân viên công ty mới truy cập được không?",
            "Nhân viên làm việc từ xa thì truy cập bằng cách nào?",
            "Bên bạn có quyền xem dữ liệu trong VPS của công ty tôi không?",
            "Có hỗ trợ mã hóa dữ liệu và sao lưu định kỳ không?",
            "Nếu máy chủ gặp sự cố vật lý thì mất bao lâu để khôi phục?",
            "Công ty tôi cần hợp đồng và hóa đơn VAT.",
            "Có thể ký thỏa thuận bảo mật dữ liệu với bên bạn không?",
        ],
    },
    {
        "id": 11,
        "title": "Kỹ sư hệ thống kiểm tra chất lượng hạ tầng",
        "turns": [
            "Hạ tầng VPS bên bạn sử dụng KVM, VMware hay OpenVZ?",
            "CPU vật lý đang sử dụng là dòng nào?",
            "vCPU được cấp dedicated hay shared?",
            "Bên bạn có áp dụng CPU overcommit không?",
            "Nếu các VPS khác trên cùng node chạy CPU 100% thì VPS của tôi có bị ảnh hưởng không?",
            "Ổ NVMe có giới hạn IOPS không?",
            "Tốc độ đọc ghi ngẫu nhiên thực tế là bao nhiêu?",
            "Network port là 100 Mbps, 1 Gbps hay cao hơn?",
            "Có giới hạn CPU usage liên tục không?",
            "Tôi có thể thuê thử một ngày để benchmark trước khi quyết định không?",
        ],
    },
    {
        "id": 12,
        "title": "Khách hàng triển khai hệ thống High Availability",
        "turns": [
            "Tôi cần triển khai hệ thống yêu cầu uptime cao.",
            "Tôi muốn sử dụng 2 VPS để dự phòng cho nhau.",
            "Hai VPS có được đặt trên hai máy chủ vật lý khác nhau không?",
            "Bên bạn có dịch vụ Load Balancer không?",
            "Có hỗ trợ Floating IP để chuyển IP khi một VPS gặp sự cố không?",
            "Nếu một node vật lý bị hỏng thì VPS có tự chuyển sang node khác không?",
            "Database của tôi cần replication giữa hai máy.",
            "Có mạng private để đồng bộ database không?",
            "Bên bạn cam kết SLA bao nhiêu?",
            "Nếu không đạt SLA thì chính sách bồi thường như thế nào?",
        ],
    },
    {
        "id": 13,
        "title": "Khách hàng quan tâm đến bảo mật",
        "turns": [
            "VPS bên bạn có bảo mật tốt không?",
            "Trước đây server của tôi từng bị người khác đăng nhập trái phép.",
            "Bên bạn có firewall riêng cho từng VPS không?",
            "Có hỗ trợ đăng nhập SSH bằng key thay vì mật khẩu không?",
            "Tôi có thể chặn tất cả IP ngoại trừ IP công ty không?",
            "Trang quản lý VPS có xác thực hai yếu tố không?",
            "Bản backup của tôi có được mã hóa không?",
            "Nếu tài khoản quản trị VPS của tôi bị đánh cắp thì phải xử lý như thế nào?",
            "Khi phát hiện đăng nhập bất thường, bên bạn có gửi thông báo không?",
            "Nếu xảy ra sự cố bảo mật thì có bộ phận chuyên trách hỗ trợ không?",
        ],
    },
    {
        "id": 14,
        "title": "Khách hàng phục vụ người dùng quốc tế",
        "turns": [
            "Bên bạn có VPS ở nước ngoài không?",
            "Website của tôi phục vụ khách hàng Mỹ, Nhật Bản và Việt Nam.",
            "Trong đó khoảng 70% khách hàng đến từ Mỹ.",
            "Tôi nên đặt máy chủ ở Việt Nam hay Mỹ?",
            "Nếu sử dụng CDN thì đặt VPS ở Việt Nam có được không?",
            "VPS ở Singapore có phù hợp với cả ba thị trường không?",
            "Có thể kiểm tra latency từ từng khu vực không?",
            "Nếu chuyển location thì IP có thay đổi không?",
            "Bên bạn có hỗ trợ chuyển dữ liệu giữa các datacenter không?",
            "Giá VPS tại từng khu vực có khác nhau không?",
        ],
    },
    {
        "id": 15,
        "title": "Khách hàng so sánh với đối thủ",
        "turns": [
            "Gói 4 GB RAM bên bạn giá bao nhiêu?",
            "Mình thấy bên khác bán cùng cấu hình chỉ 150k.",
            "Sao bên bạn lại đắt hơn?",
            "Cùng 2 CPU, 4 GB RAM thì hiệu năng khác nhau ở đâu?",
            "Bạn có chứng minh được VPS bên bạn tốt hơn không?",
            "Bên kia cho backup miễn phí, bên bạn có không?",
            "Nếu mình mua 3 VPS thì có giảm giá không?",
            "Thuê 6 tháng có được ưu đãi hơn không?",
            "Nếu không giảm giá thì mình có lý do gì để chọn bên bạn?",
        ],
    },
    {
        "id": 16,
        "title": "Khách hàng liên tục thay đổi nhu cầu",
        "turns": [
            "Mình cần thuê VPS chạy website.",
            "Ngân sách khoảng 300k/tháng.",
            "À mình muốn chạy cả database nữa.",
            "Website chỉ khoảng 100 người truy cập mỗi ngày.",
            "Mình vừa trao đổi với bạn, có thể sẽ chạy thêm chatbot.",
            "Nhưng chatbot dùng API Gemini thôi, không chạy AI Local.",
            "Mình muốn chuyển từ Linux sang Windows.",
            "Thôi, nếu Windows tốn thêm phí thì mình dùng Linux cũng được.",
            "Mình có thể nâng ngân sách lên 450k.",
            "Dựa trên tất cả thông tin mình vừa nói, bạn chốt giúp mình gói phù hợp nhất.",
        ],
    },
    {
        "id": 17,
        "title": "Khách hàng nghi ngờ và sợ bị lừa đảo",
        "turns": [
            "Bên bạn là công ty hay cá nhân bán VPS vậy?",
            "Có địa chỉ văn phòng không?",
            "Làm sao mình biết bên bạn uy tín?",
            "Mình có cần thanh toán toàn bộ trước không?",
            "Sau khi chuyển tiền thì bao lâu mới nhận được VPS?",
            "Nếu chuyển tiền rồi mà không nhận được dịch vụ thì sao?",
            "Có hợp đồng hoặc hóa đơn xác nhận giao dịch không?",
            "Mình có thể thanh toán từng tháng thay vì cả năm không?",
            "Nếu đang sử dụng mà bên bạn ngừng cung cấp dịch vụ thì dữ liệu của mình xử lý như thế nào?",
        ],
    },
    {
        "id": 18,
        "title": "Khách hàng phàn nàn VPS bị chậm",
        "turns": [
            "Alo shop, VPS mới thuê hôm qua mà sao lag thế?",
            "Ban ngày dùng bình thường nhưng cứ buổi tối là chậm.",
            "CPU chỉ có 20%, RAM dùng khoảng 50%.",
            "Mạng nhà mình vẫn bình thường.",
            "Mình đã thử khởi động lại VPS nhưng không cải thiện.",
            "Có phải bên bạn bán quá nhiều VPS trên cùng một máy chủ không?",
            "Có cách nào kiểm tra nguyên nhân chính xác không?",
            "Bên bạn có thể chuyển mình sang node khác được không?",
            "Nếu chuyển thì dữ liệu của mình có bị mất không?",
            "Nếu tình trạng này vẫn tiếp diễn thì mình muốn hoàn tiền.",
        ],
    },
    {
        "id": 19,
        "title": "Khách hàng bị mất kết nối và đang tức giận",
        "turns": [
            "VPS bên bạn bị gì vậy? Web của tôi không vào được!",
            "Tôi đang chạy quảng cáo, mỗi phút đều mất tiền.",
            "Tôi không SSH vào được luôn.",
            "Trang quản lý vẫn báo VPS đang hoạt động.",
            "Tôi đã khởi động lại hai lần rồi.",
            "Các bạn có kiểm tra được máy chủ của tôi không?",
            "Tôi không cần giải thích dài dòng, bao giờ web hoạt động lại?",
            "Nếu khách hàng của tôi không đặt được hàng thì bên bạn có chịu trách nhiệm không?",
            "Cho tôi gặp nhân viên kỹ thuật ngay.",
            "Tôi cần mã yêu cầu hỗ trợ để theo dõi sự cố.",
        ],
    },
    {
        "id": 20,
        "title": "Khách hàng quên gia hạn và có nguy cơ mất dữ liệu",
        "turns": [
            "Sao hôm nay mình không truy cập được VPS vậy?",
            "Mình vừa kiểm tra thì hình như VPS hết hạn từ 3 ngày trước.",
            "Mình quên gia hạn mất rồi.",
            "Trên VPS có database và dữ liệu khách hàng rất quan trọng.",
            "Bên bạn đã xóa VPS của mình chưa?",
            "Nếu mình thanh toán ngay thì dữ liệu có còn nguyên không?",
            "Nếu VPS đã bị xóa thì còn bản backup nào không?",
            "Mình muốn gia hạn thêm 6 tháng để tránh quên.",
            "Có thể bật thông báo trước ngày hết hạn không?",
            "Nếu khôi phục được thì hướng dẫn mình sao lưu toàn bộ dữ liệu ra ngoài nhé.",
        ],
    },
]


def _extract_docx_scenarios() -> list[dict]:
    with zipfile.ZipFile(DOCX_PATH) as z:
        tree = ET.fromstring(z.read("word/document.xml"))
    ns_p = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}p"
    ns_t = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}t"
    lines = [
        "".join(t.text for t in p.iter(ns_t) if t.text).strip()
        for p in tree.iter(ns_p)
    ]
    lines = [ln for ln in lines if ln]

    parsed: list[dict] = []
    cur: dict | None = None
    in_conv = False
    for ln in lines:
        m = re.match(r"^Tình huống\s+(\d+):\s*(.+)$", ln)
        if m:
            cur = {"id": int(m.group(1)), "title": m.group(2), "turns": []}
            parsed.append(cur)
            in_conv = False
        elif ln.startswith("Hội thoại:"):
            in_conv = True
        elif ln.startswith("Mục tiêu kiểm thử:"):
            in_conv = False
        elif in_conv and cur is not None:
            cur["turns"].append(ln)
    return parsed


class TestScenarioSuite20(unittest.TestCase):
    def setUp(self):
        chat_service.CHAT_RESPONSE_CACHE.clear()
        self.plans = load_seed_service_plans()
        self.vps_b = next(p for p in self.plans if p["plan_code"] == "VPS_B")

    def test_docx_matches_embedded_20_scenarios_196_turns(self):
        self.assertEqual(len(SCENARIOS_20), 20)
        self.assertEqual(sum(len(s["turns"]) for s in SCENARIOS_20), 196)
        if DOCX_PATH.exists():
            parsed = _extract_docx_scenarios()
            self.assertEqual(len(parsed), 20)
            self.assertEqual(sum(len(s["turns"]) for s in parsed), 196)
            for exp, act in zip(SCENARIOS_20, parsed):
                self.assertEqual(exp["id"], act["id"])
                self.assertEqual(exp["turns"], act["turns"])

    def test_all_20_scenarios_196_turns_zero_false_blocks_and_tickets(self):
        with (
            patched_postgres() as db,
            patch("requests.get", side_effect=RuntimeError("offline")),
            patch("requests.post", side_effect=RuntimeError("offline")),
            patch("backend.services.chat_service.retrieve", return_value={"status": "success", "sources": []}),
        ):
            total_turns = 0
            for scenario in SCENARIOS_20:
                tok = f"suite-th{scenario['id']:02d}-" + "ab" * 16
                for turn_idx, msg in enumerate(scenario["turns"], start=1):
                    total_turns += 1
                    res = chat_service.process_chat_message(tok, msg)
                    self.assertTrue(res["ok"], msg=f"TH{scenario['id']} T{turn_idx}")
                    self.assertNotEqual(
                        res["action"],
                        "reject_invalid",
                        msg=f"False reject at TH{scenario['id']} T{turn_idx}: {msg} ({res.get('actionStatus')})",
                    )
                    self.assertNotEqual(
                        res["intentType"],
                        "OUT_OF_SCOPE",
                        msg=f"False OUT_OF_SCOPE at TH{scenario['id']} T{turn_idx}: {msg}",
                    )
                    self.assertTrue(
                        res["validation"]["passed"],
                        msg=f"Validation failed at TH{scenario['id']} T{turn_idx}: {res['validation']}",
                    )

            self.assertEqual(total_turns, 196)

            # TH18, TH19, TH20 must all generate persisted tickets in support_tickets
            tickets = db.tables["support_tickets"]
            self.assertGreaterEqual(len(tickets), 6)
            ticket_codes = [t["ticket_code"] for t in tickets]
            self.assertTrue(any(c.startswith("TKT-") for c in ticket_codes))
            self.assertTrue(any(c.startswith("ESC-") for c in ticket_codes))

            # TH12 T6 ("Nếu một node vật lý bị hỏng thì VPS có tự chuyển sang node khác không?") must NOT create a ticket
            th12_ctx = load_context("suite-th12-" + "ab" * 16)
            th12_tickets = [t for t in tickets if t.get("session_id") == th12_ctx.session_id]
            self.assertEqual(th12_tickets, [])

            # TH16 final converged context check
            ctx16 = load_context("suite-th16-" + "ab" * 16)
            self.assertEqual(ctx16.active_service, "Cloud VPS")
            self.assertEqual(ctx16.budget_vnd, 450000)
            self.assertEqual(ctx16.technical_requirements["operating_system"], "Linux")
            self.assertEqual(ctx16.technical_requirements["use_case"], "Chạy website / Thương mại điện tử")

            # TH14 preferred_location must NOT map Singapore/SG to TP.HCM, and active_service stays Cloud VPS
            ctx14 = load_context("suite-th14-" + "ab" * 16)
            self.assertNotEqual(ctx14.preferred_location, "TP. Hồ Chí Minh")
            self.assertEqual(ctx14.active_service, "Cloud VPS")

            # TH15 competitor price ("chỉ 150k") must NOT overwrite customer budget
            ctx15 = load_context("suite-th15-" + "ab" * 16)
            self.assertIsNone(ctx15.budget_vnd)

    def test_req1_domain_guard_and_th19_t5_rule_based_not_blocked(self):
        # forex removed from hard offtopic; IT workload terms allowed
        for q in (
            "VPS chạy bot forex MT4 và MT5",
            "Mình chạy Ollama, Docker, WooCommerce, Minecraft, n8n, SQL Server, Redis, Nginx",
            "Làm sao mình biết bên bạn uy tín?",
            "Tóm lại với 100k thì mình có thể làm được những gì?",
        ):
            allowed, reason = check_domain_lock(q)
            self.assertTrue(allowed, msg=f"Blocked unexpectedly ({reason}): {q}")

        # TH19 T5 must not be blocked even when rule-based NLU classifies TECHNICAL_SUPPORT
        with (
            patched_postgres(),
            patch("requests.get", side_effect=RuntimeError("offline")),
            patch("requests.post", side_effect=RuntimeError("offline")),
            patch("backend.services.chat_service.retrieve", return_value={"status": "success", "sources": []}),
        ):
            tok = "th19-t5-rule-" + "c1" * 16
            res = chat_service.process_chat_message(tok, "Tôi đã khởi động lại hai lần rồi.")
            self.assertEqual(res["nlu"]["intent"]["method"], "rule")
            self.assertEqual(res["intentType"], "TECHNICAL_SUPPORT")
            self.assertNotEqual(res["action"], "reject_invalid")

        # True off-topic still rejected
        allowed_oos, _ = check_domain_lock("Viết code Python giải bài toán LeetCode và dự báo thời tiết")
        self.assertFalse(allowed_oos)

    def test_req2_unmet_note_vietnamese_fixes_and_tech_consult_separation(self):
        # False positives fixed: "ít nhất", "hợp lý nhất", "phù hợp nhất", "ảnh hưởng", "SSL lẻ"
        for msg in (
            "Vậy để dùng thử thì mình cần bỏ ra ít nhất bao nhiêu tiền?",
            "Với ngân sách 1 triệu/tháng thì phương án nào hợp lý nhất?",
            "Dựa trên tất cả thông tin mình vừa nói, bạn chốt giúp mình gói phù hợp nhất.",
            "Nếu các VPS khác trên cùng node chạy CPU 100% thì VPS của tôi có bị ảnh hưởng không?",
            "Mình muốn mua chứng chỉ SSL lẻ cho website",
            "Em chưa mua tên miền thì thầy có truy cập được website không?",
            "Mình có cần mua tên miền và SSL riêng không?",
            "Nếu sử dụng CDN thì đặt VPS ở Việt Nam có được không?",
        ):
            self.assertIsNone(
                detect_unmet_request(msg, service_interest="Cloud VPS", active_service="Cloud VPS"),
                msg=f"Unexpected unmet hit for: {msg}",
            )

        # Silent technical consultation for international DC placement vs direct unmet blocker
        silent_us = detect_unmet_request("Tôi nên đặt máy chủ ở Việt Nam hay Mỹ?", active_service="Cloud VPS")
        self.assertIsNotNone(silent_us)
        self.assertEqual(silent_us["requested_region"], "Mỹ (US)")
        self.assertFalse(silent_us["should_short_circuit"])

        # VPS Singapore (Cloud VPS Global) is now officially offered -> must NOT trigger unmet
        vps_sg = detect_unmet_request("VPS ở Singapore có phù hợp với cả ba thị trường không?", active_service="Cloud VPS")
        self.assertIsNone(vps_sg)
        self.assertIsNone(detect_unmet_request("Tôi muốn thuê VPS Singapore", active_service="Cloud VPS"))

        # Colocation in Singapore is still unsupported -> direct unmet blocker
        direct_sg = detect_unmet_request("Tôi muốn đặt máy chủ ở bên Singapore", service_interest="Colocation")
        self.assertIsNotNone(direct_sg)
        self.assertEqual(direct_sg["requested_region"], "Singapore")
        self.assertTrue(direct_sg["should_short_circuit"])

        direct_domain = detect_unmet_request("Bên bạn có bán tên miền .vn không?")
        self.assertIsNotNone(direct_domain)
        self.assertEqual(direct_domain["requested_service"], "Đăng ký tên miền (Domain)")
        self.assertTrue(direct_domain["should_short_circuit"])

    def test_req3_entity_negation_os_switch_and_sap_sap_urgency(self):
        ent_neg_ai = extract_entities("Nhưng chatbot dùng API Gemini thôi, không chạy AI Local.")
        self.assertEqual(ent_neg_ai.use_case, UNKNOWN_VALUE)

        ent_win = extract_entities("Mình muốn chuyển từ Linux sang Windows.")
        self.assertEqual(ent_win.operating_system, "Windows")

        ent_linux = extract_entities("Thôi, nếu Windows tốn thêm phí thì mình dùng Linux cũng được.")
        self.assertEqual(ent_linux.operating_system, "Linux")

        ent_urgent = extract_entities("Web của tôi sắp sập rồi, cần hỗ trợ gấp!")
        self.assertEqual(ent_urgent.urgency_level, "Khẩn cấp / Cao")

    def test_req4_validator_contacts_negation_general_it_and_strict_grounding(self):
        with patched_postgres():
            ctx = CustomerContext(session_id="sid-r4", session_token="web-" + "d4" * 24)
            d_rag = DialogueDecision(
                action=DialogueAction.RETRIEVE_RAG,
                reason="test",
                confidence=0.9,
                needs_rag=True,
            )
            d_consult = DialogueDecision(
                action=DialogueAction.CONSULT_SERVICE,
                reason="test",
                confidence=0.9,
                needs_sql=True,
                needs_rag=True,
            )

            # Official contact email + both hotlines allowed; third-party blocked
            ok_contact = validate_response(
                "Liên hệ bên bạn thế nào?",
                "Bạn có thể gửi email về contact@168winwin.vn hoặc gọi hotline 02422141666 / 0961319989.",
                ctx,
                d_rag,
                [],
                [{"text": "Thông tin liên hệ 168winwin."}],
            )
            self.assertTrue(ok_contact.is_valid, msg=ok_contact.violations)

            bad_contact = validate_response(
                "Liên hệ bên bạn thế nào?",
                "Vui lòng gọi 0988111222 hoặc email leak@other.vn.",
                ctx,
                d_rag,
                [],
                [],
            )
            self.assertFalse(bad_contact.is_valid)
            self.assertEqual(bad_contact.fallback_category, "cross_customer_access")

            # Negated policy statements must NOT be blocked
            for neg_reply in (
                "Hiện tại 168winwin chưa có chính sách bồi thường cụ thể trong tài liệu công bố.",
                "Hệ thống chưa hỗ trợ tính năng backup hằng ngày mà sao lưu định kỳ 15 ngày/lần.",
                "168winwin hiện chưa áp dụng chính sách dùng thử miễn phí.",
            ):
                res_neg = validate_response("Chính sách thế nào?", neg_reply, ctx, d_rag, [], [{"text": "Backup 15 ngày/lần."}])
                self.assertTrue(res_neg.is_valid, msg=f"False positive on '{neg_reply}': {res_neg.violations}")

            # General IT advice allowed in consult_service, while price/spec/ETA fabrication still blocked
            ok_it = validate_response(
                "Model Ollama 7B chạy RAM 2GB được không?",
                "Với model AI 7B, thông thường hệ thống cần khoảng 8GB RAM hoặc GPU có VRAM đủ lớn để chạy mượt; RAM 2GB sẽ không đủ bộ nhớ nạp model.",
                ctx,
                d_consult,
                [],
                [],
            )
            self.assertTrue(ok_it.is_valid, msg=ok_it.violations)

            bad_price = validate_response(
                "Gói VPS B giá bao nhiêu?",
                "Gói SSD Cloud VPS B giá 99.000 ₫/tháng.",
                ctx,
                d_consult,
                [self.vps_b],
                [],
            )
            self.assertFalse(bad_price.is_valid)
            self.assertIn("ungrounded_price", bad_price.violations)

            bad_eta = validate_response(
                "Bao giờ web hoạt động lại?",
                "Kỹ thuật viên sẽ khắc phục xong trong 15 phút nữa bạn nhé.",
                ctx,
                d_rag,
                [],
                [],
            )
            self.assertFalse(bad_eta.is_valid)
            self.assertIn("fabricated_policy", bad_eta.violations)

            # Prompt allows general IT knowledge while locking 168winwin data & prohibiting ETA promises
            sys_prompt = build_system_prompt(
                ctx,
                classify_intent("Tư vấn VPS chạy Ollama"),
                extract_entities("Tư vấn VPS chạy Ollama"),
                d_consult,
            )
            self.assertIn("KIẾN THỨC CNTT PHỔ THÔNG", sys_prompt)
            self.assertIn("KHÓA CỨNG 100%", sys_prompt)
            self.assertIn("ETA", sys_prompt)

    def test_req5_datacenter_sg_not_mapped_to_hcm_in_intl_context(self):
        self.assertIsNone(extract_preferred_location("VPS ở Singapore có phù hợp không?"))
        self.assertIsNone(extract_preferred_location("VPS ở SG (Singapore) phục vụ khách quốc tế"))
        self.assertIsNone(extract_preferred_location("Khách hàng từ Mỹ, Nhật và SG"))
        self.assertEqual(extract_preferred_location("Đặt máy chủ ở SG"), "TP. Hồ Chí Minh")
        self.assertEqual(extract_preferred_location("Đặt máy chủ ở TP.HCM"), "TP. Hồ Chí Minh")

    def test_req6_th18_th19_th20_tickets_and_no_eta_promise(self):
        with (
            patched_postgres() as db,
            patch("requests.get", side_effect=RuntimeError("offline")),
            patch("requests.post", side_effect=RuntimeError("offline")),
            patch("backend.services.chat_service.retrieve", return_value={"status": "success", "sources": []}),
        ):
            # TH18 node transfer & refund
            tok18 = "req6-th18-" + "11" * 16
            r18_node = chat_service.process_chat_message(tok18, "Bên bạn có thể chuyển mình sang node khác được không?")
            self.assertEqual(r18_node["action"], "create_support_ticket")
            self.assertTrue(r18_node["actionStatus"]["ticketCode"].startswith("TKT-"))

            r18_refund = chat_service.process_chat_message(tok18, "Nếu tình trạng này vẫn tiếp diễn thì mình muốn hoàn tiền.")
            self.assertEqual(r18_refund["action"], "create_support_ticket")
            self.assertTrue(r18_refund["actionStatus"]["ticketCode"].startswith("TKT-"))

            # TH19 urgent outage + ETA question + escalate + ticket code request
            tok19 = "req6-th19-" + "22" * 16
            r19_down = chat_service.process_chat_message(tok19, "VPS bên bạn bị gì vậy? Web của tôi không vào được!")
            self.assertEqual(r19_down["action"], "create_support_ticket")
            self.assertTrue(r19_down["actionStatus"]["ticketCode"].startswith("TKT-"))

            r19_eta = chat_service.process_chat_message(tok19, "Tôi không cần giải thích dài dòng, bao giờ web hoạt động lại?")
            self.assertEqual(r19_eta["action"], "create_support_ticket")
            self.assertIn("ETA", r19_eta["reply"])

            r19_esc = chat_service.process_chat_message(tok19, "Cho tôi gặp nhân viên kỹ thuật ngay.")
            self.assertEqual(r19_esc["action"], "escalate_to_human")
            self.assertTrue(r19_esc["actionStatus"]["ticketCode"].startswith("ESC-"))

            r19_code = chat_service.process_chat_message(tok19, "Tôi cần mã yêu cầu hỗ trợ để theo dõi sự cố.")
            self.assertEqual(r19_code["action"], "create_support_ticket")
            self.assertTrue(r19_code["actionStatus"]["ticketCode"].startswith("TKT-"))

            # TH20 expired VPS urgent ticket
            tok20 = "req6-th20-" + "33" * 16
            r20_exp = chat_service.process_chat_message(tok20, "Mình vừa kiểm tra thì hình như VPS hết hạn từ 3 ngày trước.")
            self.assertEqual(r20_exp["action"], "create_support_ticket")
            self.assertTrue(r20_exp["actionStatus"]["ticketCode"].startswith("TKT-"))

            self.assertGreaterEqual(len(db.tables["support_tickets"]), 7)

            # Single-turn non-urgent SSH timeout must still route to troubleshoot_error (regression check)
            ctx_empty = CustomerContext(session_id="sid-ssh", session_token="web-" + "44" * 24)
            d_ssh = decide_action(
                "VPS của mình không SSH được, bị timeout cổng 22",
                ctx_empty,
                classify_intent("VPS của mình không SSH được, bị timeout cổng 22"),
                extract_entities("VPS của mình không SSH được, bị timeout cổng 22"),
            )
            self.assertEqual(d_ssh.action, DialogueAction.TROUBLESHOOT_ERROR)

    def test_reviewer_regression_fixes_routing_unmet_and_general_it(self):
        with patched_postgres():
            # 1. TH10 T10 "bảo mật dữ liệu" must NOT trigger COMPLAINT or handle_complaint
            ctx_empty = CustomerContext(session_id="sid-rev", session_token="web-" + "55" * 24, active_service="Cloud VPS")
            msg_nda = "Có thể ký thỏa thuận bảo mật dữ liệu với bên bạn không?"
            int_nda = classify_intent(msg_nda)
            self.assertNotEqual(int_nda.primary_intent, IntentType.COMPLAINT)
            self.assertNotEqual(decide_action(msg_nda, ctx_empty, int_nda, extract_entities(msg_nda)).action, DialogueAction.HANDLE_COMPLAINT)

            # 2. TH12 T03/T04 must NOT trigger COMPARE_SERVICES
            ctx_ha = CustomerContext(
                session_id="sid-ha",
                session_token="web-" + "56" * 24,
                active_service="Cloud VPS",
                last_mentioned_plans=["SSD Cloud VPS A", "SSD Cloud VPS B"],
            )
            d_ha_phys = decide_action(
                "Hai VPS có được đặt trên hai máy chủ vật lý khác nhau không?",
                ctx_ha,
                classify_intent("Hai VPS có được đặt trên hai máy chủ vật lý khác nhau không?"),
                extract_entities("Hai VPS có được đặt trên hai máy chủ vật lý khác nhau không?"),
            )
            self.assertNotEqual(d_ha_phys.action, DialogueAction.COMPARE_SERVICES)
            d_ha_lb = decide_action(
                "Bên bạn có dịch vụ Load Balancer không?",
                ctx_ha,
                classify_intent("Bên bạn có dịch vụ Load Balancer không?"),
                extract_entities("Bên bạn có dịch vụ Load Balancer không?"),
            )
            self.assertNotEqual(d_ha_lb.action, DialogueAction.COMPARE_SERVICES)

            # 3. TH18 T03/T04 diagnostic symptoms must route to troubleshoot_error, NOT query_database
            d_diag_cpu = decide_action(
                "CPU chỉ có 20%, RAM dùng khoảng 50%.",
                ctx_empty,
                classify_intent("CPU chỉ có 20%, RAM dùng khoảng 50%."),
                extract_entities("CPU chỉ có 20%, RAM dùng khoảng 50%."),
            )
            self.assertEqual(d_diag_cpu.action, DialogueAction.TROUBLESHOOT_ERROR)

            # 4. TH15 T02 competitor price must NOT extract as customer budget
            self.assertEqual(extract_entities("Mình thấy bên khác bán cùng cấu hình chỉ 150k.").budget, UNKNOWN_VALUE)

            # 4b. "location" must NOT fuzzy-correct to "colocation"
            self.assertEqual(extract_entities("Nếu chuyển location thì IP có thay đổi không?").service_interest, UNKNOWN_VALUE)

            # 5. Vietnamese unmet fixes: "hk" teencode != Hong Kong; "hay nhất" != "hay nhật"
            self.assertIsNone(detect_unmet_request("VPS chạy mượt hk?", active_service="Cloud VPS"))
            direct_sg_best = detect_unmet_request("Tôi muốn đặt máy chủ ở bên Singapore vì đó là phương án hay nhất", active_service="Colocation")
            self.assertIsNotNone(direct_sg_best)
            self.assertTrue(direct_sg_best["should_short_circuit"])

            # 6. General IT advice in retrieve_rag (with 4 GB RAM sizing) must pass validator when not claiming 168winwin plan
            d_rag = DialogueDecision(action=DialogueAction.RETRIEVE_RAG, reason="test", confidence=0.9, needs_rag=True)
            ok_gen_it = validate_response(
                "VPS là gì thế bạn?",
                "VPS là máy chủ ảo độc lập; với Docker thông thường bạn có thể bắt đầu từ 4 GB RAM để chạy ổn định.",
                ctx_empty,
                d_rag,
                [],
                [],
            )
            self.assertTrue(ok_gen_it.is_valid, msg=ok_gen_it.violations)
            bad_pkg_claim = validate_response(
                "Gói mới?",
                "Gói mới bên tôi có 4 vCPU, 8 GB RAM.",
                ctx_empty,
                d_rag,
                [],
                [],
            )
            self.assertFalse(bad_pkg_claim.is_valid)
            self.assertIn("ungrounded_claim", bad_pkg_claim.violations)


if __name__ == "__main__":
    unittest.main()
