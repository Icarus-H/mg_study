#!/usr/bin/env python3
"""可执行的仓库规则检查器。

这些规则原先写在 AGENTS.md / TEAM_DEV_GUIDE.md 中，凡是可以机械判断的部分
都迁移到本脚本和 tools/test_check_agent_rules.py。提交前运行：

    python -B tools/check_agent_rules.py
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RULES = json.loads((Path(__file__).with_name("agent_rules.json")).read_text(encoding="utf-8"))

ROUTE_VERBS = {"get", "post", "put", "delete", "patch", "head", "options", "api_route"}
ENVELOPE_CALLS = {"ok", "fail", "error", "success", "JSONResponse", "RedirectResponse",
                  "Response", "FileResponse", "StreamingResponse"}


def git_files(root: Path, *args: str) -> list[str]:
    result = subprocess.run(
        ["git", "-c", "core.quotepath=false", "ls-files", *args],
        cwd=root, capture_output=True, text=True, encoding="utf-8",
    )
    if result.returncode != 0:
        return []
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def tracked_files(root: Path) -> list[str]:
    """已跟踪 + 未忽略的新文件（CI 中两者等价于全部提交内容）。"""
    files = git_files(root)
    others = git_files(root, "--others", "--exclude-standard")
    if files or others:
        return sorted(set(files) | set(others))
    return [p.relative_to(root).as_posix() for p in root.rglob("*")
            if p.is_file() and ".git" not in p.parts]


def check_sql(root: Path) -> list[str]:
    problems: list[str] = []
    for rel in tracked_files(root):
        if not rel.lower().endswith(".sql"):
            continue
        text = (root / rel).read_text(encoding="utf-8", errors="replace")
        for lineno, line in enumerate(text.splitlines(), 1):
            if re.search(r"\bFOREIGN\s+KEY\b|\bREFERENCES\b", line, re.IGNORECASE):
                problems.append(f"{rel}:{lineno}: 物理外键/REFERENCES 禁止出现 ({line.strip()})")
    return problems


def check_secrets(root: Path) -> list[str]:
    problems: list[str] = []
    private_agent = re.compile(r"(^|/)(\.agent|\.cursor|\.claude|\.gemini|\.windsurf|\.cline|\.continue|\.roo)/")
    for rel in tracked_files(root):
        base = rel.rsplit("/", 1)[-1]
        if base == ".env" or (base.startswith(".env.") and base != ".env.example"):
            problems.append(f"{rel}: .env 文件不得进入版本库")
            continue
        if private_agent.search(rel) and base != ".gitkeep":
            problems.append(f"{rel}: 个人 Agent 配置不得进入版本库")
            continue
        path = root / rel
        if not path.is_file() or path.stat().st_size > 2_000_000:
            continue
        if path.suffix.lower() in {".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".whl", ".xlsx", ".docx"}:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        patterns = [
            (r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----", "private key"),
            (r"\bsk-[A-Za-z0-9]{24,}\b", "API key"),
            (r"\bghp_[A-Za-z0-9]{30,}\b", "GitHub token"),
            (r"\bAKIA[0-9A-Z]{16}\b", "AWS access key"),
        ]
        for pattern, label in patterns:
            if re.search(pattern, text):
                problems.append(f"{rel}: 疑似硬编码 {label}")
    return problems


def _is_snake(name: str) -> bool:
    return bool(re.fullmatch(r"_?_?[a-z0-9_]+", name))


def check_naming(root: Path) -> list[str]:
    problems: list[str] = []
    for rel in tracked_files(root):
        if not rel.startswith("backend/") or not rel.endswith(".py"):
            continue
        base = rel.rsplit("/", 1)[-1]
        if base != "__init__.py" and not re.fullmatch(r"_?[a-z0-9_]+\.py", base):
            problems.append(f"{rel}: Python 文件名应为 snake_case")
        if "/scripts/" in rel or "/tests/" in rel:
            continue
        try:
            tree = ast.parse((root / rel).read_text(encoding="utf-8-sig"))
        except SyntaxError as exc:
            problems.append(f"{rel}: Python 语法错误 ({exc.msg}, line {exc.lineno})")
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and not re.fullmatch(r"_?[A-Z][A-Za-z0-9_]*", node.name):
                problems.append(f"{rel}:{node.lineno}: 类名应为 PascalCase ({node.name})")
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not _is_snake(node.name) and not node.name.startswith("__"):
                problems.append(f"{rel}:{node.lineno}: 函数名应为 snake_case ({node.name})")
    return problems


def check_dify(root: Path) -> list[str]:
    problems: list[str] = []
    members = set(RULES["members"])
    for rel in tracked_files(root):
        if not rel.startswith("dify/") or not rel.endswith(".yml"):
            continue
        parts = rel.split("/")
        if len(parts) < 3 or parts[1] not in members:
            problems.append(f"{rel}: Dify 工作流应放在 dify/<member>/ 下")
            continue
        base = parts[-1]
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*_[A-Za-z0-9_-]+\.yml", base):
            problems.append(f"{rel}: Dify 文件名应为 <card_id>_<slug>.yml")
    return problems


def check_usage_docs(root: Path) -> list[str]:
    problems: list[str] = []
    doc_dir = root / RULES["usage_doc_dir"]
    if not doc_dir.is_dir():
        return problems
    for path in sorted(doc_dir.glob("*_使用说明.md")):
        rel = path.relative_to(root).as_posix()
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*_.+_使用说明\.md", path.name):
            problems.append(f"{rel}: 文件名应为 <功能编号>_<功能名称>_使用说明.md")
        text = path.read_text(encoding="utf-8")
        lines = text.splitlines()
        headings: list[tuple[int, int]] = []
        for idx, line in enumerate(lines):
            m = re.match(r"^##\s+([0-9]+)\.", line)
            if m:
                headings.append((int(m.group(1)), idx))
        numbers = [n for n, _ in headings]
        expected = list(range(RULES["usage_doc_sections"]))
        if numbers != expected:
            problems.append(f"{rel}: 二级标题应为 0–9 且按顺序，实际为 {numbers}")
        for i, (num, idx) in enumerate(headings):
            end = headings[i + 1][1] if i + 1 < len(headings) else len(lines)
            body = "\n".join(lines[idx + 1:end]).strip()
            if not body:
                problems.append(f"{rel}: 第 {num} 节为空")
    return problems


def _decorator_verbs(func: ast.AST) -> bool:
    for deco in getattr(func, "decorator_list", []):
        target = deco.func if isinstance(deco, ast.Call) else deco
        if isinstance(target, ast.Attribute) and target.attr in ROUTE_VERBS:
            return True
    return False


def _calls_envelope(node: ast.AST | None, local_funcs: set[str]) -> bool:
    if node is None:
        return True
    if isinstance(node, ast.Call):
        func = node.func
        if isinstance(func, ast.Name) and (func.id in ENVELOPE_CALLS or func.id in local_funcs):
            return True
        if isinstance(func, ast.Attribute) and func.attr in ENVELOPE_CALLS:
            return True
        return False
    if isinstance(node, ast.Dict):
        keys = {k.value for k in node.keys if isinstance(k, ast.Constant)}
        return {"code", "message", "data"} <= keys
    return False


def check_api_envelope(root: Path) -> list[str]:
    problems: list[str] = []
    for rel in tracked_files(root):
        if not re.fullmatch(r"backend/[^/]+/routers/.+\.py", rel):
            continue
        try:
            tree = ast.parse((root / rel).read_text(encoding="utf-8-sig"))
        except SyntaxError:
            continue
        local_funcs = {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        for func in ast.walk(tree):
            if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)) or not _decorator_verbs(func):
                continue
            stack = list(func.body)
            while stack:
                node = stack.pop()
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
                    continue
                if isinstance(node, ast.Return):
                    if not _calls_envelope(node.value, local_funcs):
                        problems.append(f"{rel}:{node.lineno}: 路由返回不符合统一响应结构")
                stack.extend(ast.iter_child_nodes(node))
    return problems


def changed_paths(root: Path, base: str | None) -> list[str]:
    paths: set[str] = set()
    commands: list[list[str]] = [
        ["diff", "--name-only", "--cached"],
        ["diff", "--name-only"],
    ]
    if base:
        commands.append(["diff", "--name-only", f"{base}...HEAD"])
    for args in commands:
        result = subprocess.run(
            ["git", "-c", "core.quotepath=false", *args],
            cwd=root, capture_output=True, text=True, encoding="utf-8",
        )
        if result.returncode == 0:
            paths.update(line.strip() for line in result.stdout.splitlines() if line.strip())
    result = subprocess.run(
        ["git", "-c", "core.quotepath=false", "ls-files", "--others", "--exclude-standard"],
        cwd=root, capture_output=True, text=True, encoding="utf-8",
    )
    if result.returncode == 0:
        paths.update(line.strip() for line in result.stdout.splitlines() if line.strip())
    return sorted(paths)


def branch_name(root: Path) -> str:
    result = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"],
                            cwd=root, capture_output=True, text=True, encoding="utf-8")
    return result.stdout.strip() if result.returncode == 0 else ""


def allowed_prefixes(member: str) -> list[str]:
    cfg = RULES["members"][member]
    prefixes = [cfg["backend"], cfg["dify"], cfg["sql_prefix"], *cfg["frontend"], *cfg.get("extra", [])]
    return prefixes + list(RULES["governance_paths"])


def check_workspace(root: Path, base: str | None = None, paths: list[str] | None = None) -> list[str]:
    branch = branch_name(root)
    if not branch.startswith("feat/"):
        return []
    member = branch.split("/", 1)[1].split("-", 1)[0]
    if member not in RULES["members"]:
        return []
    prefixes = allowed_prefixes(member)
    problems: list[str] = []
    for rel in paths if paths is not None else changed_paths(root, base):
        if any(rel == p or (p.endswith("/") and rel.startswith(p)) for p in RULES["protected_paths"]):
            problems.append(f"{rel}: 公共底座文件需在集成分支由负责人修改")
            continue
        if not any(rel == p or (p.endswith("/") and rel.startswith(p)) for p in prefixes):
            problems.append(f"{rel}: 不在 {member} 的专属目录或治理文档范围内")
    return problems


def run(root: Path, base: str | None = None) -> dict[str, list[str]]:
    return {
        "sql": check_sql(root),
        "secrets": check_secrets(root),
        "naming": check_naming(root),
        "dify": check_dify(root),
        "usage_docs": check_usage_docs(root),
        "api_envelope": check_api_envelope(root),
        "workspace": check_workspace(root, base),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="检查仓库智能体规则的可执行部分")
    parser.add_argument("--root", default=str(ROOT))
    parser.add_argument("--base", default=None, help="额外检查相对该引用的已提交差异，例如 origin/dev")
    parser.add_argument("--only", default=None, help="只运行一个检查项")
    args = parser.parse_args(argv)
    results = run(Path(args.root).resolve(), args.base)
    total = 0
    for name, problems in results.items():
        if args.only and name != args.only:
            continue
        if problems:
            total += len(problems)
            print(f"[FAIL] {name}")
            for problem in problems:
                print("  - " + problem)
        else:
            print(f"[OK] {name}")
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(main())
