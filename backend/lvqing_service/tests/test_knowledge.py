"""知识库入库、检索、问答测试。"""
from __future__ import annotations

from backend.lvqing_service.models import KnowledgeBase

INGEST_KEYS = [
    "docs/公司信息/企业信息.docx",
    "docs/公司信息/问答对文本版.txt",
]


def test_knowledge_ingest_search_answer(client):
    r = client.post(
        "/api/lvqing/knowledge/ingest",
        json={"keys": INGEST_KEYS, "version": "v1", "effective_date": "2026-12-15"},
    )
    body = r.json()
    assert body["code"] == 0
    result = body["data"]
    assert result["ingested_chunks"] > 0
    assert result["ingested_documents"] >= 1

    stats = client.get("/api/lvqing/knowledge/stats").json()["data"]
    assert stats["total_chunks"] > 0
    assert stats["by_category"]

    manifest = client.get("/api/lvqing/knowledge/manifest").json()["data"]
    assert manifest["documents"]

    r = client.get("/api/lvqing/knowledge/search", params={"query": "公司地址", "top_k": 3})
    hits = r.json()["data"]["hits"]
    assert hits
    assert any("地址" in h["content"] for h in hits)

    r = client.post("/api/lvqing/knowledge/answer", json={"query": "公司的地址是什么？"})
    answer = r.json()["data"]
    assert answer["found"] is True
    assert answer["answer"]
    assert answer["citations"]
    # citations 不下发原文
    assert all("content" not in c for c in answer["citations"])


def test_knowledge_search_no_hit(client):
    r = client.get(
        "/api/lvqing/knowledge/search",
        params={"query": "zzqqxx不存在的词汇组合", "min_score": 0.95},
    )
    assert r.json()["data"]["hits"] == []


def test_knowledge_reindex_and_validation(client):
    client.post("/api/lvqing/knowledge/ingest", json={"keys": INGEST_KEYS})
    r = client.post("/api/lvqing/knowledge/reindex")
    assert r.json()["code"] == 0
    assert r.json()["data"]["reindexed"] >= 1

    r = client.post("/api/lvqing/knowledge/answer", json={"query": ""})
    assert r.status_code == 400
    assert r.json()["code"] == 4001


def test_knowledge_invalid_source_reports_error(client):
    response = client.post(
        "/api/lvqing/knowledge/ingest",
        json={"keys": ["docs/不存在的文档.docx"]},
    )
    assert response.status_code == 400
    assert response.json()["code"] == 4001


def test_knowledge_ignores_empty_seed_chunks(client, app):
    db = app.state.database.session()
    try:
        db.add(
            KnowledgeBase(
                category="company_info",
                title="",
                content="",
                source_file="docs/knowledge/company_info_01.docx",
                chunk_index=0,
                status=1,
            )
        )
        db.commit()
    finally:
        db.close()

    response = client.get(
        "/api/lvqing/knowledge/search",
        params={"query": "公司地址", "min_score": 0},
    )
    assert response.json()["data"]["hits"] == []
    stats = client.get("/api/lvqing/knowledge/stats").json()["data"]
    assert stats["usable_chunks"] == 0
    assert stats["ignored_empty_chunks"] == 1
    assert client.post("/api/lvqing/knowledge/reindex").json()["data"]["reindexed"] == 0
