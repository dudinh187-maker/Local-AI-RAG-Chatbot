from __future__ import annotations

import os
import subprocess
import sys
import time
import unittest
import uuid
from unittest.mock import MagicMock, patch

import requests

import backend.services.chat_service as chat_service
from backend.core.context_manager import (
    CustomerContext,
    _llm_summarize_narrative,
    load_context,
    maybe_summarize_history,
    resolve_pending_option_reply,
    resolve_references,
    retrieve_episodic_memories,
    update_assistant_turn_context,
    update_context_from_turn,
)
from backend.core.datacenter_info import DATACENTER_NODES, sync_datacenter_rag_document
from backend.core.dialogue_manager import DialogueAction, decide_action
from backend.core.response_generator import build_system_prompt, generate_contextual_response
from backend.database.connection import get_connection, register_pgvector, unwrap_connection
from backend.nlp import UNKNOWN_VALUE, IntentType, classify_intent, extract_entities
from backend.rag.retriever import retrieve
from backend.rag.vector_store import sync_missing_embeddings
from backend.services.rag_admin_service import ingest_rag_document
from backend.services.sql_service import try_query_service_plans_sql
from backend.services.unmet_note_service import detect_unmet_request
from backend.tests import InMemoryPostgres, live_postgres_available, load_seed_service_plans, patched_postgres


def _live_ollama_available() -> bool:
    try:
        base = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
        resp = requests.get(f"{base}/api/tags", timeout=2.0)
        if resp.status_code != 200:
            return False
        names = [m.get("name", "") for m in resp.json().get("models", [])]
        return any("qwen2.5" in n for n in names) and any("bge-m3" in n for n in names)
    except Exception:
        return False


