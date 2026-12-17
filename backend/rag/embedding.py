import json
import requests
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
INPUT_PATH = PROJECT_ROOT / "02_Data" / "processed" / "chunks.jsonl"
OUTPUT_PATH = PROJECT_ROOT / "02_Data" / "processed" / "embeddings.jsonl"

OLLAMA_URL = "http://127.0.0.1:11434/api/embed"
MODEL_NAME = "bge-m3"


def create_embedding(text: str) -> list[float]:
    """Chuyển văn bản thành vector 1024 chiều bằng BGE-M3."""
    cleaned = (text or "").strip()
    if not cleaned:
        raise ValueError("Nội dung cần tạo embedding không được để trống.")

    response = requests.post(
        OLLAMA_URL,
        json={
            "model": MODEL_NAME,
            "input": cleaned,
            "keep_alive": "60m",
        },
        timeout=120,
    )
    response.raise_for_status()
    vec = response.json()["embeddings"][0]
    if len(vec) != 1024:
        raise ValueError(f"Vector không đúng 1024 chiều: {len(vec)}")
    return vec


def create_embeddings_batch(texts: list[str]) -> list[list[float] | None]:
    """Tạo embedding theo lô cho luồng upload tài liệu ở /admin."""
    if not texts:
        return []
    try:
        resp = requests.post(
            OLLAMA_URL,
            json={
                "model": MODEL_NAME,
                "input": texts,
                "keep_alive": "60m",
            },
            timeout=120,
        )
        resp.raise_for_status()
        embeddings = resp.json().get("embeddings") or []
        return [
            embeddings[i]
            if i < len(embeddings) and isinstance(embeddings[i], list) and len(embeddings[i]) == 1024
            else None
            for i in range(len(texts))
        ]
    except Exception:
        return [None for _ in texts]


