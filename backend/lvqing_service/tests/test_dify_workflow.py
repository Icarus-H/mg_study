"""Dify 客服工作流导出稿的连线校验。

只校验本地 YAML 的结构（节点连线、分支归属、变量引用），不调用 Dify 服务。
用于防止“意图分支接反”“思考内容未清洗直接进检索”这类导入后才暴露的问题。
"""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
WORKFLOW_PATH = REPO_ROOT / "dify" / "lvqing" / "M2-04_customer_service_intent_knowledge.yml"

FAQ_CASE_ID = "true"
POLICY_CASE_ID = "70797eb0-d074-4ba2-8bf0-eb3ee16820c4"
CASUAL_CASE_ID = "lvqing-casual-chat-case"


@pytest.fixture(scope="module")
def graph():
    doc = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
    return (doc.get("workflow") or {}).get("graph") or {}


def _nodes(graph):
    return {n["id"]: (n.get("data") or {}) for n in graph.get("nodes") or []}


def _out_edges(graph, source_id):
    return {e.get("sourceHandle"): e.get("target") for e in graph.get("edges") or [] if e.get("source") == source_id}


def test_workflow_yaml_parses_with_expected_node_count(graph):
    assert len(graph.get("nodes") or []) == 25
    assert len(graph.get("edges") or []) == 26


def test_intent_branches_are_wired_to_matching_handlers(graph):
    nodes = _nodes(graph)
    edges = _out_edges(graph, "1797585758356")

    # 客服常见问题（FAQ）应直接进入 FAQ 检索，不经过主问题提取。
    faq_retrieval = edges.get(FAQ_CASE_ID)
    assert faq_retrieval == "1711528770201"
    assert nodes[faq_retrieval]["type"] == "knowledge-retrieval"
    assert nodes[faq_retrieval]["multiple_retrieval_config"]["top_k"] == 4

    # 公司信息/政策分支应先提取主问题，再进入公司政策检索。
    primary_query = edges.get(POLICY_CASE_ID)
    assert primary_query == "1798010000004"
    assert nodes[primary_query]["type"] == "llm"

    # 日常闲聊走独立回复。
    assert edges.get(CASUAL_CASE_ID) == "1798010000001"


def test_primary_query_is_stripped_before_retrieval(graph):
    nodes = _nodes(graph)

    # 提取节点之后必须先经过“清洗主问题”，去掉模型思考内容。
    clean_node = _out_edges(graph, "1798010000004").get("source")
    assert clean_node == "1798010000006"
    assert nodes[clean_node]["type"] == "template-transform"
    assert nodes[clean_node]["variables"][0]["value_selector"] == ["1798010000004", "text"]

    # 检索使用清洗后的主问题，而不是原始整句，也不是带思考内容的文本。
    policy_retrieval = _out_edges(graph, clean_node).get("source")
    assert policy_retrieval == "1711528768556"
    assert nodes[policy_retrieval]["type"] == "knowledge-retrieval"
    assert nodes[policy_retrieval]["multiple_retrieval_config"]["top_k"] == 8
    assert nodes[policy_retrieval]["query_variable_selector"] == ["1798010000006", "output"]


def test_policy_answer_uses_cleaned_primary_question(graph):
    nodes = _nodes(graph)

    # 政策检索只接到政策回答 LLM；FAQ 检索只接到 FAQ 回答 LLM。
    assert _out_edges(graph, "1711528768556").get("source") == "1711528802931"
    assert _out_edges(graph, "1711528770201").get("source") == "1711528815414"

    # 政策回答节点（含失败兜底 LLM）同时使用原始问题与清洗后的当前主问题。
    for llm_id in ("1711528802931", "1797582241905"):
        prompt = "".join(seg.get("text", "") for seg in nodes[llm_id].get("prompt_template") or [])
        assert "sys.query" in prompt
        assert "1798010000006.output" in prompt
        assert "1798010000004.text" not in prompt


def test_policy_retrieval_covers_all_knowledge_datasets(graph):
    nodes = _nodes(graph)

    faq_datasets = set(nodes["1711528770201"].get("dataset_ids") or [])
    policy_datasets = set(nodes["1711528768556"].get("dataset_ids") or [])

    # 公司业务/政策检索必须包含 FAQ 检索用到的全部数据集（政策、业务文档都在其中），
    # 否则单问新加坡/德国政策会因检索不到政策文档而回答“未找到资料”。
    assert faq_datasets.issubset(policy_datasets)
    assert policy_datasets
