from __future__ import annotations

import asyncio
import copy
import csv
import json
import os
import re
from contextlib import contextmanager
from datetime import datetime, timezone
from http.cookies import SimpleCookie
from pathlib import Path
from typing import Any
from unittest.mock import patch

import psycopg
from psycopg.rows import dict_row

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SERVICE_PLANS_CSV = PROJECT_ROOT / "data" / "rag_seed" / "service_plans.csv"


def load_seed_service_plans() -> list[dict[str, Any]]:
    plans: list[dict[str, Any]] = []
    with SERVICE_PLANS_CSV.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            plans.append(
                {
                    "plan_code": row["plan_code"],
                    "service_category": row["service_category"],
                    "plan_name": row["plan_name"],
                    "price_vnd": int(row["price_vnd"]) if row.get("price_vnd") not in (None, "") else None,
                    "cpu_model": row["cpu_model"] or None,
                    "vcpu": int(row["vcpu"]) if row["vcpu"] else None,
                    "gpu_model": row.get("gpu_model") or None,
                    "ram_base_gb": float(row["ram_base_gb"]) if row["ram_base_gb"] else None,
                    "ram_bonus_gb": float(row["ram_bonus_gb"]) if row["ram_bonus_gb"] else 0.0,
                    "storage_gb": int(row["storage_gb"]) if row["storage_gb"] else None,
                    "bandwidth": row.get("bandwidth") or None,
                    "service_details": row["service_details"] or None,
                    "promotion": row["promotion"] or None,
                    "source_page": int(row["source_page"]),
                }
            )
    return plans


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _strip_cast(expr: str) -> str:
    return re.sub(r"::[a-zA-Z0-9_\[\]]+", "", expr).strip()


def _split_top_level(text: str, sep: str = ",") -> list[str]:
    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    in_quote = False
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "'":
            if in_quote and i + 1 < len(text) and text[i + 1] == "'":
                buf.append("''")
                i += 2
                continue
            in_quote = not in_quote
            buf.append(ch)
        elif not in_quote:
            if ch == "(":
                depth += 1
                buf.append(ch)
            elif ch == ")":
                depth = max(0, depth - 1)
                buf.append(ch)
            elif depth == 0 and text.startswith(sep, i):
                parts.append("".join(buf).strip())
                buf = []
                i += len(sep)
                continue
            else:
                buf.append(ch)
        else:
            buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail or parts:
        parts.append(tail)
    return parts


def _consume_expr_value(expr: str, params_iter, row: dict[str, Any] | None = None, excluded: dict[str, Any] | None = None) -> Any:
    raw = _strip_cast(expr)
    upper = raw.upper()
    if raw == "%s":
        val = next(params_iter)
        return val
    if upper == "NULL":
        return None
    if upper == "TRUE":
        return True
    if upper == "FALSE":
        return False
    if upper in ("NOW()", "CURRENT_TIMESTAMP"):
        return _now_iso()
    if upper.startswith("EXCLUDED.") and excluded is not None:
        col = raw.split(".", 1)[1].strip()
        return excluded.get(col)
    if upper.startswith("COALESCE(") and raw.endswith(")"):
        inner = raw[len("COALESCE("):-1]
        args = _split_top_level(inner)
        vals = [_consume_expr_value(a, params_iter, row=row, excluded=excluded) for a in args]
        for v in vals:
            if v is not None:
                return v
        return None
    if upper.startswith("GREATEST(") and raw.endswith(")"):
        inner = raw[len("GREATEST("):-1]
        args = _split_top_level(inner)
        vals = [_consume_expr_value(a, params_iter, row=row, excluded=excluded) for a in args]
        non_null = [v for v in vals if v is not None]
        if not non_null:
            return None
        try:
            return max(int(v) if isinstance(v, (int, float, str)) and str(v).lstrip("-").isdigit() else v for v in non_null)
        except Exception:
            return max(non_null, key=lambda x: str(x))
    if upper.startswith("NULLIF(") and raw.endswith(")"):
        inner = raw[len("NULLIF("):-1]
        args = _split_top_level(inner)
        if len(args) == 2:
            v1 = _consume_expr_value(args[0], params_iter, row=row, excluded=excluded)
            v2 = _consume_expr_value(args[1], params_iter, row=row, excluded=excluded)
            return None if v1 == v2 else v1
    if raw.startswith("'") and raw.endswith("'"):
        s = raw[1:-1].replace("''", "'")
        if "::jsonb" in expr.lower():
            try:
                return json.loads(s)
            except Exception:
                return s
        return s
    if re.fullmatch(r"-?\d+", raw):
        return int(raw)
    if re.fullmatch(r"-?\d+\.\d+", raw):
        return float(raw)
    if row is not None and re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_.]*", raw):
        col = raw.split(".")[-1].strip()
        return row.get(col)
    return raw


