"""
Index a local source repository into Faultly (/index).

Example:
  python scripts/index_repo.py \
    --source-id codesentinel \
    --repo "/path/to/CodeSentinel" \
    --api-base http://localhost:8081
"""

import scripts._bootstrap  # noqa: F401

import argparse
import ast
import json
import re
from pathlib import Path
from typing import Dict, List, Tuple
from urllib import request


SUPPORTED_EXTS = {".py", ".ts", ".tsx", ".js", ".jsx"}
IGNORE_PARTS = {
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    "dist",
    "build",
    ".next",
    ".cursor",
}


def infer_role(name: str, src: str) -> str:
    text = f"{name} {src}".lower()
    if any(k in text for k in ["retriev", "chunk", "embedding", "kb"]):
        return "rag_retriever"
    if any(k in text for k in ["risk", "score", "analy", "triage"]):
        return "risk_analyzer"
    if any(k in text for k in ["validate", "schema", "guard", "sanitize"]):
        return "validator"
    if any(k in text for k in ["report", "summary", "memo"]):
        return "report_generator"
    if any(k in text for k in ["execute", "dispatch", "run", "tool"]):
        return "action_executor"
    return "unknown"


def infer_patterns(name: str, src: str) -> List[str]:
    text = f"{name}\n{src}".lower()
    out: List[str] = []
    if any(k in text for k in ["state[", "state.", "context[", "context."]):
        out.append("state_mutation")
    if any(k in text for k in ["handoff", "payload", "return {", "return {"]):
        out.append("handoff_point")
    if any(k in text for k in ["retriev", "vector", "similarity", "embed"]):
        out.append("retrieval_call")
    if any(k in text for k in ["citation", "source", "evidence"]):
        out.append("citation")
    if any(k in text for k in ["jurisdiction", "governing_law"]):
        out.append("jurisdiction")
    return sorted(set(out))


def extract_calls_py(node: ast.AST) -> List[str]:
    calls = []
    for n in ast.walk(node):
        if isinstance(n, ast.Call):
            fn = n.func
            if isinstance(fn, ast.Name):
                calls.append(fn.id)
            elif isinstance(fn, ast.Attribute):
                calls.append(fn.attr)
    return sorted(set(calls))


def extract_functions_py(source: str) -> List[Dict]:
    functions: List[Dict] = []
    try:
        tree = ast.parse(source)
    except Exception:
        return functions

    lines = source.splitlines()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        start = int(getattr(node, "lineno", 1))
        end = int(getattr(node, "end_lineno", start))
        fn_src = "\n".join(lines[start - 1 : end])
        functions.append(
            {
                "name": node.name,
                "line_start": start,
                "line_end": end,
                "source": fn_src,
                "patterns": infer_patterns(node.name, fn_src),
                "inferred_role": infer_role(node.name, fn_src),
                "calls": extract_calls_py(node),
            }
        )
    return functions


def extract_functions_js(source: str) -> List[Dict]:
    functions: List[Dict] = []
    lines = source.splitlines()
    patterns: List[Tuple[str, re.Pattern]] = [
        ("function", re.compile(r"^\s*function\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(")),
        ("const_fn", re.compile(r"^\s*const\s+([A-Za-z_][A-Za-z0-9_]*)\s*=\s*\(")),
        ("arrow_fn", re.compile(r"^\s*const\s+([A-Za-z_][A-Za-z0-9_]*)\s*=\s*async?\s*\(")),
    ]
    for i, line in enumerate(lines, start=1):
        name = None
        for _tag, pat in patterns:
            m = pat.search(line)
            if m:
                name = m.group(1)
                break
        if not name:
            continue
        # naive block window for indexing usefulness
        end = min(len(lines), i + 40)
        fn_src = "\n".join(lines[i - 1 : end])
        calls = re.findall(r"([A-Za-z_][A-Za-z0-9_]*)\s*\(", fn_src)
        functions.append(
            {
                "name": name,
                "line_start": i,
                "line_end": end,
                "source": fn_src,
                "patterns": infer_patterns(name, fn_src),
                "inferred_role": infer_role(name, fn_src),
                "calls": sorted(set(calls[:30])),
            }
        )
    return functions


def build_index_files(repo: Path) -> List[Dict]:
    out: List[Dict] = []
    for p in repo.rglob("*"):
        if not p.is_file():
            continue
        if p.suffix.lower() not in SUPPORTED_EXTS:
            continue
        if any(part in IGNORE_PARTS for part in p.parts):
            continue
        try:
            src = p.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        rel = str(p.relative_to(repo))
        if p.suffix.lower() == ".py":
            functions = extract_functions_py(src)
        else:
            functions = extract_functions_js(src)
        out.append(
            {
                "path": rel,
                "source": src,
                "size": len(src),
                "functions": functions,
            }
        )
    return out


def post_index(api_base: str, source_id: str, files: List[Dict]) -> Dict:
    payload = {"source_id": source_id, "files": files}
    data = json.dumps(payload).encode("utf-8")
    req = request.Request(
        f"{api_base.rstrip('/')}/index",
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with request.urlopen(req, timeout=300) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main() -> None:
    parser = argparse.ArgumentParser(description="Index a local repo into Faultly.")
    parser.add_argument("--source-id", required=True, help="source_id to store in Faultly (e.g., codesentinel)")
    parser.add_argument("--repo", required=True, help="Absolute path to repo root")
    parser.add_argument("--api-base", default="http://localhost:8081", help="Faultly API base URL")
    args = parser.parse_args()

    repo = Path(args.repo).expanduser().resolve()
    if not repo.exists() or not repo.is_dir():
        raise SystemExit(f"Repo path not found: {repo}")

    files = build_index_files(repo)
    if not files:
        raise SystemExit("No source files found to index.")

    print(f"Indexing {len(files)} files from {repo} as source_id='{args.source_id}' ...")
    result = post_index(args.api_base, args.source_id, files)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
