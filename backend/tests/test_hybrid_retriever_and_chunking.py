from __future__ import annotations

import unittest
from unittest.mock import patch

from backend.rag.chunking import split_pages_into_chunks
from backend.rag.retriever import retrieve
from backend.tests import InMemoryPostgres, patched_postgres


class TestHybridRetrieverAndChunking(unittest.TestCase):
    def test_hybrid_search_ranks_exact_technical_terms_and_uses_single_db_connection(self):
        fake_db = InMemoryPostgres()
        fake_db.tables["rag_documents"].append(
            {
                "document_id": 1,
                "file_name": "gcn_kien_thuc_vps_email_rag.md",
                "status": "approved",
                "uploaded_at": "2026-12-25T00:00:00+00:00",
            }
        )
        fake_db.tables["rag_chunks"].extend(
            [
                {
                    "chunk_id": 1,
                    "document_id": 1,
                    "chunk_index": 1,
                    "source_page": 1,
                    "chunk_content": "[Dịch vụ: Email Server]\nHỗ trợ xác thực SPF, DKIM và PTR chống spam hiệu quả.",
                    "search_text_norm": "dich vu email server ho tro xac thuc spf dkim va ptr chong spam hieu qua",
                    "embedding_json": [0.35] * 1024,
                },
                {
                    "chunk_id": 2,
                    "document_id": 1,
                    "chunk_index": 2,
                    "source_page": 1,
                    "chunk_content": "[Dịch vụ: Cloud VPS]\nMáy chủ ảo SSD linh hoạt tại Việt Nam.",
                    "search_text_norm": "dich vu cloud vps may chu ao ssd linh hoat tai viet nam",
                    "embedding_json": [0.40] * 1024,
                },
            ]
        )

        conn_calls = {"n": 0}
        orig_get = fake_db.get_connection

        def counting_conn():
            conn_calls["n"] += 1
            return orig_get()

        with (
            patched_postgres(fake_db),
            patch("backend.rag.retriever.get_connection", side_effect=counting_conn),
            patch("backend.rag.retriever.create_embedding", return_value=[0.40] * 1024),
        ):
            res = retrieve("Email Server hỗ trợ SPF DKIM PTR không?", top_k=2)

        self.assertEqual(res["status"], "success")
        self.assertEqual(conn_calls["n"], 1, msg="Retriever must open only 1 DB connection")
        self.assertEqual(res["sources"][0]["chunk_id"], 1)
        self.assertIn("rrf_score", res["sources"][0])
        self.assertIn("embed_ms", res)

    def test_markdown_chunking_keeps_table_intact(self):
        md = (
            "# Bảng thông số\n\n"
            "Giới thiệu ngắn gọn về dịch vụ Cloud VPS của 168winwin.\n\n"
            "| Gói | vCPU | RAM | SSD |\n"
            "| --- | --- | --- | --- |\n"
            "| VPS A | 1 | 1GB | 15GB |\n"
            "| VPS B | 2 | 1.5GB | 25GB |\n"
            "| VPS C | 3 | 2GB | 50GB |\n"
        )
        chunks = split_pages_into_chunks([{"page": 1, "text": md}])
        table_chunks = [c for c in chunks if "| VPS A |" in c["text"]]
        self.assertEqual(len(table_chunks), 1)
        self.assertIn("| VPS C |", table_chunks[0]["text"])
        self.assertIn("| Gói | vCPU | RAM | SSD |", table_chunks[0]["text"])