def _normalize_json_val(val: Any) -> Any:
    if isinstance(val, str):
        stripped = val.strip()
        if (stripped.startswith("{") and stripped.endswith("}")) or (
            stripped.startswith("[") and stripped.endswith("]")
        ):
            try:
                return json.loads(stripped)
            except Exception:
                return val
    return val


class InMemoryPostgres:
    """Thread-safe lightweight in-memory PostgreSQL emulator for black-box tests."""

    def __init__(self) -> None:
        self.tables: dict[str, list[dict[str, Any]]] = {
            "service_plans": load_seed_service_plans(),
            "customer_profiles": [],
            "conversation_sessions": [],
            "chat_messages": [],
            "support_tickets": [],
            "contact_leads": [],
            "rag_documents": [],
            "rag_chunks": [],
            "admin_users": [],
            "newsletter_subscribers": [],
            "unmet_service_notes": [],
            "customer_contracts": [],
            "ai_logs": [],
            "ai_feedback": [],
            "ai_evaluations": [],
        }
        self._identities: dict[str, int] = {
            "chat_messages": 1,
            "support_tickets": 1,
            "contact_leads": 1,
            "rag_documents": 1,
            "rag_chunks": 1,
            "admin_users": 1,
            "newsletter_subscribers": 1,
            "unmet_service_notes": 1,
            "customer_contracts": 1,
            "ai_logs": 1,
            "ai_feedback": 1,
            "ai_evaluations": 1,
        }
        self._unique_cols: dict[str, list[str]] = {
            "service_plans": ["plan_code", "plan_name"],
            "customer_profiles": ["profile_id", "primary_phone", "primary_email"],
            "conversation_sessions": ["session_id", "session_token"],
            "support_tickets": ["ticket_code"],
            "contact_leads": ["ticket_code"],
            "newsletter_subscribers": ["email"],
        }
        self._json_cols = {
            "interested_services",
            "technical_requirements",
            "topic_history",
            "context_state",
            "context_snapshot",
            "cited_sources",
            "embedding_json",
            "details_json",
            "phase_timings",
        }
        self._defaults: dict[str, dict[str, Any]] = {
            "customer_profiles": {
                "customer_type": "chưa xác định",
                "technical_level": "chưa xác định",
                "active_service": "chưa xác định",
                "interested_services": [],
                "budget_text": "chưa xác định",
                "budget_vnd": None,
                "technical_requirements": {},
                "topic_history": {},
            },
            "conversation_sessions": {
                "profile_id": None,
                "context_state": {},
                "summary_text": "",
                "summary_through_message_id": 0,
                "updated_at": None,
            },
            "support_tickets": {
                "priority": "normal",
                "status": "open",
                "customer_name": "Khách hàng từ Live Chat",
                "context_snapshot": {},
                "assigned_team": "CSKH",
            },
            "contact_leads": {
                "admin_note": "",
                "status": "new",
            },
        }

    def get_connection(self):
        return _FakeConnection(self)

    def _next_id(self, table: str) -> int:
        val = self._identities.get(table, 1)
        self._identities[table] = val + 1
        return val

    def execute(self, sql: str, params: Any = None, row_factory=None) -> tuple[list[Any], int]:
        cleaned = re.sub(r"--[^\n]*", "", sql).strip().rstrip(";").strip()
        norm = re.sub(r"\s+", " ", cleaned)
        upper = norm.upper()
        param_list = list(params) if params is not None else []
        params_iter = iter(param_list)

        if not norm or upper in ("BEGIN", "COMMIT", "ROLLBACK"):
            return [], 0

        if upper.startswith(("CREATE ", "ALTER ", "DROP ")):
            return [], 0

        if upper == "SELECT 1":
            return [(1,)], 1

        if "INFORMATION_SCHEMA.COLUMNS" in upper:
            return [(False,)], 1

        if "TO_REGCLASS(" in upper:
            return [({"exists_flag": False} if row_factory is dict_row else (False,))], 1

        if "(SELECT COUNT(*) FROM SERVICE_PLANS)" in upper:
            counts = {
                "service_plans": len(self.tables["service_plans"]),
                "rag_documents": len(self.tables["rag_documents"]),
                "approved_documents": sum(1 for d in self.tables["rag_documents"] if d.get("status") == "approved"),
                "rag_chunks": len(self.tables["rag_chunks"]),
                "approved_chunks": len(self.tables["rag_chunks"]),
                "vector_chunks": len(self.tables["rag_chunks"]),
                "conversation_sessions": len(self.tables["conversation_sessions"]),
                "chat_messages": len(self.tables["chat_messages"]),
                "contact_leads": len(self.tables["contact_leads"]),
                "newsletter_subscribers": len(self.tables["newsletter_subscribers"]),
            }
            if row_factory is dict_row:
                return [counts], 1
            return [tuple(counts.values())], 1

        if upper.startswith("INSERT INTO "):
            return self._exec_insert(norm, params_iter, row_factory)
        if upper.startswith("UPDATE "):
            return self._exec_update(norm, params_iter, row_factory)
        if upper.startswith("DELETE FROM "):
            return self._exec_delete(norm, params_iter)
        if upper.startswith("SELECT "):
            return self._exec_select(norm, params_iter, row_factory)

        raise NotImplementedError(f"InMemoryPostgres does not support SQL: {norm}")

    def _format_rows(self, rows: list[dict[str, Any]], cols: list[str], row_factory) -> list[Any]:
        if row_factory is dict_row:
            return [{c: copy.deepcopy(r.get(c)) for c in cols} for r in rows]
        return [tuple(copy.deepcopy(r.get(c)) for c in cols) for r in rows]

    def _check_unique(self, table: str, new_row: dict[str, Any], skip_idx: int | None = None) -> int | None:
        for idx, existing in enumerate(self.tables[table]):
            if skip_idx is not None and idx == skip_idx:
                continue
            for col in self._unique_cols.get(table, []):
                val = new_row.get(col)
                if val is not None and existing.get(col) == val:
                    return idx
        return None

    def _exec_insert(self, sql: str, params_iter, row_factory) -> tuple[list[Any], int]:
        m = re.match(
            r"^INSERT\s+INTO\s+([a-zA-Z0-9_]+)\s*\(([^)]+)\)\s+VALUES\s+(.*?)(?:\s+ON\s+CONFLICT\s+(.*?))?(?:\s+RETURNING\s+(.*))?$",
            sql,
            re.IGNORECASE,
        )
        if not m:
            raise NotImplementedError(f"Unsupported INSERT: {sql}")

        table = m.group(1).lower()
        cols = [c.strip() for c in m.group(2).split(",")]
        values_blob = m.group(3).strip()
        on_conflict = m.group(4)
        returning = m.group(5)

        # Split multiple value tuples: (...), (...)
        tuple_strs = _split_top_level(values_blob, ",")
        inserted_rows: list[dict[str, Any]] = []
        affected = 0

        for t_str in tuple_strs:
            t_str = t_str.strip()
            if t_str.startswith("(") and t_str.endswith(")"):
                t_str = t_str[1:-1]
            exprs = _split_top_level(t_str, ",")
            new_row = copy.deepcopy(self._defaults.get(table, {}))
            for col, expr in zip(cols, exprs):
                val = _consume_expr_value(expr, params_iter)
                if col in self._json_cols:
                    val = _normalize_json_val(val)
                new_row[col] = val

            pk_col = {
                "chat_messages": "message_id",
                "support_tickets": "ticket_id",
                "contact_leads": "lead_id",
                "rag_documents": "document_id",
                "rag_chunks": "chunk_id",
                "newsletter_subscribers": "subscriber_id",
                "unmet_service_notes": "note_id",
                "customer_contracts": "contract_id",
                "ai_logs": "log_id",
                "ai_feedback": "feedback_id",
                "ai_evaluations": "eval_id",
            }.get(table)

            conflict_idx = self._check_unique(table, new_row)
            if conflict_idx is not None:
                if on_conflict:
                    if re.search(r"DO\s+NOTHING", on_conflict, re.IGNORECASE):
                        continue
                    upd_m = re.search(r"DO\s+UPDATE\s+SET\s+(.*)", on_conflict, re.IGNORECASE)
                    if upd_m:
                        target_row = self.tables[table][conflict_idx]
                        assigns = _split_top_level(upd_m.group(1), ",")
                        for assign in assigns:
                            lhs, rhs = assign.split("=", 1)
                            lcol = lhs.strip()
                            val = _consume_expr_value(rhs.strip(), params_iter, row=target_row, excluded=new_row)
                            if lcol in self._json_cols:
                                val = _normalize_json_val(val)
                            target_row[lcol] = val
                        inserted_rows.append(target_row)
                        affected += 1
                        continue
                raise psycopg.errors.UniqueViolation(f"duplicate key value violates unique constraint on {table}")

            if pk_col and pk_col not in new_row:
                new_row[pk_col] = self._next_id(table)
            self.tables[table].append(new_row)
            inserted_rows.append(new_row)
            affected += 1

        if not returning:
            return [], affected

        ret_cols = (
            list(inserted_rows[0].keys())
            if returning.strip() == "*" and inserted_rows
            else [c.strip() for c in returning.split(",")]
        )
        return self._format_rows(inserted_rows, ret_cols, row_factory), affected

    def _eval_where(self, where_sql: str | None, params_iter) -> Any:
        if not where_sql:
            return lambda _row: True

        # Pre-consume %s left-to-right into a structured evaluator
        def parse_or(expr: str):
            parts = self._split_keyword_top_level(expr, "OR")
            if len(parts) > 1:
                fns = [parse_and(p) for p in parts]
                return lambda r: any(fn(r) for fn in fns)
            return parse_and(expr)

        def parse_and(expr: str):
            parts = self._split_keyword_top_level(expr, "AND")
            if len(parts) > 1:
                fns = [parse_atom(p) for p in parts]
                return lambda r: all(fn(r) for fn in fns)
            return parse_atom(expr)

        def parse_atom(expr: str):
            e = expr.strip()
            if e.startswith("(") and e.endswith(")") and self._matching_outer_parens(e):
                return parse_or(e[1:-1])

            if e == "%s":
                bool_val = bool(next(params_iter))
                return (lambda v: lambda _r: v)(bool_val)

            m_null = re.match(r"^([a-zA-Z0-9_.]+)\s+IS\s+(NOT\s+)?NULL$", e, re.IGNORECASE)
            if m_null:
                col = m_null.group(1).split(".")[-1]
                neg = bool(m_null.group(2))
                return (lambda c, n: lambda r: (r.get(c) is not None) if n else (r.get(c) is None))(col, neg)

            m_any = re.match(r"^([a-zA-Z0-9_.]+)\s*=\s*ANY\(\s*%s\s*\)$", e, re.IGNORECASE)
            if m_any:
                col = m_any.group(1).split(".")[-1]
                vals = set(next(params_iter) or [])
                return (lambda c, v: lambda r: r.get(c) in v)(col, vals)

            m_in = re.match(r"^([a-zA-Z0-9_.]+)\s+IN\s*\(([^)]+)\)$", e, re.IGNORECASE)
            if m_in:
                col = m_in.group(1).split(".")[-1]
                items = [_consume_expr_value(x, params_iter) for x in _split_top_level(m_in.group(2), ",")]
                return (lambda c, v: lambda r: r.get(c) in v)(col, set(items))

            m_cmp = re.match(r"^([a-zA-Z0-9_.]+)\s*(=|!=|<>|>=|<=|>|<)\s*(.+)$", e)
            if m_cmp:
                col = m_cmp.group(1).split(".")[-1]
                op = m_cmp.group(2)
                rhs_val = _consume_expr_value(m_cmp.group(3), params_iter)

                def _cmp(r, c=col, o=op, v=rhs_val):
                    lv = r.get(c)
                    if o == "=":
                        return lv == v
                    if o in ("!=", "<>"):
                        return lv != v
                    if lv is None or v is None:
                        return False
                    if o == ">":
                        return lv > v
                    if o == ">=":
                        return lv >= v
                    if o == "<":
                        return lv < v
                    if o == "<=":
                        return lv <= v
                    return False

                return _cmp

            raise NotImplementedError(f"Unsupported WHERE atom: {e}")

        return parse_or(where_sql)

    def _matching_outer_parens(self, s: str) -> bool:
        depth = 0
        in_q = False
        for idx, ch in enumerate(s):
            if ch == "'":
                in_q = not in_q
            elif not in_q:
                if ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
                    if depth == 0 and idx < len(s) - 1:
                        return False
        return depth == 0

    def _split_keyword_top_level(self, text: str, kw: str) -> list[str]:
        parts: list[str] = []
        buf: list[str] = []
        depth = 0
        in_q = False
        i = 0
        kw_re = re.compile(rf"^\s+{kw}\s+", re.IGNORECASE)
        while i < len(text):
            ch = text[i]
            if ch == "'":
                in_q = not in_q
                buf.append(ch)
                i += 1
                continue
            if not in_q:
                if ch == "(":
                    depth += 1
                elif ch == ")":
                    depth = max(0, depth - 1)
                elif depth == 0:
                    m = kw_re.match(text[i:])
                    if m:
                        parts.append("".join(buf).strip())
                        buf = []
                        i += len(m.group(0))
                        continue
            buf.append(ch)
            i += 1
        parts.append("".join(buf).strip())
        return [p for p in parts if p]

    def _exec_update(self, sql: str, params_iter, row_factory) -> tuple[list[Any], int]:
        m = re.match(
            r"^UPDATE\s+([a-zA-Z0-9_]+)(?:\s+[a-zA-Z0-9_]+)?\s+SET\s+(.*?)(?:\s+WHERE\s+(.*?))?(?:\s+RETURNING\s+(.*))?$",
            sql,
            re.IGNORECASE,
        )
        if not m:
            raise NotImplementedError(f"Unsupported UPDATE: {sql}")
        table = m.group(1).lower()
        assigns = _split_top_level(m.group(2), ",")
        where_sql = m.group(3)
        returning = m.group(4)

        # Evaluate SET expressions into lazy updates? Careful: %s in SET come BEFORE %s in WHERE!
        parsed_assigns: list[tuple[str, Any, str]] = []
        for assign in assigns:
            lhs, rhs = assign.split("=", 1)
            lcol = lhs.strip().split(".")[-1]
            rhs_clean = rhs.strip()
            # Pre-consume params for SET in order (preserve raw expr for GREATEST so row column is evaluated per-row)
            if "%s" in rhs_clean:
                upper = _strip_cast(rhs_clean).upper()
                if upper.startswith("GREATEST(") and rhs_clean.rstrip().endswith(")"):
                    inner = _strip_cast(rhs_clean)[len("GREATEST("):-1]
                    args = _split_top_level(inner)
                    resolved_args = [
                        _consume_expr_value(a, params_iter, row={}) if "%s" in a else a
                        for a in args
                    ]
                    parsed_assigns.append((lcol, resolved_args, "greatest"))
                elif upper.startswith("COALESCE("):
                    val = _consume_expr_value(rhs_clean, params_iter, row={})
                    parsed_assigns.append((lcol, val, "coalesce"))
                else:
                    val = _consume_expr_value(rhs_clean, params_iter, row={})
                    parsed_assigns.append((lcol, val, "direct"))
            else:
                parsed_assigns.append((lcol, rhs_clean, "expr"))

        pred = self._eval_where(where_sql, params_iter)
        updated_rows: list[dict[str, Any]] = []
        for row in self.tables[table]:
            if pred(row):
                for lcol, val, mode in parsed_assigns:
                    if mode == "greatest":
                        ev_vals = []
                        for a in val:
                            if isinstance(a, str) and (a.upper().startswith("COALESCE(") or re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_.]*", a)):
                                ev_vals.append(_consume_expr_value(a, iter([]), row=row))
                            else:
                                ev_vals.append(a)
                        non_null = [v for v in ev_vals if v is not None]
                        final_val = max(non_null) if non_null else None
                    elif mode == "coalesce":
                        final_val = val if val is not None else row.get(lcol)
                    elif mode == "direct":
                        final_val = val
                    else:
                        final_val = _consume_expr_value(val, iter([]), row=row)
                    if lcol in self._json_cols:
                        final_val = _normalize_json_val(final_val)
                    row[lcol] = final_val
                updated_rows.append(row)

        if not returning:
            return [], len(updated_rows)
        ret_cols = (
            list(updated_rows[0].keys())
            if returning.strip() == "*" and updated_rows
            else [c.strip() for c in returning.split(",")]
        )
        return self._format_rows(updated_rows, ret_cols, row_factory), len(updated_rows)

    def _exec_delete(self, sql: str, params_iter) -> tuple[list[Any], int]:
        m = re.match(r"^DELETE\s+FROM\s+([a-zA-Z0-9_]+)(?:\s+WHERE\s+(.*))?$", sql, re.IGNORECASE)
        if not m:
            raise NotImplementedError(f"Unsupported DELETE: {sql}")
        table = m.group(1).lower()
        pred = self._eval_where(m.group(2), params_iter)
        before = len(self.tables[table])
        self.tables[table] = [r for r in self.tables[table] if not pred(r)]
        return [], before - len(self.tables[table])

    def _exec_select(self, sql: str, params_iter, row_factory) -> tuple[list[Any], int]:
        m = re.match(
            r"^SELECT\s+(.*?)\s+FROM\s+([a-zA-Z0-9_]+)(?:\s+(?:AS\s+)?([a-zA-Z0-9_]+))?(.*)$",
            sql,
            re.IGNORECASE,
        )
        if not m:
            raise NotImplementedError(f"Unsupported SELECT: {sql}")

        select_cols_raw = m.group(1).strip()
        base_table = m.group(2).lower()
        base_alias = m.group(3)
        if base_alias and base_alias.upper() in ("JOIN", "INNER", "LEFT", "WHERE", "ORDER", "LIMIT"):
            rest = f"{base_alias} {m.group(4)}".strip()
            base_alias = base_table
        else:
            base_alias = base_alias or base_table
            rest = m.group(4).strip()

        # Parse JOINs
        joins: list[tuple[str, str, str, str]] = []
        while True:
            jm = re.match(
                r"^(?:INNER\s+|LEFT\s+)?JOIN\s+([a-zA-Z0-9_]+)(?:\s+(?:AS\s+)?([a-zA-Z0-9_]+))?\s+ON\s+([a-zA-Z0-9_.]+)\s*=\s*([a-zA-Z0-9_.]+)(?:\s+(.*))?$",
                rest,
                re.IGNORECASE,
            )
            if not jm:
                break
            jtable = jm.group(1).lower()
            jalias = jm.group(2) or jtable
            joins.append((jtable, jalias, jm.group(3), jm.group(4)))
            rest = (jm.group(5) or "").strip()

        where_sql = None
        order_sql = None
        limit_val = None

        wm = re.match(r"^WHERE\s+(.*?)(?=\s+ORDER\s+BY|\s+LIMIT|$)(.*)$", rest, re.IGNORECASE)
        if wm:
            where_sql = wm.group(1).strip()
            rest = wm.group(2).strip()

        om = re.match(r"^ORDER\s+BY\s+(.*?)(?=\s+LIMIT|$)(.*)$", rest, re.IGNORECASE)
        if om:
            order_sql = om.group(1).strip()
            rest = om.group(2).strip()

        lm = re.match(r"^LIMIT\s+(%s|\d+)$", rest, re.IGNORECASE)
        raw_lim = lm.group(1) if lm else None

        # Build combined rows
        rows: list[dict[str, Any]] = []
        for r in self.tables[base_table]:
            merged = dict(r)
            for k, v in r.items():
                merged[f"{base_alias}.{k}"] = v
            rows.append(merged)

        for jtable, jalias, left_col, right_col in joins:
            new_rows: list[dict[str, Any]] = []
            for r in rows:
                for jr in self.tables[jtable]:
                    jr_pref = {f"{jalias}.{k}": v for k, v in jr.items()}
                    lv = r.get(left_col, jr_pref.get(left_col))
                    rv = jr_pref.get(right_col, r.get(right_col))
                    if lv is not None and lv == rv:
                        combined = dict(jr)
                        combined.update(r)
                        combined.update(jr_pref)
                        new_rows.append(combined)
            rows = new_rows

        pred = self._eval_where(where_sql, params_iter)
        rows = [r for r in rows if pred(r)]

        if raw_lim is not None:
            limit_val = int(next(params_iter) if raw_lim == "%s" else raw_lim)

        if order_sql:
            order_parts = _split_top_level(order_sql, ",")
            for opart in reversed(order_parts):
                tokens = opart.strip().split()
                ocol = tokens[0]
                desc = len(tokens) > 1 and tokens[1].upper() == "DESC"
                rows.sort(
                    key=lambda r, c=ocol: (r.get(c, r.get(c.split(".")[-1])) is None, r.get(c, r.get(c.split(".")[-1])) or 0)
                    if isinstance(r.get(c, r.get(c.split(".")[-1])), (int, float))
                    else (r.get(c, r.get(c.split(".")[-1])) is None, str(r.get(c, r.get(c.split(".")[-1])) or "")),
                    reverse=desc,
                )

        if limit_val is not None:
            rows = rows[:limit_val]

        # Projection
        if re.match(r"^COUNT\s*\(\s*\*?\s*\)(?:\s+AS\s+([a-zA-Z0-9_]+))?$", select_cols_raw, re.IGNORECASE):
            cm = re.match(r"^COUNT\s*\(\s*\*?\s*\)(?:\s+AS\s+([a-zA-Z0-9_]+))?$", select_cols_raw, re.IGNORECASE)
            alias = cm.group(1) or "count"
            cnt = len(rows)
            if row_factory is dict_row:
                return [{alias: cnt}], 1
            return [(cnt,)], 1

        max_m = re.match(
            r"^(?:COALESCE\s*\(\s*)?MAX\s*\(\s*([a-zA-Z0-9_.]+)\s*\)(?:\s*,\s*([^)]+)\s*\))?(?:\s+AS\s+([a-zA-Z0-9_]+))?$",
            select_cols_raw,
            re.IGNORECASE,
        )
        if max_m:
            col = max_m.group(1).split(".")[-1]
            default_raw = max_m.group(2)
            alias = max_m.group(3) or "max"
            vals = [r.get(col) for r in rows if r.get(col) is not None]
            if vals:
                res_val = max(vals)
            elif default_raw is not None:
                res_val = _consume_expr_value(default_raw.strip(), iter([]))
            else:
                res_val = None
            if row_factory is dict_row:
                return [{alias: res_val}], 1
            return [(res_val,)], 1

        if select_cols_raw == "*" or re.fullmatch(r"[a-zA-Z0-9_]+\.\*", select_cols_raw):
            if select_cols_raw == "*":
                target_keys = list(self.tables[base_table][0].keys()) if self.tables[base_table] else []
                if not target_keys and rows:
                    target_keys = [k for k in rows[0].keys() if "." not in k]
                return self._format_rows(rows, target_keys, row_factory), len(rows)
            prefix = select_cols_raw[:-1]
            out_rows = []
            for r in rows:
                clean = {k[len(prefix):]: copy.deepcopy(v) for k, v in r.items() if k.startswith(prefix)}
                out_rows.append(clean if row_factory is dict_row else tuple(clean.values()))
            return out_rows, len(out_rows)

        proj_cols = _split_top_level(select_cols_raw, ",")
        out_rows = []
        for r in rows:
            proj_dict: dict[str, Any] = {}
            proj_tuple: list[Any] = []
            for pcol in proj_cols:
                am = re.match(r"^(.*?)\s+AS\s+([a-zA-Z0-9_]+)$", pcol, re.IGNORECASE)
                if am:
                    src, alias = am.group(1).strip(), am.group(2).strip()
                else:
                    src = pcol.strip()
                    alias = src.split(".")[-1]
                val = copy.deepcopy(r.get(src, r.get(src.split(".")[-1])))
                proj_dict[alias] = val
                proj_tuple.append(val)
            out_rows.append(proj_dict if row_factory is dict_row else tuple(proj_tuple))
        return out_rows, len(out_rows)


