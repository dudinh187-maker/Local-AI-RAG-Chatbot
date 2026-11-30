
import json
import requests
from pathlib import Path

# Đường dẫn dự án
PROJECT_ROOT = Path(__file__).resolve().parents[2]

INPUT_PATH = PROJECT_ROOT / "02_Data" / "processed" / "chunks.jsonl"
OUTPUT_PATH = PROJECT_ROOT / "02_Data" / "processed" / "embeddings.jsonl"

# Cấu hình Ollama
OLLAMA_URL = "http://localhost:11434/api/embed"
MODEL_NAME = "bge-m3"


def create_embedding(text):
    """Chuyển văn bản thành vector bằng BGE-M3."""

    response = requests.post(
        OLLAMA_URL,
        json={
            "model": MODEL_NAME,
            "input": text
        },
        timeout=120
    )

    response.raise_for_status()

    data = response.json()

    return data["embeddings"][0]


def create_embeddings():
    all_embeddings = []

    with open(INPUT_PATH, "r", encoding="utf-8") as file:
        for line in file:
            if not line.strip():
                continue

            chunk = json.loads(line)

            vector = create_embedding(chunk["text"])

            if len(vector) != 1024:
                raise ValueError(
                    f"Vector không đúng 1024 chiều: {len(vector)}"
                )

            all_embeddings.append({
                "chunk_id": chunk["chunk_id"],
                "chunk_index": chunk["chunk_index"],
                "page": chunk["page"],
                "text": chunk["text"],
                "embedding": vector
            })

            print(
                f"Đã embedding {chunk['chunk_id']} "
                f"- Số chiều: {len(vector)}"
            )

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)

    with open(OUTPUT_PATH, "w", encoding="utf-8") as file:
        for item in all_embeddings:
            file.write(
                json.dumps(item, ensure_ascii=False) + "\n"
            )

    print("\nHoàn thành embedding!")
    print("Tổng số vector:", len(all_embeddings))
    print("Đã lưu tại:", OUTPUT_PATH)


if __name__ == "__main__":
    create_embeddings()