class TestHybridNLUAnd3LayerMemory(unittest.TestCase):
    def setUp(self):
        chat_service._ollama_cache["ts"] = 0.0
        chat_service._ollama_cache["lastCheckedAt"] = None
        self.plans = load_seed_service_plans()

    def test_pending_options_disambiguates_numeric_ordinal_negative_and_location(self):
        with patched_postgres(), patch(
            "requests.get", side_effect=requests.exceptions.ConnectionError("offline unit test")
        ), patch(
            "requests.post", side_effect=requests.exceptions.ConnectionError("offline unit test")
        ):
            tok = "web-" + "a1" * 24

            # 1. Service catalog overview -> "4" -> Colocation
            r1 = chat_service.process_chat_message(tok, "bên mình có những dịch vụ nào?")
            self.assertIn(r1["action"], ("retrieve_rag", "query_database"))
            self.assertIn("Colocation", r1["reply"])

            ctx1 = load_context(tok)
            self.assertEqual(len(ctx1.pending_options), 4)
            self.assertEqual(ctx1.pending_options[3]["value"], "Colocation")

            # "4" must NOT become OUT_OF_SCOPE; must select Colocation & consult
            r2 = chat_service.process_chat_message(tok, "4")
            self.assertNotEqual(r2["intentType"], "OUT_OF_SCOPE")
            self.assertEqual(r2["contextSummary"]["activeService"], "Colocation")
            self.assertIn("Colocation", r2["reply"])

            # 2. "đặt máy chủ ở đâu?" -> includes 4 DATACENTER_NODES
            r3 = chat_service.process_chat_message(tok, "đặt máy chủ ở đâu?")
            self.assertNotEqual(r3["intentType"], "OUT_OF_SCOPE")
            self.assertNotEqual(r3["action"], "ask_more_info")
            for node in DATACENTER_NODES:
                self.assertIn(node["code"], r3["reply"])

            # 3. "ở Hà Nội" -> NOT OUT_OF_SCOPE, stores preferred_location="Hà Nội"
            r4 = chat_service.process_chat_message(tok, "ở Hà Nội")
            self.assertNotEqual(r4["intentType"], "OUT_OF_SCOPE")
            self.assertEqual(r4["contextSummary"]["preferredLocation"], "Hà Nội")
            self.assertIn("Nam Thăng Long", r4["reply"])

            # 4. "không" -> NOT OUT_OF_SCOPE, polite direct_reply
            r5 = chat_service.process_chat_message(tok, "không")
            self.assertNotEqual(r5["intentType"], "OUT_OF_SCOPE")
            self.assertEqual(r5["action"], "direct_reply")
            self.assertIn("nhắn lại", r5["reply"].lower())

            # 5. Plan list -> "gói 2" -> SSD Cloud VPS B
            tok2 = "web-" + "b2" * 24
            r_vps = chat_service.process_chat_message(tok2, "Tìm các gói Cloud VPS dưới 400k")
            self.assertEqual(r_vps["action"], "query_database")
            r_g2 = chat_service.process_chat_message(tok2, "gói 2")
            self.assertEqual(r_g2["action"], "query_database")
            self.assertIn("SSD Cloud VPS B", r_g2["reply"])
            self.assertIn("180.000", r_g2["reply"])

    def test_fast_sql_deterministic_does_not_swallow_consult_or_compare(self):
        ctx = CustomerContext(session_id="sid-fast", session_token="web-" + "c3" * 24, active_service="Cloud VPS")
        vps_b = next(p for p in self.plans if p["plan_code"] == "VPS_B")
        vps_c = next(p for p in self.plans if p["plan_code"] == "VPS_C")

        post_calls: list[dict] = []

        def fake_get(*_args, **_kwargs):
            r = MagicMock(status_code=200, json=lambda: {"models": [{"name": "qwen2.5:7b"}]})
            r.raise_for_status = lambda: None
            return r

        def fake_post(url, *args, **kwargs):
            post_calls.append({"url": url, "json": kwargs.get("json")})
            r = MagicMock(
                status_code=200,
                json=lambda: {"message": {"content": "Tư vấn gói SSD Cloud VPS B (180.000 ₫/tháng)."}},
            )
            r.raise_for_status = lambda: None
            return r

        fake_get.__module__ = "requests.api"
        fake_post.__module__ = "requests.api"

        with patched_postgres(), patch("requests.get", new=fake_get), patch("requests.post", new=fake_post):
            # 1. query_database -> fast deterministic (0 Ollama calls)
            q_msg = "Giá SSD Cloud VPS B bao nhiêu?"
            d_q = decide_action(q_msg, ctx, classify_intent(q_msg), extract_entities(q_msg))
            out_q = generate_contextual_response(
                q_msg, ctx, classify_intent(q_msg), extract_entities(q_msg), d_q, [vps_b], [], available_models=["qwen2.5:7b"]
            )
            self.assertEqual(out_q.generation_method, "deterministic")
            self.assertEqual(len(post_calls), 0)

            # 2. consult_service -> MUST call Ollama (with num_ctx=4096), NOT swallowed by FAST_SQL_DETERMINISTIC
            c_msg = "Tư vấn giúp mình chọn gói Cloud VPS chạy website bán hàng ngân sách 400k"
            d_c = decide_action(c_msg, ctx, classify_intent(c_msg), extract_entities(c_msg))
            out_c = generate_contextual_response(
                c_msg, ctx, classify_intent(c_msg), extract_entities(c_msg), d_c, [vps_b, vps_c], [], available_models=["qwen2.5:7b"]
            )
            self.assertEqual(out_c.generation_method, "ollama")
            self.assertEqual(len(post_calls), 1)
            self.assertEqual(post_calls[0]["json"]["options"]["num_ctx"], 4096)

            # 3. compare_services -> MUST call Ollama, NOT swallowed by FAST_SQL_DETERMINISTIC
            post_calls.clear()
            cmp_msg = "So sánh SSD Cloud VPS B và SSD Cloud VPS C"
            d_cmp = decide_action(cmp_msg, ctx, classify_intent(cmp_msg), extract_entities(cmp_msg))
            out_cmp = generate_contextual_response(
                cmp_msg, ctx, classify_intent(cmp_msg), extract_entities(cmp_msg), d_cmp, [vps_b, vps_c], [], available_models=["qwen2.5:7b"]
            )
            self.assertEqual(out_cmp.generation_method, "ollama")
            self.assertEqual(len(post_calls), 1)

    def test_3_layer_memory_isolation_batch_summary_no_dup_header_and_episodic_recall(self):
        with patched_postgres() as db:
            tok_a = "web-" + "d4" * 24
            tok_b = "web-" + "e5" * 24

            ctx_a = load_context(tok_a)
            m1 = "Công ty cần Cloud VPS ngân sách 600k, ổn định cao, đặt ở Hà Nội để chạy WordPress 500 user."
            ctx_a = update_context_from_turn(ctx_a, m1, extract_entities(m1), classify_intent(m1))
            self.assertEqual(ctx_a.preferred_location, "Hà Nội")
            self.assertTrue(any("ổn định" in c for c in ctx_a.soft_constraints))
            self.assertEqual(ctx_a.global_budget_vnd, 600000)

            # Reject a plan & switch service -> global_budget_vnd retained, rejected_plans retained
            ctx_a.last_mentioned_plans = ["SSD Cloud VPS A", "SSD Cloud VPS B"]
            m2 = "Không chọn SSD Cloud VPS A đâu, gói đó yếu quá. Chuyển sang hỏi Email Server"
            ctx_a = update_context_from_turn(ctx_a, m2, extract_entities(m2), classify_intent(m2))
            self.assertIn("SSD Cloud VPS A", ctx_a.rejected_plans)
            self.assertEqual(ctx_a.active_service, "Email Server")
            self.assertIsNone(ctx_a.budget_vnd)
            self.assertEqual(ctx_a.global_budget_vnd, 600000)
            self.assertEqual(ctx_a.preferred_location, "Hà Nội")

            # Insert 10 messages (turn 1 has WordPress/500 user, later turns talk about other things)
            with db.get_connection() as conn:
                with conn.cursor() as cur:
                    exchanges = [
                        (m1, "Đề xuất Cloud VPS tại Hà Nội."),
                        (m2, "Đã chuyển sang Email Server."),
                        ("Email Server hỗ trợ giao thức nào?", "Hỗ trợ Kerio/Zimbra, SPF/DKIM/PTR."),
                        ("Có miễn phí SSL khi đăng ký 1 năm không?", "Miễn phí SSL khi đăng ký Email Server từ 1 năm."),
                        ("Chính sách backup thế nào?", "Backup tự động 15 ngày/lần."),
                        ("Thời gian hoàn tiền là bao lâu?", "Hoàn tiền 100% trong vòng 30 ngày."),
                    ]
                    for u_txt, a_txt in exchanges:
                        cur.execute(
                            """
                            INSERT INTO chat_messages (session_id, role, content, intent_type, cited_sources, latency_ms, created_at)
                            VALUES
                                (%s, 'user', %s, 'CONSULTATION', '[]'::jsonb, NULL, '2026-01-01T00:00:01Z'),
                                (%s, 'assistant', %s, 'CONSULTATION', '[]'::jsonb, 10, '2026-01-01T00:00:02Z');
                            """,
                            (ctx_a.session_id, u_txt, ctx_a.session_id, a_txt),
                        )

            # Session B has completely separate messages
            ctx_b = load_context(tok_b)
            with db.get_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO chat_messages (session_id, role, content, intent_type, cited_sources, latency_ms, created_at)
                        VALUES (%s, 'user', %s, 'CONSULTATION', '[]'::jsonb, NULL, '2026-01-01T00:00:01Z');
                        """,
                        (ctx_b.session_id, "Khách B hỏi Colocation ở Bình Dương và WordPress 9999 user"),
                    )

            # Batch summary cadence: first run summarizes 12 msgs -> through_id = 8
            ctx_a = load_context(tok_a)
            ctx_a = maybe_summarize_history(ctx_a, use_llm=False)
            self.assertTrue(ctx_a.summary_applied)
            first_through = ctx_a.summary_through_message_id

            # Add 1 turn (2 msgs < batch_min 6) -> MUST NOT re-summarize (skips LLM call!)
            with db.get_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO chat_messages (session_id, role, content, intent_type, cited_sources, latency_ms, created_at)
                        VALUES
                            (%s, 'user', 'Cho hỏi thêm về hóa đơn VAT?', 'PAYMENT', '[]'::jsonb, NULL, '2026-01-01T00:00:03Z'),
                            (%s, 'assistant', 'Có hỗ trợ xuất hóa đơn VAT.', 'PAYMENT', '[]'::jsonb, 10, '2026-01-01T00:00:04Z');
                        """,
                        (ctx_a.session_id, ctx_a.session_id),
                    )
            ctx_a = load_context(tok_a)
            with patch("requests.post") as mock_post:
                ctx_a = maybe_summarize_history(ctx_a, use_llm=True)
                mock_post.assert_not_called()
            self.assertEqual(ctx_a.summary_through_message_id, first_through)

            # Layer 2: _llm_summarize_narrative must respect acquire_ollama_slot()
            with patch("backend.core.context_manager.acquire_ollama_slot") as mock_slot, patch("requests.post") as mock_post:
                mock_slot.return_value.__enter__.return_value = False
                res_slot = _llm_summarize_narrative("[THÔNG TIN CỐT LÕI]", "", [{"role": "user", "content": "hi"}])
                self.assertIsNone(res_slot)
                mock_post.assert_not_called()

            # Layer 3: Episodic Memory finds Turn 1 WordPress/500 user for Session A ONLY (zero Session B leak!)
            ep = retrieve_episodic_memories(ctx_a, "Lúc đầu mình nói chạy WordPress 500 user ở Hà Nội?")
            self.assertTrue(len(ep) >= 1)
            joined_ep = " ".join(m["content"] for m in ep)
            self.assertIn("WordPress", joined_ep)
            self.assertNotIn("Bình Dương", joined_ep)
            self.assertNotIn("9999", joined_ep)

            # Layer 2 prompt check: NO duplicate [THÔNG TIN CỐT LÕI] in build_system_prompt!
            ctx_a.episodic_memories = ep
            q_ep = "Quay lại cấu hình chạy WordPress lúc đầu"
            prompt = build_system_prompt(
                ctx_a,
                classify_intent(q_ep),
                extract_entities(q_ep),
                decide_action(q_ep, ctx_a, classify_intent(q_ep), extract_entities(q_ep)),
            )
            self.assertEqual(prompt.count("[THÔNG TIN CỐT LÕI]"), 0)
            self.assertIn("NGỮ CẢNH KHÁCH HÀNG:", prompt)
            self.assertIn("Hà Nội", prompt)
            self.assertIn("SSD Cloud VPS A", prompt)
            self.assertIn("KÝ ỨC CHI TIẾT", prompt)

    def test_hybrid_nlu_llm_fallback_respects_slot_and_classifies_ambiguous_input(self):
        with patch("backend.core.fast_cache.acquire_ollama_slot") as mock_slot, patch("requests.post") as mock_post:
            mock_slot.return_value.__enter__.return_value = True
            mock_post.return_value = MagicMock(
                status_code=200,
                json=lambda: {"message": {"content": '{"intent": "CONSULTATION"}'}},
            )
            mock_post.return_value.raise_for_status = lambda: None

            res = classify_intent("Mình đang muốn dựng hệ thống cho team 20 người làm việc từ xa", use_llm=True)
            self.assertEqual(res.method, "hybrid_llm")
            self.assertEqual(res.primary_intent, IntentType.CONSULTATION)
            mock_post.assert_called_once()

    def test_audit_regressions_fuzzy_vang_hybrid_domain_guard_contextual_sql_and_variants(self):
        # 1. text_normalizer must NOT corrupt 4-letter Vietnamese words like "vâng", "hàng", "chính", "nhau"
        h = [{"role": "assistant", "content": "Bạn có muốn mình tư vấn thêm về Cloud VPS không?"}]
        i_vang = classify_intent("Vâng", history=h)
        self.assertEqual(i_vang.normalized_text, "vang")
        self.assertTrue(i_vang.context_dependent)
        self.assertEqual(i_vang.primary_intent, IntentType.CONSULTATION)

        # 2. Expanded pending_options variants ("gói thứ 2", "chi tiết gói 2", "tôi chọn 4", "dịch vụ thứ 4")
        ctx_svc = CustomerContext(
            session_id="s-var",
            session_token="t-var",
            pending_options=[
                {"index": 1, "kind": "service", "value": "Cloud Server", "label": "Cloud Server"},
                {"index": 4, "kind": "service", "value": "Colocation", "label": "Colocation"},
            ],
            pending_question_type="choose_service",
        )
        ctx_plan = CustomerContext(
            session_id="s-var2",
            session_token="t-var2",
            active_service="Cloud VPS",
            last_mentioned_plans=["SSD Cloud VPS A", "SSD Cloud VPS B"],
        )
        self.assertEqual(resolve_pending_option_reply("gói thứ 2", ctx_plan)["value"], "SSD Cloud VPS B")
        self.assertEqual(resolve_pending_option_reply("chi tiết gói 2", ctx_plan)["value"], "SSD Cloud VPS B")
        self.assertEqual(resolve_pending_option_reply("tôi chọn 4", ctx_svc)["value"], "Colocation")
        self.assertEqual(resolve_pending_option_reply("dịch vụ thứ 4", ctx_svc)["value"], "Colocation")
        self.assertIsNone(resolve_pending_option_reply("gói 2GB RAM", ctx_plan))

        # 3. Contextual pricing follow-up ("bảng giá thế nào?" after active_service="Colocation")
        with patched_postgres():
            ctx_colo = CustomerContext(session_id="s-colo", session_token="web-" + "c9" * 24, active_service="Colocation")
            eff_colo = resolve_references("bảng giá thế nào?", ctx_colo, classify_intent("bảng giá thế nào?"))
            sql_colo = try_query_service_plans_sql("bảng giá thế nào?", effective_query=eff_colo)
            self.assertTrue(sql_colo["matched"])
            self.assertTrue(all(p["service_category"] == "COLOCATION" for p in sql_colo["plans"]))

            # 4. detect_unmet_request receives effective_query infra context
            unmet = detect_unmet_request(
                "ở bên Singapore thì sao?",
                UNKNOWN_VALUE,
                active_service=UNKNOWN_VALUE,
                effective_query="ở bên Singapore thì sao? (Dịch vụ: Colocation)",
            )
            self.assertIsNotNone(unmet)
            self.assertEqual(unmet["requested_region"], "Singapore")

            # 5. Hybrid LLM NLU classification must NOT be overridden by domain_guard's no_domain_signal
            def fake_get(*_a, **_kw):
                r = MagicMock(status_code=200, json=lambda: {"models": [{"name": "qwen2.5:7b"}]})
                r.raise_for_status = lambda: None
                return r

            def fake_post(url, *_a, **_kw):
                r = MagicMock(status_code=200, json=lambda: {"message": {"content": '{"intent": "CONSULTATION"}'}})
                r.raise_for_status = lambda: None
                return r

            fake_get.__module__ = "requests.api"
            fake_post.__module__ = "requests.api"
            with patched_postgres(), patch.dict("os.environ", {"NLU_LLM_FALLBACK_ENABLED": "true"}), patch("requests.get", new=fake_get), patch("requests.post", new=fake_post):
                tok_amb = "web-" + "f9" * 24
                amb_msg = "Mình muốn chuẩn bị công cụ cho team 15 nhân sự mới sắp vào làm"
                r_amb = chat_service.process_chat_message(tok_amb, amb_msg)
                self.assertEqual(r_amb["nlu"]["intent"]["method"], "hybrid_llm")
                self.assertEqual(r_amb["intentType"], "CONSULTATION")
                self.assertNotEqual(r_amb["action"], "reject_invalid")

                # 6. Turn-1 stateless service query cacheable check (second call hits cache)
                chat_service.CHAT_RESPONSE_CACHE.clear()
                tok_c1 = "web-" + "e1" * 24
                tok_c2 = "web-" + "e2" * 24
                r_c1 = chat_service.process_chat_message(tok_c1, "Tìm gói Cloud VPS dưới 400k")
                r_c2 = chat_service.process_chat_message(tok_c2, "Tìm gói Cloud VPS dưới 400k")
                self.assertEqual(r_c1["action"], "query_database")
                self.assertTrue(r_c2["retrievalMode"].endswith("-cache"))

    def test_live_non_mock_rag_datacenter_pending_options_and_long_memory(self):
        if not live_postgres_available() or not _live_ollama_available():
            self.skipTest("Live PostgreSQL + Ollama required (run with RUN_LIVE_DB_TESTS=1)")

        # 1. Verify register_pgvector works on _PooledConnection and retrieve() returns real sources
        with get_connection() as conn:
            raw = unwrap_connection(conn)
            self.assertIsNot(raw, conn)
            register_pgvector(conn)

        sync_info = sync_datacenter_rag_document()
        self.assertNotIn("error", sync_info)

        # Also exercise admin ingest_rag_document & sync_missing_embeddings on live pgvector pool
        ing = ingest_rag_document(
            "admin",
            "live_verify_temp.txt",
            "draft",
            raw_text="Tài liệu kiểm thử trực tiếp pgvector cho dịch vụ Cloud Server và Colocation 168winwin.",
        )
        self.assertEqual(ing["vectorsCreated"], 1)
        try:
            sync_vec = sync_missing_embeddings()
            self.assertTrue(sync_vec["available"])
        finally:
            with get_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute("DELETE FROM rag_documents WHERE document_id = %s;", (ing["documentId"],))
                conn.commit()

        rag_res = retrieve("Hệ thống backup tự động bao lâu một lần?", include_draft=False)
        self.assertEqual(rag_res["status"], "success")
        self.assertTrue(len(rag_res["sources"]) >= 1)

        tok_1 = f"web-{uuid.uuid4().hex}{uuid.uuid4().hex[:16]}"
        tok_2 = f"web-{uuid.uuid4().hex}{uuid.uuid4().hex[:16]}"
        try:
            # 2. Fast SQL path (<500ms) vs "gói 2" (<500ms)
            t0 = time.perf_counter()
            r_sql = chat_service.process_chat_message(tok_2, "Tìm các gói Cloud VPS dưới 400k")
            dt_sql = (time.perf_counter() - t0) * 1000
            self.assertEqual(r_sql["action"], "query_database")
            self.assertEqual(r_sql["modelInfo"]["generationMethod"], "deterministic")
            self.assertLess(dt_sql, 500.0)

            t1 = time.perf_counter()
            r_g2 = chat_service.process_chat_message(tok_2, "gói 2")
            dt_g2 = (time.perf_counter() - t1) * 1000
            self.assertEqual(r_g2["action"], "query_database")
            self.assertIn("SSD Cloud VPS B", r_g2["reply"])
            self.assertLess(dt_g2, 500.0)

            # 3. Flow: "4", "đặt máy chủ ở đâu?", "ở Hà Nội", "không"
            r1 = chat_service.process_chat_message(tok_1, "bên mình có những dịch vụ nào?")
            self.assertIn("Colocation", r1["reply"])

            r2 = chat_service.process_chat_message(tok_1, "4")
            self.assertEqual(r2["contextSummary"]["activeService"], "Colocation")
            self.assertNotEqual(r2["intentType"], "OUT_OF_SCOPE")
            self.assertTrue(r2["validation"]["passed"])

            r2_price = chat_service.process_chat_message(tok_1, "bảng giá thế nào?")
            self.assertEqual(r2_price["action"], "query_database")
            self.assertIn("Colocation", r2_price["reply"])

            r3 = chat_service.process_chat_message(tok_1, "đặt máy chủ ở đâu?")
            self.assertNotEqual(r3["intentType"], "OUT_OF_SCOPE")
            self.assertTrue(
                any(k in r3["reply"] for k in ("HAN-DC01", "Nam Thăng Long", "Pháp Vân", "Tân Thuận", "Sóng Thần"))
            )

            r4 = chat_service.process_chat_message(tok_1, "ở Hà Nội")
            self.assertEqual(r4["contextSummary"]["preferredLocation"], "Hà Nội")
            self.assertNotEqual(r4["intentType"], "OUT_OF_SCOPE")

            r5 = chat_service.process_chat_message(tok_1, "không")
            self.assertEqual(r5["action"], "direct_reply")
            self.assertNotEqual(r5["intentType"], "OUT_OF_SCOPE")

            # Live ambiguous query -> hybrid_llm or IT consultation, NOT OUT_OF_SCOPE
            tok_amb = f"web-{uuid.uuid4().hex}{uuid.uuid4().hex[:16]}"
            try:
                r_amb = chat_service.process_chat_message(
                    tok_amb, "Mình đang muốn dựng hệ thống cho team 20 người làm việc từ xa"
                )
                self.assertNotEqual(r_amb["intentType"], "OUT_OF_SCOPE")
                self.assertNotEqual(r_amb["action"], "reject_invalid")
            finally:
                with get_connection() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            "DELETE FROM unmet_service_notes WHERE session_id IN (SELECT session_id FROM conversation_sessions WHERE session_token = %s);",
                            (tok_amb,),
                        )
                        cur.execute(
                            "DELETE FROM support_tickets WHERE session_id IN (SELECT session_id FROM conversation_sessions WHERE session_token = %s);",
                            (tok_amb,),
                        )
                        cur.execute(
                            "DELETE FROM contact_leads WHERE session_id IN (SELECT session_id FROM conversation_sessions WHERE session_token = %s);",
                            (tok_amb,),
                        )
                        cur.execute(
                            "DELETE FROM chat_messages WHERE session_id IN (SELECT session_id FROM conversation_sessions WHERE session_token = %s);",
                            (tok_amb,),
                        )
                        cur.execute("DELETE FROM conversation_sessions WHERE session_token = %s;", (tok_amb,))
                    conn.commit()

            # 4. Simulate 16+ turn history in live PostgreSQL for tok_1 & verify 3-layer memory + isolation
            with get_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT session_id FROM conversation_sessions WHERE session_token = %s;", (tok_1,))
                    sid_1 = str(cur.fetchone()[0])
                    for idx in range(1, 13):
                        u_msg = (
                            "Tôi muốn chạy hệ thống WordPress khoảng 600 user đồng thời, ưu tiên ổn định cao."
                            if idx == 1
                            else f"Lượt hỏi chi tiết số {idx} về hạ tầng và băng thông dịch vụ."
                        )
                        a_msg = f"Phản hồi chi tiết số {idx} từ 168winwin."
                        cur.execute(
                            """
                            INSERT INTO chat_messages (session_id, role, content, intent_type, cited_sources, latency_ms, created_at)
                            VALUES
                                (%s, 'user', %s, 'CONSULTATION', '[]'::jsonb, NULL, NOW()),
                                (%s, 'assistant', %s, 'CONSULTATION', '[]'::jsonb, 15, NOW());
                            """,
                            (sid_1, u_msg, sid_1, a_msg),
                        )
                conn.commit()

            r_long = chat_service.process_chat_message(tok_1, "Tóm lại gói nào phù hợp với WordPress 600 user ở Hà Nội?")
            self.assertTrue(r_long["contextSummary"]["summaryApplied"])
            self.assertEqual(r_long["contextSummary"]["preferredLocation"], "Hà Nội")

            ctx_1 = load_context(tok_1)
            t_ep = time.perf_counter()
            ep_hits = retrieve_episodic_memories(ctx_1, "WordPress 600 user")
            dt_ep = (time.perf_counter() - t_ep) * 1000
            self.assertLess(dt_ep, 50.0)
            self.assertTrue(any("WordPress" in m["content"] for m in ep_hits))

            # Cross-session check: tok_2 MUST NOT see tok_1's Hà Nội or WordPress memories
            ctx_2 = load_context(tok_2)
            self.assertEqual(ctx_2.preferred_location, UNKNOWN_VALUE)
            ep_hits_2 = retrieve_episodic_memories(ctx_2, "WordPress 600 user")
            self.assertEqual(ep_hits_2, [])
        finally:
            with get_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "DELETE FROM unmet_service_notes WHERE session_id IN (SELECT session_id FROM conversation_sessions WHERE session_token IN (%s, %s));",
                        (tok_1, tok_2),
                    )
                    cur.execute(
                        "DELETE FROM support_tickets WHERE session_id IN (SELECT session_id FROM conversation_sessions WHERE session_token IN (%s, %s));",
                        (tok_1, tok_2),
                    )
                    cur.execute(
                        "DELETE FROM contact_leads WHERE session_id IN (SELECT session_id FROM conversation_sessions WHERE session_token IN (%s, %s));",
                        (tok_1, tok_2),
                    )
                    cur.execute(
                        "DELETE FROM chat_messages WHERE session_id IN (SELECT session_id FROM conversation_sessions WHERE session_token IN (%s, %s));",
                        (tok_1, tok_2),
                    )
                    cur.execute(
                        "DELETE FROM conversation_sessions WHERE session_token IN (%s, %s);",
                        (tok_1, tok_2),
                    )
                conn.commit()

    def test_independent_imports_negated_escalation_workload_nlu_and_single_entity_recall(self):
        # 1. Independent imports in fresh processes must have zero circular ImportError
        for mod in (
            "backend.services.sql_service",
            "backend.rag.retriever",
            "backend.core.datacenter_info",
            "backend.core.context_manager",
            "backend.services.chat_service",
        ):
            proc = subprocess.run(
                [sys.executable, "-c", f"import {mod}"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=f"import {mod} failed: {proc.stderr}")

        # Lazy exports on backend.core still resolve identically
        import backend.core as core_pkg

        self.assertIsNotNone(core_pkg.ContextManager)
        self.assertIsNotNone(core_pkg.DialogueAction)

        # 2. Negated human escalation must NOT classify as HUMAN_AGENT_REQUEST
        neg_intent = classify_intent("không cần gặp nhân viên, cho xem giá VPS dưới 400k", use_llm=False)
        self.assertNotEqual(neg_intent.primary_intent, IntentType.HUMAN_AGENT_REQUEST)
        self.assertEqual(neg_intent.primary_intent, IntentType.PRICING_INQUIRY)

        # 3. IT workload queries must NOT be classified OUT_OF_SCOPE even without LLM
        for workload_q in (
            "Mình muốn dựng hệ thống Odoo ERP cho 30 người",
            "Cần chạy Docker và Kubernetes cho app thương mại điện tử",
            "Có gói nào cho 500 user truy cập cùng lúc không?",
        ):
            w_res = classify_intent(workload_q, use_llm=False)
            self.assertNotEqual(w_res.primary_intent, IntentType.OUT_OF_SCOPE, msg=workload_q)

        # 4. Single-entity workload episodic recall (Odoo / Docker) after 12+ messages
        with patched_postgres() as db:
            tok = "web-" + "f1" * 24
            ctx = load_context(tok)
            with db.get_connection() as conn:
                with conn.cursor() as cur:
                    turns = [
                        ("Mình muốn dựng hệ thống Odoo ERP và Docker cho 30 người.", "Đề xuất Cloud Server hoặc Cloud VPS cấu hình 4 vCPU."),
                        ("Cho hỏi thêm về thời gian backup?", "Backup tự động 15 ngày/lần."),
                        ("Có hỗ trợ xuất hóa đơn VAT không?", "Có hỗ trợ xuất hóa đơn VAT."),
                        ("Chính sách hoàn tiền sao?", "Hoàn tiền 100% trong 30 ngày."),
                        ("Datacenter đặt ở đâu?", "Hà Nội, TP.HCM và Bình Dương."),
                        ("Có hỗ trợ SSL miễn phí không?", "Miễn phí SSL khi đăng ký Email Server từ 1 năm."),
                    ]
                    for u_txt, a_txt in turns:
                        cur.execute(
                            """
                            INSERT INTO chat_messages (session_id, role, content, intent_type, cited_sources, latency_ms, created_at)
                            VALUES
                                (%s, 'user', %s, 'CONSULTATION', '[]'::jsonb, NULL, '2026-01-01T00:00:01Z'),
                                (%s, 'assistant', %s, 'CONSULTATION', '[]'::jsonb, 10, '2026-01-01T00:00:02Z');
                            """,
                            (ctx.session_id, u_txt, ctx.session_id, a_txt),
                        )
            ctx = maybe_summarize_history(load_context(tok), use_llm=False)
            ep_odoo = retrieve_episodic_memories(ctx, "Quay lại hệ thống Odoo lúc đầu")
            self.assertTrue(any("Odoo" in m["content"] for m in ep_odoo), msg=f"ep_odoo={ep_odoo}")


if __name__ == "__main__":
    unittest.main()