class _FakeCursor:
    def __init__(self, db: InMemoryPostgres, row_factory=None) -> None:
        self._db = db
        self._row_factory = row_factory
        self._results: list[Any] = []
        self._idx = 0
        self.rowcount = 0

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, sql: str, params=None):
        rows, count = self._db.execute(sql, params, row_factory=self._row_factory)
        self._results = rows
        self._idx = 0
        self.rowcount = count
        return self

    def fetchone(self):
        if self._idx >= len(self._results):
            return None
        row = self._results[self._idx]
        self._idx += 1
        return row

    def fetchall(self):
        rest = self._results[self._idx :]
        self._idx = len(self._results)
        return rest


class _FakeConnection:
    def __init__(self, db: InMemoryPostgres) -> None:
        self._db = db

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def cursor(self, row_factory=None):
        return _FakeCursor(self._db, row_factory=row_factory)

    def commit(self):
        return None

    def rollback(self):
        return None


def _reset_runtime_caches_and_state() -> None:
    import backend.core.context_manager as context_manager
    import backend.core.fast_cache as fast_cache
    import backend.database.connection as db_conn
    import backend.database.migrations as migrations
    import backend.services.chat_service as chat_service

    db_conn._DB_DOWN_UNTIL = 0.0

    fast_cache.CHAT_RESPONSE_CACHE.clear()
    fast_cache.SQL_PLANS_CACHE.clear()
    fast_cache.RAG_RETRIEVAL_CACHE.clear()
    fast_cache.EMBEDDING_CACHE.clear()

    with fast_cache._TAGS_LOCK:
        fast_cache._TAGS_CACHE.update(
            {
                "models": None,
                "ts": 0.0,
                "get_id": 0,
                "probe_id": 0,
            }
        )

    chat_service._ollama_cache.update(
        {
            "available": False,
            "models": [],
            "hasBgeM3": False,
            "hasQwen": False,
            "lastCheckedAt": None,
            "ts": 0.0,
        }
    )

    with context_manager._MEM_SESSIONS_LOCK:
        context_manager._MEM_SESSIONS.clear()

    migrations._MIGRATED = False


