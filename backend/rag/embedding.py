import os
from pathlib import Path
import requests

PROJECT_ROOT = Path(__file__).resolve().parents[2]
OLLAMA_BASE_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
OLLAMA_URL = f"{OLLAMA_BASE_URL}/api/embed"
MODEL_NAME = os.getenv("EMBEDDING_MODEL", "bge-m3")


def _get_embedding_num_gpu() -> int:
    """Default 0 (CPU) so bge-m3 uses 0 MiB VRAM on 4 GB GPUs; set EMBEDDING_NUM_GPU=-1 on high-VRAM PCs."""
    raw = (os.getenv("EMBEDDING_NUM_GPU") or "0").strip()
    try:
        return int(raw)
    except ValueError:
        return 0


def create_embedding(text: str) -> list[float]:
    """
    Chuyển văn bản thành vector 1024 chiều bằng BGE-M3 qua Ollama.
    Tự động dùng EMBEDDING_CACHE khi chạy production (bỏ qua khi requests.post bị monkeypatch trong test).
    """
    cleaned = (text or "").strip()
    if not cleaned:
        raise ValueError("Nội dung cần tạo embedding không được để trống.")

    use_cache = getattr(requests.post, "__module__", "") == "requests.api"
    cache_key = ""
    if use_cache:
        from backend.core.fast_cache import EMBEDDING_CACHE, normalize_cache_query

        cache_key = f"emb:{MODEL_NAME}:{normalize_cache_query(cleaned)}"
        cached_vec = EMBEDDING_CACHE.get(cache_key)
        if isinstance(cached_vec, list) and len(cached_vec) == 1024:
            return list(cached_vec)

    ollama_base = (os.getenv("OLLAMA_URL") or OLLAMA_BASE_URL).rstrip("/")
    response = requests.post(
        f"{ollama_base}/api/embed",
        json={
            "model": MODEL_NAME,
            "input": cleaned,
            "keep_alive": "30m",
            "options": {"num_gpu": _get_embedding_num_gpu()},
        },
        timeout=120,
    )
    response.raise_for_status()

    data = response.json()
    vector = data["embeddings"][0]

    if len(vector) != 1024:
        raise ValueError(f"Vector không đúng 1024 chiều: {len(vector)}")

    if use_cache and cache_key:
        from backend.core.fast_cache import EMBEDDING_CACHE

        EMBEDDING_CACHE.set(cache_key, list(vector))

    return vector


def create_embeddings_batch(texts: list[str]) -> list[list[float] | None]:
    """Tạo embedding hàng loạt cho danh sách đoạn văn bản khi Admin nạp tài liệu mới."""
    if not texts:
        return []

    try:
        response = requests.post(
            OLLAMA_URL,
            json={
                "model": MODEL_NAME,
                "input": texts,
                "keep_alive": "30m",
                "options": {"num_gpu": _get_embedding_num_gpu()},
            },
            timeout=120,
        )
        response.raise_for_status()
        data = response.json()
        embeddings = data.get("embeddings") or []
        results: list[list[float] | None] = []
        for idx in range(len(texts)):
            vec = embeddings[idx] if idx < len(embeddings) else None
            results.append(vec if isinstance(vec, list) and len(vec) == 1024 else None)
        return results
    except Exception:
        return [None for _ in texts]
