from __future__ import annotations

import ast
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import requests

import backend.core.fast_cache as fast_cache
import backend.database.connection as db_conn
import backend.services.chat_service as chat_service
from backend.core.context_manager import CustomerContext
from backend.core.dialogue_manager import DialogueAction, DialogueDecision, decide_action
from backend.core.fast_cache import get_cached_ollama_tags
from backend.core.response_generator import _probe_ollama_tags, generate_contextual_response
from backend.core.response_validator import _extract_monetary_values, validate_response
from backend.database.connection import _PooledConnection, register_pgvector
from backend.nlp import UNKNOWN_VALUE, classify_intent, extract_entities
from backend.rag.retriever import retrieve
from backend.services.sql_service import get_all_service_plans
from backend.tests import InMemoryPostgres, load_seed_service_plans, patched_postgres

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = PROJECT_ROOT / "backend"
TESTS_ROOT = BACKEND_ROOT / "tests"

_DB_ENTRYPOINTS = frozenset(
    {
        "process_chat_message",
        "decide_action",
        "validate_response",
        "load_context",
        "update_context_from_turn",
        "maybe_summarize_history",
        "persist_dialogue_action",
        "record_unmet_service_note",
        "try_query_service_plans_sql",
        "get_all_service_plans",
        "retrieve",
        "ingest_rag_document",
        "sync_missing_embeddings",
        "sync_datacenter_rag_document",
        "LocalASGITestClient",
    }
)

_ALLOWLISTED_LIVE_TESTS = frozenset(
    {
        "test_optional_live_postgresql_round_trip",
        "test_live_non_mock_rag_datacenter_pending_options_and_long_memory",
    }
)


class _WeakrefDummyRawConn:
    """Minimal weakref-able raw DB connection stub for _PooledConnection tests."""

    def __init__(self, rows: list[tuple] | None = None) -> None:
        self.closed = False
        self._rows = list(rows or [])

    def cursor(self):
        rows = list(self._rows)

        class _Cur:
            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return False

            def execute(self, *_a, **_kw):
                return None

            def fetchall(self):
                return rows

        return _Cur()

    def rollback(self) -> None:
        return None

    def close(self) -> None:
        return None


def _make_requests_response(payload: dict) -> MagicMock:
    resp = MagicMock(status_code=200)
    resp.raise_for_status = lambda: None
    resp.json = lambda: payload
    return resp


def _is_patch_for_get_connection(call_node: ast.Call) -> bool:
    func = call_node.func
    is_patch = False
    is_patch_object = False
    if isinstance(func, ast.Name) and func.id == "patch":
        is_patch = True
    elif isinstance(func, ast.Attribute) and func.attr == "patch":
        is_patch = True
    elif isinstance(func, ast.Attribute) and func.attr == "object":
        if isinstance(func.value, ast.Name) and func.value.id == "patch":
            is_patch_object = True
        elif isinstance(func.value, ast.Attribute) and func.value.attr == "patch":
            is_patch_object = True

    if is_patch and call_node.args:
        arg0 = call_node.args[0]
        if isinstance(arg0, ast.Constant) and isinstance(arg0.value, str):
            return "get_connection" in arg0.value
    if is_patch_object and len(call_node.args) >= 2:
        arg1 = call_node.args[1]
        if isinstance(arg1, ast.Constant) and isinstance(arg1.value, str):
            return arg1.value == "get_connection"
    return False


def _with_item_isolates_db(ctx_expr: ast.AST) -> bool:
    for node in ast.walk(ctx_expr):
        if isinstance(node, ast.Call):
            f = node.func
            if (isinstance(f, ast.Name) and f.id == "patched_postgres") or (
                isinstance(f, ast.Attribute) and f.attr == "patched_postgres"
            ):
                return True
            if _is_patch_for_get_connection(node):
                return True
    return False


def _call_target_name(call_node: ast.Call) -> str | None:
    if isinstance(call_node.func, ast.Name):
        return call_node.func.id
    if isinstance(call_node.func, ast.Attribute):
        return call_node.func.attr
    return None


