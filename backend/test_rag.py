from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

try:
    from backend.services.db_runtime import (  # noqa: E402
        SIMILARITY_THRESHOLD,
        TOP_K,
        _cosine_similarity,
        create_embedding,
        create_embeddings_batch,
        extract_uploaded_pages,
        generate_rag_answer,
        split_pages_into_chunks,
    )
    from backend.rag.scope_guard import check_scope, OUT_OF_SCOPE_MESSAGE  # noqa: E402
except ImportError:
    from services.db_runtime import (  # noqa: E402
        SIMILARITY_THRESHOLD,
        TOP_K,
        _cosine_similarity,
        create_embedding,
        create_embeddings_batch,
        extract_uploaded_pages,
        generate_rag_answer,
        split_pages_into_chunks,
    )
    from rag.scope_guard import check_scope, OUT_OF_SCOPE_MESSAGE  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parents[1]
TEST_DOC_PATH = PROJECT_ROOT / "02_Data" / "raw" / "t_i_li_u_chu_n_h_a_rag_d_ch_v_cloud_gcn.md"

TEST_QUESTIONS = [
    "Tư vấn cho tôi về dịch vụ Cloud GPU",
    "Cloud GPU bên mình dùng card đồ họa gì và chạy được tác vụ nào?",
    "VPS Global đặt ở đâu và gói rẻ nhất giá bao nhiêu?",
    "Cloud GPU bên mình dùng card đồ họa gì và chạy được tác vụ nào?",
    "Dịch vụ CDN giúp tăng tốc website và chống DDoS như thế nào?",
    "CDN có ảnh hưởng gì đến SEO của website không?",
    "Đơn giá Cloud Storage là bao nhiêu và hỗ trợ những loại hình nào?",
    "GPU Server 1 dùng card GPU gì và RAM bao nhiêu?",
    "Khi nào dữ liệu Cloud Backup bị mất và không thể khôi phục?",
    "Hướng dẫn tôi cách nấu phở bò?",  # Test ngoài phạm vi
]


def main():
    if not TEST_DOC_PATH.exists():
        raise FileNotFoundError(f"Không tìm thấy file test tại: {TEST_DOC_PATH}")

    print("=" * 75)
    print(f"1. ĐỌC & CẮT CHUNK TRÊN RAM (KHÔNG LƯU DB): {TEST_DOC_PATH.name}")
    raw_bytes = TEST_DOC_PATH.read_bytes()
    pages = extract_uploaded_pages(TEST_DOC_PATH.name, raw_bytes)
    chunks = split_pages_into_chunks(pages)

    print(f"Tổng số chunk tạo ra: {len(chunks)}")
    for idx, ch in enumerate(chunks, start=1):
        first_line = ch["text"].splitlines()[0]
        print(f"  Chunk {idx:02d} ({len(ch['text'])} ký tự) -> {first_line}")

    print("\n" + "=" * 75)
    print("2. TẠO EMBEDDING BGE-M3 TRÊN RAM...")
    vectors = create_embeddings_batch([c["text"] for c in chunks])
    valid_count = sum(1 for v in vectors if isinstance(v, list) and len(v) == 1024)
    print(f"Đã tạo thành công {valid_count}/{len(chunks)} vector (1024 chiều).")
    if valid_count != len(chunks):
        raise RuntimeError("Ollama BGE-M3 chưa tạo đủ vector. Kiểm tra dịch vụ Ollama.")

    # Đóng gói kho vector tạm trong bộ nhớ RAM
    memory_store = []
    for idx, (chunk, vec) in enumerate(zip(chunks, vectors), start=1):
        memory_store.append({
            "chunk_id": f"ram_chunk_{idx}",
            "file_name": TEST_DOC_PATH.name,
            "chunk_index": idx,
            "source_page": chunk["page"],
            "text": chunk["text"],
            "embedding": vec,
        })

    print("\n" + "=" * 75)
    print("3. CHẠY THỬ NGHIỆM TRUY XUẤT & SINH CÂU TRẢ LỜI")
    for q_idx, question in enumerate(TEST_QUESTIONS, start=1):
        print("\n" + "-" * 75)
        print(f"[{q_idx}/{len(TEST_QUESTIONS)}] CÂU HỎI: {question}")

        scope = check_scope(question)
        if not scope["in_scope"]:
            print("KẾT QUẢ: [OUT_OF_SCOPE]")
            print(OUT_OF_SCOPE_MESSAGE)
            continue

        q_vec = create_embedding(question)
        scored = []
        for item in memory_store:
            sim = _cosine_similarity(q_vec, item["embedding"])
            scored.append({**item, "similarity": round(float(sim), 4)})

        scored.sort(key=lambda x: x["similarity"], reverse=True)
        top_hits = [s for s in scored[:TOP_K] if s["similarity"] >= SIMILARITY_THRESHOLD]

        if not top_hits:
            best_sim = scored[0]["similarity"] if scored else 0.0
            print(f"KẾT QUẢ: [NOT_FOUND] (Điểm cao nhất chỉ đạt {best_sim:.4f} < {SIMILARITY_THRESHOLD})")
            continue

        retrieval_result = {"status": "success", "answer": None, "sources": top_hits}
        gen = generate_rag_answer(question, retrieval_result)

        print("NGUỒN KHỚP TRÊN RAM:")
        for hit in top_hits:
            header = hit["text"].splitlines()[0]
            print(f"  - {hit['chunk_id']} | Sim: {hit['similarity']:.4f} | {header}")

        print("\nCÂU TRẢ LỜI QWEN:\n", gen["answer"])


if __name__ == "__main__":
    main()