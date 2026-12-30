from __future__ import annotations

import json
import os
import re
import subprocess
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import backend.main as backend_main
import backend.services.chat_service as chat_service
from backend.core.context_manager import CustomerContext, load_context
from backend.core.dialogue_manager import DialogueAction, decide_action
from backend.core.response_generator import generate_contextual_response
from backend.nlp import classify_intent, extract_entities
from backend.tests import (
    LocalASGITestClient,
    load_seed_service_plans,
    patched_postgres,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _make_prod_like_ollama_mocks(post_calls: list[dict], chat_reply: str = "Tư vấn gói phù hợp."):
    def fake_get(url, *args, **kwargs):
        resp = MagicMock(status_code=200)
        resp.raise_for_status = lambda: None
        if "/api/tags" in url:
            resp.json = lambda: {"models": [{"name": "qwen2.5:7b"}, {"name": "bge-m3:latest"}]}
        else:
            resp.json = lambda: {}
        return resp

    def fake_post(url, *args, **kwargs):
        post_calls.append({"url": url, "json": kwargs.get("json")})
        resp = MagicMock(status_code=200)
        resp.raise_for_status = lambda: None
        if "/api/embed" in url:
            resp.json = lambda: {"embeddings": [[0.01] * 1024]}
        elif "/api/chat" in url:
            resp.json = lambda: {"message": {"content": chat_reply}}
        else:
            resp.json = lambda: {}
        return resp

    fake_get.__module__ = "requests.api"
    fake_post.__module__ = "requests.api"
    return fake_get, fake_post


class TestUiCitationAndFastpathRegressions(unittest.TestCase):
    def setUp(self):
        chat_service._ollama_cache["ts"] = 0.0
        chat_service._ollama_cache["lastCheckedAt"] = None
        chat_service.CHAT_RESPONSE_CACHE.clear()
        self.plans = load_seed_service_plans()

    def test_bug1_ollama_num_predict_default_raised_and_env_override(self):
        with patched_postgres():
            ctx = CustomerContext(session_id="sid-np", session_token="web-" + "a0" * 24, active_service="Cloud VPS")
            vps_b = next(p for p in self.plans if p["plan_code"] == "VPS_B")
            vps_c = next(p for p in self.plans if p["plan_code"] == "VPS_C")
            msg = "Tư vấn giúp mình chọn gói Cloud VPS chạy website bán hàng ngân sách 400k"
            intent = classify_intent(msg)
            entities = extract_entities(msg)
            decision = decide_action(msg, ctx, intent, entities)

            post_calls: list[dict] = []
            fake_get, fake_post = _make_prod_like_ollama_mocks(
                post_calls,
                chat_reply="Bạn có thể chọn SSD Cloud VPS B (180.000 ₫/tháng) hoặc SSD Cloud VPS C (339.000 ₫/tháng).",
            )

            # Default OLLAMA_NUM_PREDICT (unset) must be 640 (>= 512, never 220)
            with patch.dict(os.environ, {}, clear=False), patch("requests.get", new=fake_get), patch(
                "requests.post", new=fake_post
            ):
                os.environ.pop("OLLAMA_NUM_PREDICT", None)
                out = generate_contextual_response(
                    msg, ctx, intent, entities, decision, [vps_b, vps_c], [], available_models=["qwen2.5:7b"]
                )
                self.assertEqual(out.generation_method, "ollama")
                self.assertEqual(len(post_calls), 1)
                self.assertEqual(post_calls[0]["json"]["options"]["num_predict"], 640)

            # Explicit env override still respected
            post_calls.clear()
            with patch.dict(os.environ, {"OLLAMA_NUM_PREDICT": "512"}, clear=False), patch(
                "requests.get", new=fake_get
            ), patch("requests.post", new=fake_post):
                out2 = generate_contextual_response(
                    msg, ctx, intent, entities, decision, [vps_b, vps_c], [], available_models=["qwen2.5:7b"]
                )
                self.assertEqual(out2.generation_method, "ollama")
                self.assertEqual(post_calls[0]["json"]["options"]["num_predict"], 512)

    def test_bug1_service_discovery_option_4_and_all_groups_use_fast_sql_deterministic(self):
        post_calls: list[dict] = []
        fake_get, fake_post = _make_prod_like_ollama_mocks(post_calls)

        with patched_postgres(), patch("requests.get", new=fake_get), patch("requests.post", new=fake_post):
            # Case A: Option "4" -> Colocation (all 4 plans, <200ms, 0 LLM calls, 1 deduped SQL source)
            tok = "web-" + "44" * 24
            r1 = chat_service.process_chat_message(tok, "bên mình có những dịch vụ nào nhỉ ?")
            self.assertEqual(r1["modelInfo"]["generationMethod"], "deterministic")
            self.assertEqual(len(post_calls), 0)

            t0 = time.perf_counter()
            r2 = chat_service.process_chat_message(tok, "4")
            elapsed_ms = (time.perf_counter() - t0) * 1000.0

            self.assertEqual(r2["action"], "query_database")
            self.assertEqual(r2["intentType"], "SERVICE_DISCOVERY")
            self.assertEqual(r2["modelInfo"]["generationMethod"], "deterministic")
            self.assertEqual(r2["contextSummary"]["activeService"], "Colocation")
            self.assertEqual(len(post_calls), 0, msg=f"Unexpected Ollama calls: {post_calls}")
            self.assertLess(elapsed_ms, 200.0)
            self.assertTrue(r2["validation"]["passed"])
            self.assertFalse(r2["validation"]["replaced"])

            # All 4 Colocation plans + prices + follow-up question present
            for expected in (
                "Colocation 1U Standard",
                "Colo A - 200",
                "Colo A - 300",
                "Colo A - 500",
                "1.300.000",
                "1.500.000",
                "2.100.000",
                "3.000.000",
                "ngân sách",
                "Hà Nội",
            ):
                self.assertIn(expected, r2["reply"])

            # Exactly 1 source chip for page 3 (no duplicate SQL + PDF)
            self.assertEqual(len(r2["sources"]), 1)
            self.assertEqual(r2["sources"][0]["source_page"], 3)
            self.assertEqual(r2["sources"][0]["file_name"], "Bảng giá dịch vụ 168winwin (SQL)")

            # Next turn "gói 3" selects Colo A - 300 via pending_options
            ctx2 = load_context(tok)
            self.assertEqual(len(ctx2.pending_options), 4)
            r3 = chat_service.process_chat_message(tok, "gói 3")
            self.assertEqual(r3["action"], "query_database")
            self.assertIn("Colo A - 300", r3["reply"])
            self.assertEqual(len(post_calls), 0)

            # Case B: Options "1", "2", "3" list all plans in each category with 0 LLM calls
            expected_by_opt = {
                "1": ("Cloud Server", ["SSD Cloud Server A", "SSD Cloud Server F"]),
                "2": ("Cloud VPS", ["SSD Cloud VPS A", "SSD Cloud VPS F"]),
                "3": ("Email Server", ["Email Server Mini", "Email Server Extremmer"]),
            }
            for opt, (svc_name, must_contain) in expected_by_opt.items():
                tok_i = f"web-{opt * 2}" + "ab" * 23
                chat_service.process_chat_message(tok_i, "bên mình có những dịch vụ nào?")
                res = chat_service.process_chat_message(tok_i, opt)
                self.assertEqual(res["action"], "query_database", msg=opt)
                self.assertEqual(res["modelInfo"]["generationMethod"], "deterministic", msg=opt)
                self.assertEqual(res["contextSummary"]["activeService"], svc_name, msg=opt)
                for plan_name in must_contain:
                    self.assertIn(plan_name, res["reply"], msg=f"opt={opt}")
                self.assertEqual(len(post_calls), 0, msg=f"opt={opt} called Ollama")

    def test_bug1_pure_sql_multi_intent_pricing_and_spec_uses_fast_path(self):
        post_calls: list[dict] = []
        fake_get, fake_post = _make_prod_like_ollama_mocks(post_calls)

        with patched_postgres(), patch("requests.get", new=fake_get), patch("requests.post", new=fake_post):
            tok = "web-" + "55" * 24
            res = chat_service.process_chat_message(tok, "Có những gói VPS SSD giá rẻ nào dưới 500k/tháng?")
            self.assertEqual(res["action"], "query_database")
            self.assertEqual(res["modelInfo"]["generationMethod"], "deterministic")
            self.assertEqual(len(post_calls), 0)
            for plan_name in ("SSD Cloud VPS A", "SSD Cloud VPS B", "SSD Cloud VPS C"):
                self.assertIn(plan_name, res["reply"])
            self.assertEqual(len(res["sources"]), 1)

            # Mixed SQL + policy intent MUST still request RAG
            ctx = CustomerContext(session_id="sid-mix", session_token="web-" + "56" * 24)
            q_mix = "Gói SSD Cloud VPS B giá bao nhiêu và chính sách hoàn tiền thế nào?"
            d_mix = decide_action(q_mix, ctx, classify_intent(q_mix), extract_entities(q_mix))
            self.assertEqual(d_mix.action, DialogueAction.QUERY_DATABASE)
            self.assertTrue(d_mix.needs_sql)
            self.assertTrue(d_mix.needs_rag)

    def test_bug3_dedupe_citations_backend_and_read_endpoints(self):
        # 1. Exact duplicate + SQL/RAG same doc & page + str/int page + whitespace + invalid entries
        raw_sources = [
            {"file_name": "service_plans (SQL) · bang_gia_cloud_vps.pdf", "source_page": 3, "similarity": 0.95},
            {"file_name": "service_plans (SQL) · bang_gia_cloud_vps.pdf", "source_page": "3", "similarity": 0.95},
            {"file_name": "  bang_gia_cloud_vps.pdf  ", "source_page": 3, "chunk_id": 8, "similarity": 0.52},
            {"file_name": "bang_gia_cloud_vps.pdf", "source_page": 2, "chunk_id": 4, "similarity": 0.55},
            {"file_name": "datacenter_nodes_168winwin.txt", "source_page": 1, "chunk_id": 9, "similarity": 0.8},
            {"file_name": "", "source_page": 1},
            None,
        ]
        deduped = chat_service.dedupe_citations(raw_sources)
        self.assertEqual(len(deduped), 3)
        self.assertEqual(deduped[0]["file_name"], "service_plans (SQL) · bang_gia_cloud_vps.pdf")
        self.assertEqual(deduped[0]["source_page"], 3)
        self.assertEqual(deduped[1]["file_name"], "bang_gia_cloud_vps.pdf")
        self.assertEqual(deduped[1]["source_page"], 2)
        self.assertEqual(deduped[2]["file_name"], "datacenter_nodes_168winwin.txt")
        self.assertEqual(deduped[2]["source_page"], 1)

        # Reverse order (RAG before SQL) still collapses to 1 and upgrades to SQL label
        rev = chat_service.dedupe_citations(
            [
                {"file_name": "bang_gia_cloud_vps.pdf", "source_page": 3, "chunk_id": 8, "similarity": 0.52},
                {"file_name": "service_plans (SQL) · bang_gia_cloud_vps.pdf", "source_page": 3, "similarity": 0.95},
            ]
        )
        self.assertEqual(len(rev), 1)
        self.assertEqual(rev[0]["file_name"], "service_plans (SQL) · bang_gia_cloud_vps.pdf")

        # 2. Legacy duplicated JSONB rows in DB are deduplicated on /api/chat/history and /api/admin/overview
        dup_json = json.dumps(
            [
                {"file_name": "service_plans (SQL) · bang_gia_cloud_vps.pdf", "source_page": 3, "similarity": 0.95},
                {"file_name": "service_plans (SQL) · bang_gia_cloud_vps.pdf", "source_page": 3, "similarity": 0.95},
                {"file_name": "bang_gia_cloud_vps.pdf", "source_page": 3, "chunk_id": 8, "similarity": 0.52},
            ],
            ensure_ascii=False,
        )

        # 2a. Verify get_chat_history deduplicates raw JSONB cited_sources returned by PostgreSQL
        fake_hist_rows = [
            {
                "message_id": 2,
                "role": "assistant",
                "content": "Colocation reply",
                "intent_type": "SERVICE_DISCOVERY",
                "cited_sources": dup_json,
                "latency_ms": 42,
                "created_at": "2026-01-01T00:00:01Z",
            },
            {
                "message_id": 1,
                "role": "user",
                "content": "4",
                "intent_type": "SERVICE_DISCOVERY",
                "cited_sources": "[]",
                "latency_ms": None,
                "created_at": "2026-01-01T00:00:00Z",
            },
        ]

        class _FakeHistCursor:
            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return False

            def execute(self, *_a, **_kw):
                pass

            def fetchall(self):
                return list(fake_hist_rows)

        class _FakeHistConn:
            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return False

            def cursor(self, **_kw):
                return _FakeHistCursor()

        with patch("backend.services.chat_service.ensure_schema_extensions"), patch(
            "backend.services.chat_service.get_connection", return_value=_FakeHistConn()
        ):
            history = chat_service.get_chat_history("web-" + "77" * 24)
            self.assertEqual(len(history), 2)
            self.assertEqual(len(history[1]["sources"]), 1)
            self.assertEqual(history[1]["sources"][0]["source_page"], 3)

        # 2b. Verify /api/admin/overview deduplicates citedSources in chatSessions
        with patched_postgres() as db:
            tok = "web-" + "77" * 24
            ctx_dup = load_context(tok)
            with db.get_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO chat_messages (session_id, role, content, intent_type, cited_sources, latency_ms, created_at)
                        VALUES
                            (%s, 'user', '4', 'SERVICE_DISCOVERY', '[]'::jsonb, NULL, '2026-01-01T00:00:00Z'),
                            (%s, 'assistant', 'Colocation reply', 'SERVICE_DISCOVERY', %s::jsonb, 42, '2026-01-01T00:00:01Z');
                        """,
                        (ctx_dup.session_id, ctx_dup.session_id, dup_json),
                    )

            client = LocalASGITestClient(backend_main.app)
            admin_tok = backend_main.create_admin_token(backend_main.ADMIN_USER)
            with patch("backend.main.check_ollama_status", return_value={"available": False}), patch(
                "backend.main.get_rag_engine_status", return_value={"provider": "ollama", "ollama": {"available": False}}
            ):
                resp = client.get("/api/admin/overview", headers={"Authorization": f"Bearer {admin_tok}"})
            self.assertEqual(resp.status_code, 200)
            data = resp.json()
            sess_msgs = data["chatSessions"][0]["messages"]
            self.assertEqual(len(sess_msgs), 2)
            self.assertEqual(len(sess_msgs[1]["citedSources"]), 1)
            self.assertEqual(sess_msgs[1]["citedSources"][0]["source_page"], 3)

    def test_bug2_and_bug3_frontend_markdown_xss_safety_cache_bust_and_source_dedupe(self):
        admin_html = (PROJECT_ROOT / "public" / "admin.html").read_text(encoding="utf-8")
        index_html = (PROJECT_ROOT / "public" / "index.html").read_text(encoding="utf-8")
        self.assertIn('/css/admin.css?v=5', admin_html)
        self.assertIn('/js/admin.js?v=5', admin_html)
        self.assertIn('/css/styles.css?v=8', index_html)
        self.assertIn('/js/app.js?v=9', index_html)

        # Verify actual JS functions from admin.js and app.js in Node.js with a minimal safe DOM harness
        admin_js = (PROJECT_ROOT / "public" / "js" / "admin.js").read_text(encoding="utf-8")
        app_js = (PROJECT_ROOT / "public" / "js" / "app.js").read_text(encoding="utf-8")

        def _extract_fn(src: str, name: str) -> str:
            m = re.search(rf"function\s+{name}\s*\([^)]*\)\s*\{{", src)
            self.assertIsNotNone(m, msg=f"Missing function {name}")
            start = m.start()
            depth = 0
            idx = m.end() - 1
            while idx < len(src):
                ch = src[idx]
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        return src[start : idx + 1]
                idx += 1
            self.fail(f"Unclosed function {name}")

        admin_fns = "\n".join(
            [
                _extract_fn(admin_js, "appendChatInline"),
                _extract_fn(admin_js, "renderChatAnswer"),
                _extract_fn(admin_js, "dedupeSources"),
            ]
        )
        app_fns = "\n".join(
            [
                _extract_fn(app_js, "appendChatInline"),
                _extract_fn(app_js, "renderChatAnswer"),
                _extract_fn(app_js, "dedupeChatSources"),
            ]
        )

        node_script = (
            """
const assert = require('assert');
function makeEl(tag) {
  return {
    tagName: tag.toUpperCase(),
    children: [],
    textContent: '',
    appendChild(child) { this.children.push(child); return child; },
    createTHead() { const el = makeEl('thead'); this.appendChild(el); el.insertRow = () => { const r = makeEl('tr'); el.appendChild(r); return r; }; return el; },
    createTBody() { const el = makeEl('tbody'); this.appendChild(el); el.insertRow = () => { const r = makeEl('tr'); el.appendChild(r); r.insertCell = () => { const c = makeEl('td'); r.appendChild(c); return c; }; return r; }; return el; }
  };
}
const document = {
  createElement: (tag) => makeEl(tag),
  createTextNode: (text) => ({ tagName: '#TEXT', textContent: String(text), children: [] })
};
function collectTags(node, out = []) {
  out.push(node.tagName);
  for (const c of node.children || []) collectTags(c, out);
  return out;
}
function collectText(node) {
  if (node.tagName === '#TEXT') return node.textContent;
  if (!node.children || node.children.length === 0) return node.textContent || '';
  return node.children.map(collectText).join('');
}
function findNodes(node, tag, out = []) {
  if (node.tagName === tag) out.push(node);
  for (const c of node.children || []) findNodes(c, tag, out);
  return out;
}
// Test admin.js functions
(() => {
"""
            + admin_fns
            + """
  const bubble = makeEl('div');
  const md = [
    'Hiện tại **168winwin** cung cấp **4 gói Colocation**:',
    '1. **Colocation 1U Standard** (Mã: COLO_1U_STANDARD): 1.300.000 ₫/tháng',
    '2. **<img src=x onerror=alert(1)>** và `VPS_A`',
  ].join('\\n');
  renderChatAnswer(bubble, md);
  const strongs = findNodes(bubble, 'STRONG').map((n) => n.textContent);
  assert.deepStrictEqual(strongs, ['168winwin', '4 gói Colocation', 'Colocation 1U Standard', '<img src=x onerror=alert(1)>']);
  const codes = findNodes(bubble, 'CODE').map((n) => n.textContent);
  assert.deepStrictEqual(codes, ['VPS_A']);
  const tags = collectTags(bubble);
  assert.ok(!tags.includes('IMG'), 'XSS tag must never be created');
  assert.ok(!collectText(bubble).includes('**'), 'Raw ** must not remain');
  assert.ok(collectText(bubble).includes('COLO_1U_STANDARD'), 'Underscores in plan codes preserved');

  const deduped = dedupeSources([
    { file_name: 'service_plans (SQL) · bang_gia_cloud_vps.pdf', source_page: 3 },
    { file_name: 'service_plans (SQL) · bang_gia_cloud_vps.pdf', source_page: '3' },
    { file_name: 'bang_gia_cloud_vps.pdf', source_page: 3 },
    { file_name: 'bang_gia_cloud_vps.pdf', source_page: 2 }
  ]);
  assert.strictEqual(deduped.length, 2);
  assert.strictEqual(deduped[0].file_name, 'service_plans (SQL) · bang_gia_cloud_vps.pdf');
  assert.strictEqual(deduped[0].source_page, 3);
})();

// Test app.js functions
(() => {
"""
            + app_fns
            + """
  const el = makeEl('div');
  appendChatInline(el, 'Giá **3*100k** và **<script>alert(1)</script>**');
  const strongs = findNodes(el, 'STRONG').map((n) => n.textContent);
  assert.deepStrictEqual(strongs, ['3*100k', '<script>alert(1)</script>']);
  assert.ok(!collectTags(el).includes('SCRIPT'));

  const appBubble = makeEl('div');
  const appMd = [
    'Hiện tại **168winwin** có **4 gói Cloud VPS**:',
    '1. **SSD Cloud VPS A** (`VPS_A`): 86.000 ₫/tháng',
    '2. **<img src=x onerror=alert(1)>** với `COLO_1U`',
    '',
    '| Gói | Giá |',
    '| --- | --- |',
    '| **VPS A** | `86.000` |',
  ].join('\\n');
  renderChatAnswer(appBubble, appMd);
  const appStrongs = findNodes(appBubble, 'STRONG').map((n) => n.textContent);
  assert.deepStrictEqual(appStrongs, ['168winwin', '4 gói Cloud VPS', 'SSD Cloud VPS A', '<img src=x onerror=alert(1)>', 'VPS A']);
  const appCodes = findNodes(appBubble, 'CODE').map((n) => n.textContent);
  assert.deepStrictEqual(appCodes, ['VPS_A', 'COLO_1U', '86.000']);
  assert.strictEqual(findNodes(appBubble, 'TABLE').length, 1);
  assert.strictEqual(findNodes(appBubble, 'OL').length, 1);
  assert.ok(!collectTags(appBubble).includes('IMG'), 'XSS tag must never be created in app.js');
  assert.ok(!collectText(appBubble).includes('**'), 'Raw ** must not remain in app.js');

  const deduped = dedupeChatSources([
    { file_name: 'bang_gia_cloud_vps.pdf', source_page: 3 },
    { file_name: 'service_plans (SQL) · bang_gia_cloud_vps.pdf', source_page: 3 }
  ]);
  assert.strictEqual(deduped.length, 1);
  assert.strictEqual(deduped[0].file_name, 'service_plans (SQL) · bang_gia_cloud_vps.pdf');
})();
console.log('JS_VERIFY_OK');
"""
        )
        proc = subprocess.run(
            ["node", "-e", node_script],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=f"Node verification failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}")
        self.assertIn("JS_VERIFY_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
