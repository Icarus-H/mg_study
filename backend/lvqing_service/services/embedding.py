"""本地零依赖的文本向量化（字符 n-gram 哈希向量）。

说明：M0-06 允许 Embedding 可配置更换；默认使用本模块的 hash 向量保证离线可用，
后续接入真实 Embedding API 时只需替换 KnowledgeService 的 embed 调用。
"""
from __future__ import annotations

import hashlib
import math
import re
from pathlib import Path
from typing import Dict, List, Tuple

import numpy as np

DIM = 512
HASH_MODEL_ID = "hash-chargram-512-v1"
BGE_QUERY_INSTRUCTION = "为这个句子生成表示以用于检索相关文章："
_VECTOR_MAGIC = b"LQVE1"
_MODEL_CACHE: Dict[Tuple[str, str, str], object] = {}
_TOKEN_RE = re.compile(r"[A-Za-z0-9]+|[\u4e00-\u9fff]")


def _normalize(text: str) -> str:
    text = (text or "").lower()
    tokens = _TOKEN_RE.findall(text)
    return " ".join(tokens)


def _grams(text: str) -> List[str]:
    text = _normalize(text)
    grams: List[str] = []
    # 中文按字符 n-gram；英文/数字按整词 + 前缀 2-gram
    compact = text.replace(" ", "")
    for n in (2, 3):
        for i in range(0, max(0, len(compact) - n + 1)):
            grams.append(compact[i : i + n])
    for token in set(text.split()):
        if token:
            grams.append("w:" + token)
    return grams or [text or "empty"]


def embed_text(text: str) -> np.ndarray:
    vec = np.zeros(DIM, dtype=np.float32)
    for gram in _grams(text):
        digest = hashlib.md5(gram.encode("utf-8")).digest()
        idx = int.from_bytes(digest[:4], "little") % DIM
        sign = 1.0 if digest[4] % 2 == 0 else -1.0
        vec[idx] += sign
    norm = float(np.linalg.norm(vec))
    if norm > 0:
        vec /= norm
    return vec


def embedding_model_id(provider: str, model_name: str = "") -> str:
    provider = (provider or "hash").strip().lower()
    if provider == "hash":
        return HASH_MODEL_ID
    if provider == "bge_small_zh":
        return f"sentence-transformers:{model_name or 'BAAI/bge-small-zh-v1.5'}"
    raise ValueError(f"Unsupported embedding provider: {provider}")


def _sentence_transformer(provider: str, model_name: str, cache_dir: Path):
    cache_key = (provider, model_name, str(cache_dir))
    model = _MODEL_CACHE.get(cache_key)
    if model is not None:
        return model
    if provider != "bge_small_zh":
        raise ValueError(f"Unsupported embedding provider: {provider}")
    try:
        from sentence_transformers import SentenceTransformer
    except ImportError as exc:
        raise RuntimeError(
            "BGE-small-zh requires optional dependencies; install "
            "backend/lvqing_service/requirements-embedding.txt"
        ) from exc
    cache_dir.mkdir(parents=True, exist_ok=True)
    try:
        model = SentenceTransformer(
            model_name or "BAAI/bge-small-zh-v1.5",
            device="cpu",
            cache_folder=str(cache_dir),
        )
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(
            f"Unable to load embedding model {model_name!r}; check model download/cache"
        ) from exc
    _MODEL_CACHE[cache_key] = model
    return model


def embed_document(
    text: str,
    provider: str = "hash",
    model_name: str = "BAAI/bge-small-zh-v1.5",
    cache_dir: Path = Path(".cache/embeddings"),
) -> np.ndarray:
    if (provider or "hash").strip().lower() == "hash":
        return embed_text(text)
    model = _sentence_transformer(provider, model_name, cache_dir)
    vec = model.encode(
        [text or ""],
        normalize_embeddings=True,
        convert_to_numpy=True,
        show_progress_bar=False,
    )[0]
    return _validate_model_vector(vec)


def embed_query(
    text: str,
    provider: str = "hash",
    model_name: str = "BAAI/bge-small-zh-v1.5",
    cache_dir: Path = Path(".cache/embeddings"),
) -> np.ndarray:
    if (provider or "hash").strip().lower() == "hash":
        return embed_text(text)
    model = _sentence_transformer(provider, model_name, cache_dir)
    vec = model.encode(
        [text or ""],
        prompt=BGE_QUERY_INSTRUCTION,
        normalize_embeddings=True,
        convert_to_numpy=True,
        show_progress_bar=False,
    )[0]
    return _validate_model_vector(vec)


def _validate_model_vector(vector) -> np.ndarray:
    vec = np.asarray(vector, dtype=np.float32).reshape(-1)
    if vec.shape[0] != DIM:
        raise ValueError(
            f"Embedding dimension mismatch: expected {DIM}, got {vec.shape[0]}"
        )
    if not np.all(np.isfinite(vec)):
        raise ValueError("Embedding vector contains non-finite values")
    norm = float(np.linalg.norm(vec))
    if norm <= 0:
        raise ValueError("Embedding vector has zero norm")
    return (vec / norm).astype(np.float32)


def serialize_vector(
    vec: np.ndarray, model_id: str = HASH_MODEL_ID
) -> bytes:
    model_bytes = model_id.encode("utf-8")
    if not model_bytes or len(model_bytes) > 255:
        raise ValueError("embedding model id must be between 1 and 255 bytes")
    arr = np.asarray(vec, dtype=np.float32).reshape(-1)
    if arr.shape[0] != DIM or not np.all(np.isfinite(arr)):
        raise ValueError(f"embedding vector must contain {DIM} finite values")
    return _VECTOR_MAGIC + bytes([len(model_bytes)]) + model_bytes + arr.tobytes()


def deserialize_vector(
    blob: bytes | None, expected_model_id: str | None = None
) -> np.ndarray | None:
    if not blob:
        return None
    try:
        payload = blob
        if blob.startswith(_VECTOR_MAGIC):
            offset = len(_VECTOR_MAGIC)
            model_id_size = blob[offset]
            offset += 1
            model_id = blob[offset : offset + model_id_size].decode("utf-8")
            offset += model_id_size
            if expected_model_id and model_id != expected_model_id:
                return None
            payload = blob[offset:]
        else:
            # Backward compatibility: old database vectors are raw 512-d hash vectors.
            if expected_model_id and expected_model_id != HASH_MODEL_ID:
                return None
        arr = np.frombuffer(payload, dtype=np.float32)
        if arr.shape[0] != DIM:
            return None
        norm = float(np.linalg.norm(arr))
        if norm <= 0 or not math.isfinite(norm):
            return None
        return (arr / norm).astype(np.float32)
    except Exception:
        return None


def cosine(a: np.ndarray, b: np.ndarray) -> float:
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    if denom <= 0:
        return 0.0
    return float(np.dot(a, b) / denom)


def lexical_overlap(query: str, text: str) -> float:
    """查询字符 bigram 在文本中的覆盖率（0~1），用于弥补 hash 向量的语义不足。"""
    q = _normalize(query).replace(" ", "")
    t = _normalize(text).replace(" ", "")
    if not q or not t:
        return 0.0
    if q in t:
        return 1.0
    q_grams = [q[i : i + 2] for i in range(max(0, len(q) - 1))]
    if not q_grams:
        return 1.0 if q in t else 0.0
    hits = sum(1 for g in set(q_grams) if g in t)
    return hits / len(set(q_grams))
