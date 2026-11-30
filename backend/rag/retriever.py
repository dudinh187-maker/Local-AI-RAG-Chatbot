
from rag.embedding import create_embedding
from database.connection import get_connection
from pgvector.psycopg import register_vector
from pgvector import Vector

TOP_K = 3

# Ngưỡng cosine similarity ban đầu để thử nghiệm.
# Chưa phải ngưỡng chính thức.
SIMILARITY_THRESHOLD = 0.50


def retrieve(question, include_draft=False):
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
                     TOP_K
                )
            )

            rows = cur.fetchall()

    # 3. Kiểm tra kết quả
    results = []

    for row in rows:
        similarity = float(row[5])

        results.append({
            "chunk_id": row[0],
            "file_name": row[1],
            "chunk_index": row[2],
            "source_page": row[3],
            "text": row[4],
            "similarity": similarity
        })

    # 4. Lọc theo ngưỡng
    relevant_results = [
        item for item in results
        if item["similarity"] >= SIMILARITY_THRESHOLD
    ]

    if not relevant_results:
        return {
            "status": "not_found",
            "answer": None,
            "sources": []
        }

    return {
        "status": "success",
        "answer": None,
        "sources": relevant_results
    }


if __name__ == "__main__":

    test_questions = [
        "Nền tảng nào được sử dụng để lưu trữ dữ liệu Cloud Server?",
        "Hệ thống backup tự động bao lâu một lần?",
        "Email Server hỗ trợ những giao thức nào?",
        "Hệ thống có hỗ trợ Kubernetes không?"
    ]

    for question in test_questions:
        print("\n" + "=" * 60)
        print("Câu hỏi:", question)

        result = retrieve(question, include_draft=True)

        print("Status:", result["status"])

        for item in result["sources"]:
            print(
                f"\nChunk: {item['chunk_id']}"
                f"\nSimilarity: {item['similarity']:.4f}"
                f"\nNội dung: {item['text']}"
            )
