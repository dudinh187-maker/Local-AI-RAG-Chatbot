from __future__ import annotations

import json
import os
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import backend.main as backend_main
import backend.services.chat_service as chat_service
from backend.core.context_manager import (
    CustomerContext,
    extract_all_services,
    maybe_summarize_history,
    resolve_references,
)
from backend.core.dialogue_manager import DialogueAction, decide_action
from backend.core.fast_cache import _OLLAMA_QUEUE_TIMEOUT
from backend.nlp import UNKNOWN_VALUE, IntentType, classify_intent, extract_entities
from backend.nlp.intent_classifier import _llm_classify_intent
from backend.rag.embedding import create_embedding, create_embeddings_batch
from backend.services.unmet_note_service import detect_unmet_request
from backend.tests import LocalASGITestClient, load_seed_service_plans, patched_postgres


class TestPriority1AndPriority2Regressions(unittest.TestCase):
    def setUp(self):
        chat_service._ollama_cache["ts"] = 0.0
        chat_service._ollama_cache["lastCheckedAt"] = None
        chat_service.CHAT_RESPONSE_CACHE.clear()

    # ------------------------------------------------------------------
    # Priority 1: GPU, Latency, Queue Timeout, Async Summary, SSE Stream
    # ------------------------------------------------------------------
    def test_p1_embedding_defaults_to_cpu_num_gpu_0_and_supports_env_override(self):
        captured: list[dict] = []

        def fake_post(url, *args, **kwargs):
            captured.append(kwargs.get("json") or {})
            resp = MagicMock(status_code=200)
            resp.raise_for_status = lambda: None
            inp = (kwargs.get("json") or {}).get("input")
            if isinstance(inp, list):
                resp.json = lambda: {"embeddings": [[0.01] * 1024 for _ in inp]}
            else:
                resp.json = lambda: {"embeddings": [[0.01] * 1024]}
            return resp

        with patch.dict(os.environ, {}, clear=False), patch("requests.post", side_effect=fake_post):
            os.environ.pop("EMBEDDING_NUM_GPU", None)
            vec = create_embedding("Cloud VPS 168winwin")
            self.assertEqual(len(vec), 1024)
            self.assertEqual(captured[-1]["options"]["num_gpu"], 0)

            batch = create_embeddings_batch(["a", "b"])
            self.assertEqual(len(batch), 2)
            self.assertEqual(captured[-1]["options"]["num_gpu"], 0)

        with patch.dict(os.environ, {"EMBEDDING_NUM_GPU": "-1"}, clear=False), patch(
            "requests.post", side_effect=fake_post
        ):
            create_embedding("Cloud Server high VRAM")
            self.assertEqual(captured[-1]["options"]["num_gpu"], -1)

    def test_p1_ollama_queue_timeout_default_is_sensible_for_real_users(self):
        self.assertGreaterEqual(_OLLAMA_QUEUE_TIMEOUT, 10.0)

    def test_p1_llm_classify_intent_uses_compact_num_ctx(self):
        captured: list[dict] = []

        def fake_post(url, *args, **kwargs):
            captured.append(kwargs.get("json") or {})
            resp = MagicMock(status_code=200)
            resp.raise_for_status = lambda: None
            resp.json = lambda: {"message": {"content": '{"intent": "CONSULTATION"}'}}
            return resp

        with patch.dict(os.environ, {}, clear=False), patch("requests.post", side_effect=fake_post):
            os.environ.pop("OLLAMA_NLU_NUM_CTX", None)
            res = _llm_classify_intent("tư vấn giúp mình gói phù hợp")
            self.assertEqual(res, IntentType.CONSULTATION)
            self.assertEqual(len(captured), 1)
            self.assertEqual(captured[0]["options"]["num_ctx"], 1024)

    def test_p1_async_llm_summarization_off_critical_path(self):
        bg_done = threading.Event()
        captured_ctx_num: list[int] = []

        def slow_fake_post(url, *args, **kwargs):
            payload = kwargs.get("json") or {}
            captured_ctx_num.append(payload.get("options", {}).get("num_ctx", 0))
            time.sleep(0.05)
            bg_done.set()
            resp = MagicMock(status_code=200)
            resp.raise_for_status = lambda: None
            resp.json = lambda: {"message": {"content": "- Khách cần Cloud VPS chạy web."}}
            return resp

        with patched_postgres(), patch("requests.post", side_effect=slow_fake_post), patch("requests.get"):
            msgs = [
                {"message_id": i, "role": "user" if i % 2 else "assistant", "content": f"Lượt {i} về Cloud VPS " + "x" * 60}
                for i in range(1, 13)
            ]
            ctx = CustomerContext(
                session_id="sid-async-sum",
                session_token="web-" + "1a" * 24,
                active_service="Cloud VPS",
                recent_messages=msgs,
                total_message_count=len(msgs),
            )
            t0 = time.perf_counter()
            out_ctx = maybe_summarize_history(ctx, use_llm=True, async_llm=True)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0

            # Critical path finishes immediately with extractive summary without waiting for slow Ollama call
            self.assertTrue(out_ctx.summary_applied)
            self.assertTrue(bool(out_ctx.history_summary))
            self.assertLess(elapsed_ms, 45.0)
            self.assertIsNotNone(out_ctx.pending_summary_job)

            # 1A: dispatch post-response summary queue strictly after response critical path
            from backend.core.context_manager import DEFAULT_CONTEXT_MANAGER

            DEFAULT_CONTEXT_MANAGER.dispatch_post_response_summary(out_ctx, can_use_llm=True)

            # Background queue worker completes and uses compact num_ctx=1024
            self.assertTrue(bg_done.wait(timeout=2.0))
            self.assertEqual(captured_ctx_num[0], 1024)

    def test_p1_sse_chat_stream_endpoint_and_backward_compat_chat(self):
        def fake_get(url, *args, **kwargs):
            resp = MagicMock(status_code=200)
            resp.raise_for_status = lambda: None
            if "/api/tags" in url:
                resp.json = lambda: {"models": [{"name": "qwen2.5:3b"}, {"name": "bge-m3:latest"}]}
            else:
                resp.json = lambda: {}
            return resp

        def fake_post(url, *args, **kwargs):
            payload = kwargs.get("json") or {}
            resp = MagicMock(status_code=200)
            resp.raise_for_status = lambda: None
            if "/api/embed" in url:
                resp.json = lambda: {"embeddings": [[0.01] * 1024]}
            elif "/api/chat" in url:
                if payload.get("stream"):
                    lines = [
                        json.dumps({"message": {"content": "Bạn có thể chọn "}, "done": False}),
                        json.dumps({"message": {"content": "SSD Cloud VPS B (180.000 ₫/tháng)."}, "done": False}),
                        json.dumps({"message": {"content": ""}, "done": True}),
                    ]
                    resp.iter_lines = lambda decode_unicode=True: iter(lines)
                else:
                    resp.json = lambda: {
                        "message": {"content": "Bạn có thể chọn SSD Cloud VPS B (180.000 ₫/tháng)."}
                    }
            else:
                resp.json = lambda: {}
            return resp

        with patched_postgres(), patch("requests.get", side_effect=fake_get), patch(
            "requests.post", side_effect=fake_post
        ):
            client = LocalASGITestClient(backend_main.app)

            # Empty message -> HTTP 400
            bad_resp = client.post("/api/chat/stream", json={"message": "   "})
            self.assertEqual(bad_resp.status_code, 400)

            # SSE stream emits token events + done event (ASGI receive waits for response completion, like uvicorn)
            import asyncio

            async def _call_stream_asgi(msg_text: str):
                raw_req = json.dumps({"message": msg_text}, ensure_ascii=False).encode("utf-8")
                scope = {
                    "type": "http",
                    "asgi": {"version": "3.0", "spec_version": "2.3"},
                    "http_version": "1.1",
                    "method": "POST",
                    "scheme": "http",
                    "path": "/api/chat/stream",
                    "raw_path": b"/api/chat/stream",
                    "query_string": b"",
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"content-length", str(len(raw_req)).encode("latin-1")),
                    ],
                    "client": ("127.0.0.1", 50000),
                    "server": ("testserver", 80),
                }
                sent_body = False
                done_ev = asyncio.Event()
                status_code = 500
                resp_headers: dict[str, str] = {}
                chunks: list[bytes] = []

                async def receive():
                    nonlocal sent_body
                    if not sent_body:
                        sent_body = True
                        return {"type": "http.request", "body": raw_req, "more_body": False}
                    await done_ev.wait()
                    return {"type": "http.disconnect"}

                async def send(message):
                    nonlocal status_code
                    if message["type"] == "http.response.start":
                        status_code = message["status"]
                        for k_b, v_b in message.get("headers", []):
                            resp_headers[k_b.decode("latin-1").lower()] = v_b.decode("latin-1")
                    elif message["type"] == "http.response.body":
                        chunks.append(message.get("body", b""))
                        if not message.get("more_body", False):
                            done_ev.set()

                await backend_main.app(scope, receive, send)
                return status_code, resp_headers, b"".join(chunks).decode("utf-8")

            s_code, s_headers, raw_sse = asyncio.run(
                _call_stream_asgi("Tư vấn Cloud VPS chạy website bán hàng ngân sách 200k")
            )
            self.assertEqual(s_code, 200)
            self.assertIn("text/event-stream", s_headers.get("content-type", ""))
            self.assertIn("set-cookie", s_headers)
            # V6-T06 holds back raw tokens on high-risk CONSULT_SERVICE with sql_plans
            # so unvalidated prices cannot flash-leak before validation completes.
            self.assertIn("event: done", raw_sse)
            self.assertIn("SSD Cloud VPS B", raw_sse)

            # POST /api/chat remains 100% backward-compatible
            normal_resp = client.post(
                "/api/chat",
                json={"message": "Tư vấn Cloud VPS chạy website bán hàng ngân sách 200k"},
            )
            self.assertEqual(normal_resp.status_code, 200)
            data = normal_resp.json()
            self.assertTrue(data["ok"])
            self.assertIn("SSD Cloud VPS B", data["reply"])

    # ------------------------------------------------------------------
    # Priority 2: Entity, Intent, Unmet GPU, Reference Leak, Clarify
    # ------------------------------------------------------------------
    def test_p2_entity_extractor_gpu_regex_colocation_and_cloud_gpu(self):
        ent_gpu = extract_entities("cho thuê gpu chạy ai được ko")
        self.assertEqual(ent_gpu.hardware_requirements.gpu, "GPU")
        self.assertNotIn("CHAY", ent_gpu.hardware_requirements.gpu)
        self.assertEqual(ent_gpu.service_interest, "Cloud GPU")

        ent_rtx = extract_entities("cần thuê vps gpu rtx 4090")
        self.assertEqual(ent_rtx.hardware_requirements.gpu, "RTX 4090")
        self.assertEqual(ent_rtx.service_interest, "Cloud GPU")

        ent_colo1 = extract_entities("mình muốn lắp đặt máy chủ tại datacenter bên bạn")
        self.assertEqual(ent_colo1.service_interest, "Colocation")
        self.assertIn("Colocation", extract_all_services("mình muốn lắp đặt máy chủ tại datacenter bên bạn"))

        ent_colo2 = extract_entities("mình thấy bên mình có cả dịch vụ lắp đặt sever")
        self.assertEqual(ent_colo2.service_interest, "Colocation")
        self.assertIn("Colocation", extract_all_services("mình thấy bên mình có cả dịch vụ lắp đặt sever"))

    def test_p2_intent_classifier_all_fixed_cases(self):
        # 1. Datacenter Colocation request must NOT be overridden by PERFORMANCE_SECURITY_STABILITY
        r_dc = classify_intent("mình muốn lắp đặt máy chủ tại datacenter bên bạn")
        self.assertNotEqual(r_dc.primary_intent, IntentType.PERFORMANCE_SECURITY_STABILITY)
        self.assertIn(r_dc.primary_intent, (IntentType.CONSULTATION, IntentType.SERVICE_REGISTRATION))

        # 2. "lắp đặt sever" -> SERVICE_DISCOVERY, and LLM OUT_OF_SCOPE must NOT override _IT_DOMAIN_CUE
        r_sev = classify_intent("mình thấy bên mình có cả dịch vụ lắp đặt sever")
        self.assertEqual(r_sev.primary_intent, IntentType.SERVICE_DISCOVERY)
        with patch("backend.nlp.intent_classifier._llm_classify_intent", return_value=IntentType.OUT_OF_SCOPE):
            r_guard = classify_intent("bên mình có hỗ trợ sever riêng lẻ không ạ", use_llm=True)
            self.assertNotEqual(r_guard.primary_intent, IntentType.OUT_OF_SCOPE)

        # 3. Conceptual IT follow-up with active_service (both with and without history) must NOT be forced into CONSULTATION
        r_concept = classify_intent(
            "Nếu mình tắt máy tính ở nhà thì cái VPS đấy có tắt theo không?",
            active_service="Cloud VPS",
        )
        self.assertEqual(r_concept.primary_intent, IntentType.SERVICE_DISCOVERY)

        r_concept_hist = classify_intent(
            "Nếu mình tắt máy tính ở nhà thì cái VPS đấy có tắt theo không?",
            history=[
                {"role": "user", "content": "tư vấn giúp mình gói VPS chạy web"},
                {"role": "assistant", "content": "Bạn muốn chạy website quy mô thế nào?"},
            ],
            active_service="Cloud VPS",
        )
        self.assertEqual(r_concept_hist.primary_intent, IntentType.SERVICE_DISCOVERY)

        # 4. Pricing inquiry with SSD + budget must prioritize PRICING_INQUIRY over SPEC_INQUIRY
        r_price = classify_intent("Có những gói VPS SSD giá rẻ nào dưới 500k/tháng?")
        self.assertEqual(r_price.primary_intent, IntentType.PRICING_INQUIRY)

        # 5. Rule coverage >= 0.55 to avoid unnecessary Ollama NLU call
        r_slow = classify_intent("web chậm quá, kiểm tra giúp mình với")
        self.assertEqual(r_slow.primary_intent, IntentType.TECHNICAL_SUPPORT)
        self.assertGreaterEqual(r_slow.confidence, 0.55)

        r_tool = classify_intent("vps nào chạy được tool facebook ko")
        self.assertEqual(r_tool.primary_intent, IntentType.CONSULTATION)
        self.assertGreaterEqual(r_tool.confidence, 0.55)

    def test_p2_unmet_cloud_gpu_detected_and_not_pitched_non_gpu_vps(self):
        # 168winwin now officially offers Cloud GPU / GPU Server, VPS Singapore (VPS Global), and CDN
        for q in (
            "tôi cần tư vấn cloud gpu",
            "cho thuê gpu chạy ai được ko",
            "bên bạn có gói vps gpu không?",
            "tôi muốn thuê gpu server",
            "tôi muốn thuê vps singapore",
            "báo giá cloud vps global singapore",
            "bên bạn có dịch vụ cdn không?",
            "tôi muốn thuê cdn cho website",
        ):
            with self.subTest(q=q):
                self.assertIsNone(detect_unmet_request(q))

        # Still-unsupported services remain blocked with unmet-service-note
        for q, expected_svc in (
            ("bên bạn có bán shared hosting giá rẻ không?", "Shared Hosting / cPanel Hosting"),
            ("bên bạn có dịch vụ managed kubernetes không?", "Managed Kubernetes / Cloudflare Enterprise"),
            ("bên bạn có bán tên miền .vn không?", "Đăng ký tên miền (Domain)"),
        ):
            with self.subTest(unsupported=q):
                info = detect_unmet_request(q)
                self.assertIsNotNone(info)
                self.assertEqual(info["requested_service"], expected_svc)
                self.assertTrue(info["should_short_circuit"])

        # Cloud GPU inquiry must NOT short-circuit to unmet-service-note and must NOT pitch non-GPU VPS/Cloud Server
        with patched_postgres(), patch("requests.get", side_effect=RuntimeError("offline")), patch(
            "requests.post", side_effect=RuntimeError("offline")
        ):
            res = chat_service.process_chat_message("web-" + "2b" * 24, "tôi cần tư vấn cloud gpu")
            self.assertNotEqual(res["retrievalMode"], "unmet-service-note")
            self.assertNotIn("SSD Cloud VPS A", res["reply"])
            self.assertNotIn("SSD Cloud Server A", res["reply"])

        # Verify 5 raw RAG docs have unified 168winwin brand and promotion consistency with service_plans.csv
        raw_dir = Path(__file__).resolve().parents[2] / "02_Data" / "raw"
        expected_docs = (
            "gcn_kien_thuc_dich_vu_bo_sung_rag.md",
            "gcn_kien_thuc_vps_email_rag.md",
            "promotion.md",
            "sla.md",
            "t_i_li_u_chu_n_h_a_rag_d_ch_v_cloud_gcn.md",
        )
        for fname in expected_docs:
            content = (raw_dir / fname).read_text(encoding="utf-8")
            self.assertNotRegex(content, r"(?i)\bgcn\b|toàn cầu", msg=f"Legacy GCN brand found in {fname}")

        promo_md = (raw_dir / "promotion.md").read_text(encoding="utf-8")
        self.assertIn("168winwin", promo_md)
        self.assertIn("2GB RAM", promo_md)
        self.assertIn("0.5GB RAM", promo_md)
        self.assertIn("1GB RAM", promo_md)
        self.assertIn("miễn phí chứng chỉ SSL", promo_md)

        plans = load_seed_service_plans()
        by_code = {p["plan_code"]: p for p in plans}
        self.assertIn("2GB RAM", by_code["CS_A"]["promotion"])
        self.assertIn("1 tháng", by_code["CS_A"]["promotion"])
        self.assertIn("3 tháng", by_code["CS_A"]["promotion"])
        self.assertNotIn("30%", by_code["CS_A"]["promotion"])
        self.assertNotIn("18 tháng", by_code["CS_A"]["promotion"])
        self.assertIn("0.5GB RAM", by_code["VPS_A"]["promotion"])
        self.assertIn("15%", by_code["VPS_A"]["promotion"])
        self.assertIn("1GB RAM", by_code["VPS_C"]["promotion"])
        self.assertIn("Miễn phí SSL", by_code["EMAIL_MINI"]["promotion"])
        self.assertIn(".com/.net", by_code["EMAIL_MINI"]["promotion"])
        self.assertIn("Miễn phí phí khởi tạo", by_code["COLO_1U_STANDARD"]["promotion"])

    def test_p2_new_services_rag_routing_sql_isolation_and_promo_validator(self):
        from backend.core.response_validator import validate_response
        from backend.services.sql_service import try_query_service_plans_sql

        # 1. Entity extraction & unmet allow-list for Vietnamese "máy chủ ảo Singapore", "VPS Global", "CDN"
        self.assertIsNone(detect_unmet_request("tôi muốn thuê máy chủ ảo singapore"))
        self.assertEqual(extract_entities("báo giá vps singapore").service_interest, "Cloud VPS Global")
        self.assertEqual(extract_entities("báo giá cdn").service_interest, "CDN")
        self.assertEqual(extract_entities("bên bạn có cdn không?").service_interest, "CDN")
        # TH14 compatibility: CDN + VPS keeps Cloud VPS as primary service_interest
        self.assertEqual(
            extract_entities("Nếu sử dụng CDN thì đặt VPS ở Việt Nam có được không?").service_interest,
            "Cloud VPS",
        )

        # 2. SQL isolation & RAG routing for Cloud GPU, VPS Singapore/Global, CDN
        with patched_postgres():
            for q in (
                "Báo giá Cloud GPU?",
                "Bảng giá Cloud VPS Global Singapore?",
                "Báo giá VPS Singapore?",
                "Cloud GPU giá dưới 10 triệu",
                "Thuê VPS Singapore dưới 500k",
                "Cloud GPU 6 cores",
                "VPS Global 4GB RAM",
                "Thuê CDN dưới 500k",
            ):
                with self.subTest(rag_only_query=q):
                    sql_res = try_query_service_plans_sql(q)
                    self.assertFalse(sql_res.get("matched"), msg=f"SQL leaked plans for RAG-only query: {q}")

                    ctx = CustomerContext(session_id="sid-rag-only", session_token="web-" + "7a" * 24)
                    dec = decide_action(q, ctx, classify_intent(q), extract_entities(q))
                    self.assertTrue(dec.needs_rag, msg=f"needs_rag must be True for RAG-only query: {q}")
                    fb_plans, _ = chat_service._fallback_sql_plans_for_decision(dec, ctx)
                    self.assertEqual(fb_plans, [], msg=f"Fallback SQL leaked plans for: {q}")

            # 3. Response validator accepts truthful Email domain gift & 3-7 day trial range, still blocks fabrications
            raw_dir = Path(__file__).resolve().parents[2] / "02_Data" / "raw"
            promo_md = (raw_dir / "promotion.md").read_text(encoding="utf-8")
            cloud_md = (raw_dir / "t_i_li_u_chu_n_h_a_rag_d_ch_v_cloud_gcn.md").read_text(encoding="utf-8")

            ctx_val = CustomerContext(session_id="sid-val", session_token="web-" + "8b" * 24)
            dec_val = decide_action("giá email server mini", ctx_val, classify_intent("giá email server mini"), extract_entities("giá email server mini"))
            email_plans = [p for p in load_seed_service_plans() if p["service_category"] == "EMAIL_SERVER"]
            vps_plans = [p for p in load_seed_service_plans() if p["service_category"] == "CLOUD_VPS"]

            v_email = validate_response(
                "giá email server mini",
                "Gói Email Server Mini có giá 320.000 ₫/tháng (80GB SSD). Khi đăng ký từ 12 tháng sẽ được miễn phí SSL và tặng tên miền .com/.net.",
                ctx_val,
                dec_val,
                sql_plans=email_plans,
                rag_sources=[],
            )
            self.assertTrue(v_email.is_valid, msg=f"Unexpected violations: {v_email.violations}")

            # Fabricated domain gift on Cloud VPS (not in VPS promotion) must still be caught
            v_vps_fake = validate_response(
                "giá cloud vps a",
                "Gói SSD Cloud VPS A giá 86.000 ₫/tháng và được tặng tên miền .com.",
                ctx_val,
                dec_val,
                sql_plans=vps_plans,
                rag_sources=[],
            )
            self.assertFalse(v_vps_fake.is_valid)
            self.assertIn("fabricated_policy", v_vps_fake.violations)

            # Trial within 3-7 days from promotion.md is valid; 14 days is fabricated
            v_trial_ok = validate_response(
                "cloud server có dùng thử không",
                "168winwin hỗ trợ dùng thử 7 ngày cho khách hàng doanh nghiệp đăng ký Cloud Server.",
                ctx_val,
                dec_val,
                sql_plans=[],
                rag_sources=[{"text": promo_md}],
            )
            self.assertTrue(v_trial_ok.is_valid, msg=f"Unexpected violations: {v_trial_ok.violations}")

            v_trial_fake = validate_response(
                "cloud server có dùng thử không",
                "168winwin hỗ trợ dùng thử 14 ngày cho khách hàng doanh nghiệp.",
                ctx_val,
                dec_val,
                sql_plans=[],
                rag_sources=[{"text": promo_md}],
            )
            self.assertFalse(v_trial_fake.is_valid)
            self.assertIn("fabricated_policy", v_trial_fake.violations)

            # VPS Global & Cloud GPU prices grounded in RAG chunk pass validator
            v_rag_prices = validate_response(
                "báo giá vps global và cloud gpu",
                "Gói VPS Global A có giá 185.000 đ/tháng và gói CLOUD GPU A giá 3.298.000 đ/tháng.",
                ctx_val,
                dec_val,
                sql_plans=[],
                rag_sources=[{"text": cloud_md}],
            )
            self.assertTrue(v_rag_prices.is_valid, msg=f"Unexpected violations: {v_rag_prices.violations}")

    def test_p2_catalog_overview_exempt_from_active_service_leak(self):
        ctx = CustomerContext(
            session_id="sid-cat-exempt",
            session_token="web-" + "3c" * 24,
            active_service="Cloud VPS",
            last_mentioned_plans=["SSD Cloud VPS A", "SSD Cloud VPS B"],
        )
        q = "bên mình có những dịch vụ gì"
        eff = resolve_references(q, ctx, classify_intent(q, active_service="Cloud VPS"))
        self.assertEqual(eff, q)
        self.assertNotIn("Cloud VPS", eff)
        self.assertNotIn("SSD Cloud VPS A", eff)

        # Multi-turn end-to-end: after discussing Cloud VPS with 200k budget, asking "bên mình có những dịch vụ gì"
        # must return all 4 service categories instead of leaking Cloud VPS / 200k filter.
        with patched_postgres(), patch("requests.get", side_effect=RuntimeError("offline")), patch(
            "requests.post", side_effect=RuntimeError("offline")
        ):
            tok = "web-" + "5e" * 24
            chat_service.process_chat_message(tok, "tư vấn Cloud VPS chạy web bán hàng ngân sách 200k")
            res2 = chat_service.process_chat_message(tok, "bên mình có những dịch vụ gì")
            self.assertIn("Cloud Server", res2["reply"])
            self.assertIn("Cloud VPS", res2["reply"])
            self.assertIn("Email Server", res2["reply"])
            self.assertIn("Colocation", res2["reply"])

    def test_p2_vague_service_only_consultation_asks_clarifying_questions(self):
        with patched_postgres():
            ctx = CustomerContext(session_id="sid-vague-vps", session_token="web-" + "4d" * 24)
            q_vague = "tôi cần tư vấn vps"
            d_vague = decide_action(q_vague, ctx, classify_intent(q_vague), extract_entities(q_vague))
            self.assertEqual(d_vague.action, DialogueAction.ASK_MORE_INFO)
            self.assertTrue(len(d_vague.missing_slots) >= 1)

            q_detailed = "tôi cần tư vấn vps chạy web bán hàng ngân sách 300k"
            d_detailed = decide_action(
                q_detailed, ctx, classify_intent(q_detailed), extract_entities(q_detailed)
            )
            self.assertEqual(d_detailed.action, DialogueAction.CONSULT_SERVICE)

        # Multi-turn end-to-end: after a greeting ("Xin chào"), "tôi cần tư vấn vps" must still ask clarifying questions
        with patched_postgres(), patch("requests.get", side_effect=RuntimeError("offline")), patch(
            "requests.post", side_effect=RuntimeError("offline")
        ):
            tok = "web-" + "6f" * 24
            chat_service.process_chat_message(tok, "Xin chào")
            res_vague = chat_service.process_chat_message(tok, "tôi cần tư vấn vps")
            self.assertEqual(res_vague["action"], "ask_more_info")


if __name__ == "__main__":
    unittest.main()