def _forbid_real_postgres(*_args, **_kwargs):
    raise AssertionError("Real PostgreSQL connection attempted inside patched_postgres()")


@contextmanager
def patched_postgres(db: InMemoryPostgres | None = None):
    import backend.database.connection as db_conn

    fake_db = db or InMemoryPostgres()
    targets = [
        "backend.database.connection.get_connection",
        "backend.database.migrations.get_connection",
        "backend.services.sql_service.get_connection",
        "backend.services.chat_service.get_connection",
        "backend.services.unmet_note_service.get_connection",
        "backend.services.rag_admin_service.get_connection",
        "backend.services.ai_observability_service.get_connection",
        "backend.core.context_manager.get_connection",
        "backend.core.memory_facts.get_connection",
        "backend.core.summary_queue.get_connection",
        "backend.core.dialogue_manager.get_connection",
        "backend.core.datacenter_info.get_connection",
        "backend.rag.retriever.get_connection",
        "backend.rag.vector_store.get_connection",
        "backend.main.get_connection",
    ]
    saved_has_pgvector = db_conn._HAS_PGVECTOR_COLUMN
    _reset_runtime_caches_and_state()

    patches = []
    for target in targets:
        mod_name, attr = target.rsplit(".", 1)
        try:
            mod = __import__(mod_name, fromlist=[attr])
            if hasattr(mod, attr):
                p = patch.object(mod, attr, side_effect=fake_db.get_connection)
                p.start()
                patches.append(p)
        except Exception:
            pass

    for attr, replacement in (
        ("_open_raw_connection", _forbid_real_postgres),
        ("ensure_local_postgresql_started", lambda: False),
    ):
        if hasattr(db_conn, attr):
            if attr == "_open_raw_connection":
                p = patch.object(db_conn, attr, side_effect=replacement)
            else:
                p = patch.object(db_conn, attr, return_value=False)
            p.start()
            patches.append(p)

    try:
        yield fake_db
    finally:
        for p in reversed(patches):
            p.stop()
        _reset_runtime_caches_and_state()
        db_conn._HAS_PGVECTOR_COLUMN = saved_has_pgvector