def _find_unisolated_db_calls(
    node: ast.AST,
    in_db_isolation: bool = False,
    hits: list[tuple[int, str]] | None = None,
) -> list[tuple[int, str]]:
    if hits is None:
        hits = []

    if isinstance(node, (ast.With, ast.AsyncWith)):
        isolated = in_db_isolation or any(_with_item_isolates_db(item.context_expr) for item in node.items)
        for item in node.items:
            _find_unisolated_db_calls(item.context_expr, in_db_isolation, hits)
        for stmt in node.body:
            _find_unisolated_db_calls(stmt, isolated, hits)
        return hits

    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        # Nested defs/classes are inspected separately at their own scope
        return hits

    if isinstance(node, ast.Call):
        name = _call_target_name(node)
        if name in _DB_ENTRYPOINTS and not in_db_isolation:
            hits.append((getattr(node, "lineno", 0), name))

    for child in ast.iter_child_nodes(node):
        _find_unisolated_db_calls(child, in_db_isolation, hits)
    return hits


class TestIsolationAndGuardrails(unittest.TestCase):
    # ------------------------------------------------------------------
    # R2.1 — register_vector(_PooledConnection) & pgvector RAG retrieval
    # ------------------------------------------------------------------
    def test_register_pgvector_unwraps_pooled_connection_and_is_idempotent(self) -> None:
        raw_conn = _WeakrefDummyRawConn()
        sig = ("fake-pg-host", 0, "fake_db", "user", "pass")
        pooled_conn = _PooledConnection(raw_conn, sig)

        with patch("pgvector.psycopg.register_vector") as mock_register_vector:
            register_pgvector(pooled_conn)
            register_pgvector(pooled_conn)

        self.assertEqual(mock_register_vector.call_count, 1)
        self.assertIs(mock_register_vector.call_args.args[0], raw_conn)
        self.assertTrue(
            all(call.args[0] is not pooled_conn for call in mock_register_vector.call_args_list)
        )

    def test_retriever_pgvector_path_unwraps_pooled_connection_without_typeerror(self) -> None:
        fake_raw_conn = _WeakrefDummyRawConn(rows=[(1, "doc.pdf", 0, 1, "OpenStack CEPH content", 0.91)])
        sig = ("fake-pg-host", 0, "fake_db", "user", "pass")
        seen_reg_args: list[object] = []

        def fake_register_vector(arg) -> None:
            if isinstance(arg, _PooledConnection):
                raise TypeError("register_vector received _PooledConnection wrapper instead of raw connection")
            seen_reg_args.append(arg)

        def fake_get_connection():
            return _PooledConnection(fake_raw_conn, sig)

        with (
            patched_postgres(),
            patch("backend.rag.retriever.get_connection", side_effect=fake_get_connection),
            patch("backend.rag.retriever._detect_pgvector_column", return_value=True),
            patch("backend.rag.retriever.create_embedding", return_value=[0.01] * 1024),
            patch("pgvector.psycopg.register_vector", side_effect=fake_register_vector),
        ):
            res = retrieve("OpenStack")

        self.assertEqual(res["status"], "success")
        self.assertEqual(len(res["sources"]), 1)
        self.assertEqual(res["sources"][0]["file_name"], "doc.pdf")
        self.assertEqual(res["sources"][0]["similarity"], 0.91)
        self.assertEqual(len(seen_reg_args), 1)
        self.assertIs(seen_reg_args[0], fake_raw_conn)

    def test_ast_no_direct_register_vector_outside_connection_module(self) -> None:
        offenders: list[str] = []
        for py_path in sorted(BACKEND_ROOT.rglob("*.py")):
            rel = py_path.relative_to(PROJECT_ROOT).as_posix()
            if rel == "backend/database/connection.py" or rel.startswith("backend/tests/"):
                continue
            tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=rel)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if "register_vector" in alias.name:
                            offenders.append(f"{rel}:{node.lineno} import {alias.name}")
                elif isinstance(node, ast.ImportFrom):
                    for alias in node.names:
                        if alias.name == "register_vector":
                            offenders.append(f"{rel}:{node.lineno} from {node.module} import register_vector")
                elif isinstance(node, ast.Call):
                    if _call_target_name(node) == "register_vector":
                        offenders.append(f"{rel}:{node.lineno} call register_vector()")

        self.assertEqual(offenders, [], msg=f"Direct register_vector usage found: {offenders}")

    # ------------------------------------------------------------------
    # R2.2 — Production caches isolated across monkeypatched unit tests
    # ------------------------------------------------------------------
    def test_get_cached_ollama_tags_bypasses_cache_when_requests_get_monkeypatched(self) -> None:
        with patched_postgres():
            # Seed _TAGS_CACHE as if an earlier real probe cached a stale model list
            with fast_cache._TAGS_LOCK:
                fast_cache._TAGS_CACHE.update(
                    {
                        "models": ["stale-model:1b"],
                        "ts": 1e12,
                        "get_id": id(requests.get),
                        "probe_id": id(_probe_ollama_tags),
                    }
                )

            with patch(
                "requests.get",
                return_value=_make_requests_response({"models": [{"name": "qwen2.5:7b"}]}),
            ):
                first = get_cached_ollama_tags(_probe_ollama_tags)

            with patch(
                "requests.get",
                return_value=_make_requests_response({"models": [{"name": "qwen2.5:14b"}]}),
            ):
                second = get_cached_ollama_tags(_probe_ollama_tags)

        self.assertEqual(first, ["qwen2.5:7b"])
        self.assertEqual(second, ["qwen2.5:14b"])

    def test_chat_response_cache_isolated_across_monkeypatched_requests_and_db(self) -> None:
        rag_doc = {
            "status": "success",
            "sources": [
                {
                    "chunk_id": 1,
                    "file_name": "infra.pdf",
                    "source_page": 1,
                    "text": "Hạ tầng 168winwin sử dụng OpenStack và CEPH Storage.",
                    "similarity": 0.91,
                }
            ],
        }
        question = "Hạ tầng dùng công nghệ OpenStack phải không?"

        def _make_prod_tagged_handlers(answer_text: str):
            def fake_get(*_a, **_kw):
                return _make_requests_response({"models": [{"name": "qwen2.5:7b"}]})

            def fake_post(*_a, **_kw):
                return _make_requests_response({"message": {"content": answer_text}})

            fake_get.__module__ = "requests.api"
            fake_post.__module__ = "requests.api"
            return fake_get, fake_post

        fake_get_a, fake_post_a = _make_prod_tagged_handlers("Trả lời A: Hệ thống dùng OpenStack.")
        fake_get_b, fake_post_b = _make_prod_tagged_handlers("Trả lời B: Hệ thống dùng OpenStack và CEPH.")

        with (
            patched_postgres(),
            patch("backend.services.chat_service.retrieve", return_value=rag_doc),
            patch("requests.get", new=fake_get_a),
            patch("requests.post", new=fake_post_a),
        ):
            res_a = chat_service.process_chat_message("web-" + "a1" * 24, question)
            self.assertIn("Trả lời A", res_a["reply"])

            # Re-patching requests.post inside the same patched_postgres() must also NOT return stale Answer A
            with patch("requests.post", new=fake_post_b):
                res_b_same_ctx = chat_service.process_chat_message("web-" + "a2" * 24, question)
                self.assertIn("Trả lời B", res_b_same_ctx["reply"])
                self.assertFalse(res_b_same_ctx["retrievalMode"].endswith("-cache"))

        # Fresh patched_postgres() with a new requests.post returning Answer B must never hit Answer A
        with (
            patched_postgres(),
            patch("backend.services.chat_service.retrieve", return_value=rag_doc),
            patch("requests.get", new=fake_get_b),
            patch("requests.post", new=fake_post_b),
        ):
            res_b_fresh_ctx = chat_service.process_chat_message("web-" + "a3" * 24, question)
            self.assertIn("Trả lời B", res_b_fresh_ctx["reply"])
            self.assertFalse(res_b_fresh_ctx["retrievalMode"].endswith("-cache"))

    def test_sql_plans_and_rag_caches_isolated_across_patched_postgres_contexts(self) -> None:
        emb_unit = [1.0] + [0.0] * 1023

        with patched_postgres() as db1:
            for row in db1.tables["service_plans"]:
                if row["plan_code"] == "VPS_A":
                    row["price_vnd"] = 999000
            db1.tables["rag_documents"].append(
                {
                    "document_id": 1,
                    "file_name": "ctx1.txt",
                    "status": "approved",
                    "uploaded_by": "admin",
                    "total_chunks": 1,
                }
            )
            db1.tables["rag_chunks"].append(
                {
                    "chunk_id": 1,
                    "document_id": 1,
                    "chunk_index": 0,
                    "source_page": 1,
                    "chunk_content": "context1-unique-chunk",
                    "embedding_json": list(emb_unit),
                }
            )

            plans1 = {p["plan_code"]: p for p in get_all_service_plans()}
            self.assertEqual(plans1["VPS_A"]["price_vnd"], 999000)

            with patch("backend.rag.retriever.create_embedding", return_value=emb_unit):
                rag1 = retrieve("OpenStack context1")
            self.assertEqual(rag1["status"], "success")
            self.assertEqual(rag1["sources"][0]["text"], "context1-unique-chunk")

        with patched_postgres() as db2:
            plans2 = {p["plan_code"]: p for p in get_all_service_plans()}
            self.assertEqual(plans2["VPS_A"]["price_vnd"], 86000)

            db2.tables["rag_documents"].append(
                {
                    "document_id": 1,
                    "file_name": "ctx2.txt",
                    "status": "approved",
                    "uploaded_by": "admin",
                    "total_chunks": 1,
                }
            )
            db2.tables["rag_chunks"].append(
                {
                    "chunk_id": 1,
                    "document_id": 1,
                    "chunk_index": 0,
                    "source_page": 1,
                    "chunk_content": "context2-unique-chunk",
                    "embedding_json": list(emb_unit),
                }
            )
            with patch("backend.rag.retriever.create_embedding", return_value=emb_unit):
                rag2 = retrieve("OpenStack context1")
            self.assertEqual(rag2["status"], "success")
            self.assertEqual(rag2["sources"][0]["text"], "context2-unique-chunk")

    def test_fast_sql_deterministic_bypassed_when_requests_post_monkeypatched(self) -> None:
        plans = load_seed_service_plans()
        vps_b = next(p for p in plans if p["plan_code"] == "VPS_B")
        msg = "Giá gói SSD Cloud VPS B bao nhiêu?"

        with patched_postgres():
            ctx = CustomerContext(session_id="sid-fast-bypass", session_token="web-" + "b1" * 24)
            intent = classify_intent(msg)
            entities = extract_entities(msg)
            decision = decide_action(msg, ctx, intent, entities)
            self.assertEqual(decision.action, DialogueAction.QUERY_DATABASE)

            with patch("requests.post") as mock_post:
                mock_post.return_value = _make_requests_response(
                    {"message": {"content": "Mocked Ollama SQL response: 180.000 ₫/tháng."}}
                )
                self.assertNotEqual(getattr(requests.post, "__module__", ""), "requests.api")
                out = generate_contextual_response(
                    message=msg,
                    ctx=ctx,
                    intent=intent,
                    entities=entities,
                    decision=decision,
                    sql_plans=[vps_b],
                    rag_sources=[],
                    available_models=["qwen2.5:7b"],
                )

            self.assertTrue(mock_post.called)
            self.assertEqual(out.generation_method, "ollama")
            self.assertIn("Mocked Ollama SQL response", out.answer)

    # ------------------------------------------------------------------
    # R2.3 — Circular imports across retriever.py, sql_service.py, core/__init__.py
    # ------------------------------------------------------------------
    def test_multi_order_fresh_subprocess_imports_no_circular_errors(self) -> None:
        import_orders = [
            "import backend.core",
            "from backend.core import ContextManager, DialogueAction, ResponseGenerator, ResponseValidator",
            "import backend.rag.retriever; import backend.services.sql_service; import backend.core",
            "import backend.core; import backend.services.sql_service; import backend.rag.retriever",
            "import backend.services.chat_service; import backend.main",
        ]
        for stmt in import_orders:
            with self.subTest(stmt=stmt):
                proc = subprocess.run(
                    [sys.executable, "-c", stmt],
                    cwd=str(PROJECT_ROOT),
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(
                    proc.returncode,
                    0,
                    msg=f"Import order failed ({stmt}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
                )
                self.assertNotIn("Traceback", proc.stderr, msg=f"Traceback on {stmt}: {proc.stderr}")
                self.assertEqual(proc.stderr.strip(), "", msg=f"Unexpected stderr on {stmt}: {proc.stderr}")

    def test_ast_core_init_lazy_exports_and_no_upward_imports(self) -> None:
        core_init_path = BACKEND_ROOT / "core" / "__init__.py"
        core_tree = ast.parse(core_init_path.read_text(encoding="utf-8"), filename=str(core_init_path))

        has_getattr = any(
            isinstance(node, ast.FunctionDef) and node.name == "__getattr__"
            for node in core_tree.body
        )
        self.assertTrue(has_getattr, msg="backend/core/__init__.py must define __getattr__ for lazy exports")

        forbidden_core_submodules = {
            "context_manager",
            "dialogue_manager",
            "response_generator",
            "response_validator",
        }
        for node in core_tree.body:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    for mod in forbidden_core_submodules:
                        self.assertNotIn(mod, alias.name, msg=f"Top-level eager import in core/__init__.py: {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                mod_name = node.module or ""
                for mod in forbidden_core_submodules:
                    self.assertNotIn(mod, mod_name, msg=f"Top-level eager import in core/__init__.py: {mod_name}")
                    for alias in node.names:
                        self.assertNotEqual(
                            alias.name, mod, msg=f"Top-level eager import in core/__init__.py: {alias.name}"
                        )

        forbidden_upward = (
            "chat_service",
            "context_manager",
            "dialogue_manager",
            "backend.main",
        )
        for rel_path in ("backend/rag/retriever.py", "backend/services/sql_service.py"):
            fpath = PROJECT_ROOT / rel_path
            tree = ast.parse(fpath.read_text(encoding="utf-8"), filename=rel_path)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        for bad in forbidden_upward:
                            self.assertNotIn(bad, alias.name, msg=f"Forbidden upward import in {rel_path}: {alias.name}")
                elif isinstance(node, ast.ImportFrom):
                    mod_name = node.module or ""
                    for bad in forbidden_upward:
                        self.assertNotIn(bad, mod_name, msg=f"Forbidden upward import in {rel_path}: {mod_name}")
                    if mod_name == "backend":
                        for alias in node.names:
                            self.assertNotEqual(
                                alias.name,
                                "main",
                                msg=f"Forbidden upward import in {rel_path}: from backend import main",
                            )

    # ------------------------------------------------------------------
    # R2.5 Addendum — response_validator.py ticket-code monetary bug
    # ------------------------------------------------------------------
    def test_extract_monetary_values_ignores_ticket_codes_and_preserves_ranges(self) -> None:
        self.assertEqual(
            _extract_monetary_values("Đã ghi nhận phiếu TKT-B9460D và TKT-12345D và ESC-99999K"),
            set(),
        )
        self.assertEqual(
            _extract_monetary_values("Giá 500k-1tr và ~500k"),
            {500_000, 1_000_000},
        )
        self.assertEqual(_extract_monetary_values("Giá 500.000đ"), {500_000})

        with patched_postgres():
            ctx = CustomerContext(
                session_id="sid-tkt-val",
                session_token="web-" + "c1" * 24,
                technical_requirements={"cpu": UNKNOWN_VALUE},
            )
            d_ticket = DialogueDecision(
                action=DialogueAction.CREATE_SUPPORT_TICKET,
                reason="test",
                confidence=0.95,
                requires_ticket_write=True,
                ticket_type="support_ticket",
                action_status={"persisted": True, "ticketCode": "TKT-B9460D"},
            )
            res = validate_response(
                user_message="Tạo phiếu hỗ trợ giúp tôi",
                draft_answer="Đã ghi nhận yêu cầu hỗ trợ của bạn (Mã phiếu: TKT-B9460D).",
                ctx=ctx,
                decision=d_ticket,
                sql_plans=[],
                rag_sources=[],
            )
            self.assertTrue(res.is_valid, msg=f"Unexpected violations: {res.violations}")
            self.assertFalse(res.replaced)
            self.assertNotIn("ungrounded_price", res.violations)

    # ------------------------------------------------------------------
    # R2.6 — Unit tests never touch real PostgreSQL DB (AST + Runtime)
    # ------------------------------------------------------------------
    def test_ast_all_get_connection_modules_covered_by_patched_postgres(self) -> None:
        tests_init = TESTS_ROOT / "__init__.py"
        init_tree = ast.parse(tests_init.read_text(encoding="utf-8"), filename=str(tests_init))

        patched_targets: set[str] = set()
        for node in init_tree.body:
            if isinstance(node, ast.FunctionDef) and node.name == "patched_postgres":
                for sub in ast.walk(node):
                    if isinstance(sub, ast.Assign):
                        for tgt in sub.targets:
                            if isinstance(tgt, ast.Name) and tgt.id == "targets" and isinstance(sub.value, ast.List):
                                for elt in sub.value.elts:
                                    if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                                        patched_targets.add(elt.value)

        self.assertTrue(patched_targets, msg="Could not extract targets from patched_postgres()")

        missing_modules: list[str] = []
        for py_path in sorted(BACKEND_ROOT.rglob("*.py")):
            rel = py_path.relative_to(PROJECT_ROOT).as_posix()
            if rel == "backend/database/connection.py" or rel.startswith("backend/tests/"):
                continue
            tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=rel)
            imports_get_conn = False
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module == "backend.database.connection":
                    if any(alias.name == "get_connection" for alias in node.names):
                        imports_get_conn = True
                        break
            if imports_get_conn:
                mod_name = rel[:-3].replace("/", ".")
                expected_target = f"{mod_name}.get_connection"
                if expected_target not in patched_targets:
                    missing_modules.append(expected_target)

        self.assertEqual(
            missing_modules,
            [],
            msg=f"Modules importing get_connection missing from patched_postgres() targets: {missing_modules}",
        )

    def test_ast_unit_tests_isolate_db_entrypoints(self) -> None:
        test_files = [BACKEND_ROOT / "test_nlu.py", *sorted(TESTS_ROOT.glob("test_*.py"))]
        violations: list[str] = []

        for py_path in test_files:
            rel = py_path.relative_to(PROJECT_ROOT).as_posix()
            tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=rel)

            for node in ast.walk(tree):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                if node.name in _ALLOWLISTED_LIVE_TESTS:
                    continue

                # Check if function decorator patches get_connection
                decorated_with_gc_patch = any(_is_patch_for_get_connection(d) for d in node.decorator_list if isinstance(d, ast.Call))
                if decorated_with_gc_patch:
                    continue

                for stmt in node.body:
                    for lineno, ep_name in _find_unisolated_db_calls(stmt, in_db_isolation=False):
                        violations.append(f"{rel}:{lineno} ({node.name}) calls {ep_name}() outside patched_postgres/get_connection mock")

        self.assertEqual(
            violations,
            [],
            msg="Unisolated DB entrypoint calls found in unit tests:\n" + "\n".join(violations),
        )

    def test_runtime_poison_pill_subprocess_zero_real_db_connections(self) -> None:
        if os.getenv("SKIP_DB_GUARD_SUBPROCESS") == "1":
            self.skipTest("Inside poison-pill subprocess guard")

        runner_code = """
import sys
import unittest
import psycopg
import backend.database.connection as db_conn

def _poison(*_args, **_kwargs):
    raise AssertionError("Unit test attempted real PostgreSQL connection!")

psycopg.connect = _poison
db_conn._open_raw_connection = _poison
db_conn.ensure_local_postgresql_started = lambda: False

loader = unittest.TestLoader()
suite = unittest.TestSuite()
suite.addTests(loader.loadTestsFromName("backend.test_nlu"))
suite.addTests(loader.discover(start_dir="backend/tests", top_level_dir="."))
result = unittest.TextTestRunner(verbosity=1).run(suite)
sys.exit(0 if result.wasSuccessful() else 1)
""".strip()

        env = os.environ.copy()
        env["RUN_LIVE_DB_TESTS"] = "0"
        env["SKIP_DB_GUARD_SUBPROCESS"] = "1"

        proc = subprocess.run(
            [sys.executable, "-c", runner_code],
            cwd=str(PROJECT_ROOT),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            proc.returncode,
            0,
            msg=f"Poison-pill DB isolation subprocess failed!\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
        )


if __name__ == "__main__":
    unittest.main()
