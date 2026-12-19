"""Embedding vector format and model isolation tests."""
from __future__ import annotations

import numpy as np

from backend.lvqing_service.services.embedding import (
    HASH_MODEL_ID,
    deserialize_vector,
    embed_text,
    embedding_model_id,
    serialize_vector,
)


def test_serialized_vectors_record_model_identity():
    vector = embed_text("新加坡申请材料")
    blob = serialize_vector(vector, model_id="sentence-transformers:test-model")

    restored = deserialize_vector(
        blob, expected_model_id="sentence-transformers:test-model"
    )

    assert restored is not None
    assert np.allclose(restored, vector)
    assert deserialize_vector(blob, expected_model_id=HASH_MODEL_ID) is None


def test_legacy_raw_vectors_remain_hash_only():
    vector = embed_text("公司地址")
    legacy_blob = vector.tobytes()

    restored = deserialize_vector(legacy_blob, expected_model_id=HASH_MODEL_ID)

    assert restored is not None
    assert np.allclose(restored, vector)
    assert deserialize_vector(
        legacy_blob, expected_model_id="sentence-transformers:BAAI/bge-small-zh-v1.5"
    ) is None


def test_embedding_provider_identity_is_explicit():
    assert embedding_model_id("hash") == HASH_MODEL_ID
    assert embedding_model_id("bge_small_zh") == (
        "sentence-transformers:BAAI/bge-small-zh-v1.5"
    )
