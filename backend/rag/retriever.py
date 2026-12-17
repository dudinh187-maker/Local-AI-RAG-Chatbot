from rag.embedding import create_embedding
from database.connection import get_connection
from pgvector.psycopg import register_vector
from pgvector import Vector

TOP_K = 5
SIMILARITY_THRESHOLD = 0.56
MAX_SCORE_DROP = 0.14


def retrieve(question: str, include_draft: bool = False) -> dict:
    """
    Tìm kiếm các chunks liên quan đến câu hỏi.

    include_draft=True: cho phép tìm tài liệu draft để kiểm thử.
    include_draft=False: chỉ tìm tài liệu approved.
    """
    if not question or not question.strip():
        raise ValueError("Câu hỏi không được để trống.")

    # 1. Tạo embedding cho câu hỏi
    question_embedding = create_embedding(question)

    if len(question_embedding) != 1024:
        raise ValueError("Embedding câu hỏi không có 1024 chiều.")

    # 2. Tìm kiếm trong PostgreSQL
    with get_connection() as conn:
        register_vector(conn)

        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    rc.chunk_id,
                    rd.file_name,
                    rc.chunk_index,
                    rc.source_page,
                    rc.chunk_content,
                    1 - (rc.embedding <=> %s) AS similarity
                FROM rag_chunks rc
                JOIN rag_documents rd
                    ON rc.document_id = rd.document_id
                WHERE
                    (%s OR rd.status = 'approved')
                    AND rc.embedding IS NOT NULL
                ORDER BY rc.embedding <=> %s::vector
                LIMIT %s;
                """,
                (
                    Vector(question_embedding),
                    include_draft,
                    Vector(question_embedding),
                    TOP_K,
                ),
            )

            rows = cur.fetchall()

    if not rows:
        return {
            "status": "not_found",
            "answer": None,
            "sources": [],
        }

    # 3. Chuẩn hóa danh sách kết quả
    results = [
        {
            "chunk_id": row[0],
            "file_name": row[1],
            "chunk_index": row[2],
            "source_page": row[3],
            "text": row[4],
            "similarity": round(float(row[5]), 4),
        }
        for row in rows
    ]

    # 4. Lọc theo ngưỡng cứng (SIMILARITY_THRESHOLD) và độ rơi tương đối (MAX_SCORE_DROP)
    top_score = results[0]["similarity"]
    relevant_results = [
        item
        for item in results
        if item["similarity"] >= SIMILARITY_THRESHOLD
        and (top_score - item["similarity"]) <= MAX_SCORE_DROP
    ]

    if not relevant_results:
        return {
            "status": "not_found",
            "answer": None,
            "sources": [],
        }

    return {
        "status": "success",
        "answer": None,
        "sources": relevant_results,
    }


if __name__ == "__main__":
    test_questions = [
        "Nền tảng nào được sử dụng để lưu trữ dữ liệu Cloud Server?",
        "Hệ thống backup tự động bao lâu một lần?",
        "Dịch vụ CDN giúp tăng tốc website và chống DDoS như thế nào?",
        "Cloud GPU sử dụng card đồ họa gì?",
        "Hệ thống có hỗ trợ Kubernetes không?",
    ]

    for question in test_questions:
        print("\n" + "=" * 60)
        print("Câu hỏi:", question)

        result = retrieve(question, include_draft=True)
        print("Status:", result["status"])

        for item in result["sources"]:
            print(
                f"\nChunk: {item['chunk_id']} ({item['file_name']})"
                f"\nSimilarity: {item['similarity']:.4f}"
                f"\nNội dung: {item['text']}"
            )