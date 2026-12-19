"""核心文档读取与结构化切片（零第三方依赖解析 .docx / .txt）。"""
from __future__ import annotations

import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional
from xml.etree import ElementTree as ET

W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


@dataclass
class DocSpec:
    key: str  # 相对仓库根目录的路径，作为 knowledge_base.source_file
    category: str
    title: str
    kind: str = "docx"  # docx | txt | faq


DOC_SPECS: List[DocSpec] = [
    DocSpec("docs/公司信息/企业信息.docx", "company_info", "企业信息"),
    DocSpec("docs/公司信息/问答对文本版.txt", "faq", "常见问答对", kind="faq"),
    DocSpec(
        "dify/lvqing/M2-04_faq_activity_and_hours.txt",
        "faq",
        "客服FAQ · 活动与工作时间",
        kind="faq",
    ),
    DocSpec("docs/公司业务/新加坡国际本硕升学计划.docx", "business", "新加坡国际本硕升学计划"),
    DocSpec("docs/公司业务/中德精英人才共建计划.docx", "business", "中德精英人才共建计划"),
    DocSpec("docs/留学政策/新加坡留学政策指南.docx", "policy", "新加坡留学政策指南"),
    DocSpec("docs/留学政策/德国留学政策指南.docx", "policy", "德国留学政策指南"),
]


@dataclass
class Chunk:
    title: str
    content: str
    index: int
    section: Optional[str] = None
    meta: Dict[str, str] = field(default_factory=dict)


def extract_docx(path: Path) -> str:
    """用标准库读取 word/document.xml 中的段落文本。"""
    paragraphs: List[str] = []
    with zipfile.ZipFile(path) as zf:
        xml = zf.read("word/document.xml")
    root = ET.fromstring(xml)
    for p in root.iter(f"{W_NS}p"):
        parts: List[str] = []
        for node in p.iter():
            if node.tag == f"{W_NS}t" and node.text:
                parts.append(node.text)
            elif node.tag == f"{W_NS}br":
                parts.append("\n")
            elif node.tag == f"{W_NS}tab":
                parts.append("\t")
        text = "".join(parts).strip()
        if text:
            paragraphs.append(text)
    return "\n".join(paragraphs)


def extract_txt(path: Path) -> str:
    for enc in ("utf-8", "utf-8-sig", "gb18030", "gbk"):
        try:
            return path.read_text(encoding=enc)
        except (UnicodeDecodeError, OSError):
            continue
    return path.read_text(encoding="utf-8", errors="replace")


def _looks_like_heading(line: str) -> bool:
    line = line.strip()
    if not line or len(line) > 30:
        return False
    if line[-1] in "。！？；，、：:.":
        return False
    if re.match(r"^[（(]?[一二三四五六七八九十0-9]+[)）.、]", line):
        return True
    if re.match(r"^\d+(\.\d+)*\s*\S", line) and len(line) <= 20:
        return True
    return False


def _split_long(text: str, max_chars: int, overlap: int) -> List[str]:
    pieces: List[str] = []
    start = 0
    step = max(1, max_chars - overlap)
    while start < len(text):
        piece = text[start : start + max_chars].strip()
        if piece:
            pieces.append(piece)
        if start + max_chars >= len(text):
            break
        start += step
    return pieces or [text.strip()]


def chunk_paragraphs(
    doc_title: str,
    paragraphs: List[str],
    max_chars: int = 600,
    overlap: int = 80,
) -> List[Chunk]:
    """按段落 + 标题层级聚合切片，单块不超过 max_chars，带 overlap。"""
    chunks: List[Chunk] = []
    current_section: str = ""
    buffer: List[str] = []
    buffer_section: str = ""

    def flush():
        nonlocal buffer
        if not buffer:
            return
        text = "\n".join(buffer).strip()
        buffer = []
        if not text:
            return
        title = doc_title + (f" · {buffer_section}" if buffer_section else "")
        chunks.append(
            Chunk(
                title=title,
                content=text,
                index=len(chunks),
                section=buffer_section or None,
            )
        )

    for raw in paragraphs:
        line = raw.strip()
        if not line:
            continue
        if _looks_like_heading(line):
            current_section = line
            if buffer and sum(len(x) for x in buffer) + len(line) > max_chars:
                flush()
            continue
        # 超长段落：先 flush 当前缓冲，再按长度切片
        if len(line) > max_chars:
            flush()
            for piece in _split_long(line, max_chars, overlap):
                title = doc_title + (f" · {current_section}" if current_section else "")
                chunks.append(
                    Chunk(
                        title=title,
                        content=piece,
                        index=len(chunks),
                        section=current_section or None,
                    )
                )
            continue
        buffered_len = sum(len(x) for x in buffer)
        if buffer and buffered_len + len(line) > max_chars:
            # overlap：把上一块尾部拼到下一块开头
            tail = "\n".join(buffer)[-overlap:]
            flush()
            buffer = [tail, line] if tail else [line]
            buffer_section = current_section
        else:
            if not buffer:
                buffer_section = current_section
            buffer.append(line)
    flush()
    return chunks


def chunk_faq(
    doc_title: str, text: str, max_chars: int = 600
) -> List[Chunk]:
    chunks: List[Chunk] = []
    for line in text.splitlines():
        line = line.strip()
        if not line or "\t" not in line:
            continue
        question, _, answer = line.rpartition("\t")
        q, a = question.strip(), answer.strip()
        if not q or not a:
            continue
        base = f"问题：{q}\n回答：{a}"
        if len(base) <= max_chars:
            chunks.append(
                Chunk(
                    title=f"{doc_title} · {q}",
                    content=base,
                    index=len(chunks),
                    section=q,
                )
            )
        else:
            # 长回答按长度切，保留问题在前
            pieces = _split_long(a, max_chars - len(q) - 6, 50)
            for i, piece in enumerate(pieces):
                content = f"问题：{q}\n回答：{piece}"
                chunks.append(
                    Chunk(
                        title=f"{doc_title} · {q}" + (f"（续{i+1}）" if i else ""),
                        content=content,
                        index=len(chunks),
                        section=q,
                    )
                )
    return chunks


def load_document(repo_root: Path, spec: DocSpec) -> Optional[List[Chunk]]:
    path = repo_root / spec.key
    if not path.is_file():
        return None
    if spec.kind == "faq":
        text = extract_txt(path)
        return chunk_faq(spec.title, text)
    if spec.kind == "txt":
        text = extract_txt(path)
    else:
        text = extract_docx(path)
    paragraphs = [p.strip() for p in text.splitlines() if p.strip()]
    return chunk_paragraphs(spec.title, paragraphs)


def collect_chunks(repo_root: Path, keys: Optional[List[str]] = None) -> List[Dict]:
    """返回 [{spec, chunks, hash}] 列表。keys 为 DocSpec.key 子集。"""
    results: List[Dict] = []
    wanted = set(keys) if keys else None
    for spec in DOC_SPECS:
        if wanted is not None and spec.key not in wanted:
            continue
        path = repo_root / spec.key
        if not path.is_file():
            continue
        chunks = load_document(repo_root, spec) or []
        import hashlib

        file_hash = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
        results.append({"spec": spec, "chunks": chunks, "hash": file_hash})
    return results