class _SimpleResponse:
    def __init__(self, status_code: int, headers: dict[str, str], body: bytes, cookies: dict[str, str]) -> None:
        self.status_code = status_code
        self.headers = headers
        self.content = body
        self.text = body.decode("utf-8", errors="replace")
        self.cookies = cookies

    def json(self) -> Any:
        return json.loads(self.text)


class LocalASGITestClient:
    """Zero-dependency ASGI test client for FastAPI when httpx2 is absent."""

    def __init__(self, app) -> None:
        self.app = app
        self.cookies: dict[str, str] = {}

    def request(
        self,
        method: str,
        path: str,
        json_body: dict | None = None,
        headers: dict[str, str] | None = None,
        cookies: dict[str, str] | None = None,
    ) -> _SimpleResponse:
        raw_body = b""
        req_headers: list[tuple[bytes, bytes]] = []
        hdrs = {k.lower(): v for k, v in (headers or {}).items()}
        if json_body is not None:
            raw_body = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
            hdrs.setdefault("content-type", "application/json")
            hdrs["content-length"] = str(len(raw_body))

        merged_cookies = dict(self.cookies)
        if cookies:
            merged_cookies.update(cookies)
        if merged_cookies:
            cookie_str = "; ".join(f"{k}={v}" for k, v in merged_cookies.items())
            hdrs["cookie"] = cookie_str

        for k, v in hdrs.items():
            req_headers.append((k.encode("latin-1"), v.encode("latin-1")))

        if "?" in path:
            clean_path, qs = path.split("?", 1)
        else:
            clean_path, qs = path, ""

        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": method.upper(),
            "scheme": "http",
            "path": clean_path,
            "raw_path": clean_path.encode("utf-8"),
            "query_string": qs.encode("utf-8"),
            "headers": req_headers,
            "client": ("127.0.0.1", 50000),
            "server": ("testserver", 80),
        }

        async def _call():
            sent_body = False
            status_code = 500
            resp_headers: list[tuple[bytes, bytes]] = []
            chunks: list[bytes] = []

            async def receive():
                nonlocal sent_body
                if not sent_body:
                    sent_body = True
                    return {"type": "http.request", "body": raw_body, "more_body": False}
                return {"type": "http.disconnect"}

            async def send(message):
                nonlocal status_code, resp_headers
                if message["type"] == "http.response.start":
                    status_code = message["status"]
                    resp_headers = message.get("headers", [])
                elif message["type"] == "http.response.body":
                    chunks.append(message.get("body", b""))

            await self.app(scope, receive, send)
            return status_code, resp_headers, b"".join(chunks)

        status_code, resp_headers, resp_body = asyncio.run(_call())

        header_dict: dict[str, str] = {}
        new_cookies: dict[str, str] = {}
        for k_b, v_b in resp_headers:
            k = k_b.decode("latin-1").lower()
            v = v_b.decode("latin-1")
            header_dict[k] = v
            if k == "set-cookie":
                sc = SimpleCookie()
                sc.load(v)
                for cname, morsel in sc.items():
                    new_cookies[cname] = morsel.value
                    self.cookies[cname] = morsel.value

        return _SimpleResponse(status_code, header_dict, resp_body, new_cookies)

    def get(self, path: str, **kwargs) -> _SimpleResponse:
        return self.request("GET", path, **kwargs)

    def post(self, path: str, json: dict | None = None, **kwargs) -> _SimpleResponse:
        return self.request("POST", path, json_body=json, **kwargs)


def live_postgres_available() -> bool:
    if os.getenv("RUN_LIVE_DB_TESTS", "0") != "1":
        return False
    try:
        from backend.database.connection import get_connection

        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1;")
                return True
    except Exception:
        return False
