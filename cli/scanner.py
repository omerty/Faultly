import os
import ast
import json
from pathlib import Path

AGENT_KEYWORDS = [
    "agent", "pipeline", "chain", "retriev", "embed",
    "extractor", "analyzer", "parser", "synthesizer",
    "classifier", "validator", "executor", "llm", "prompt"
]

SKIP_DIRS = [
    "venv", ".venv", "env", "__pycache__", ".git",
    "node_modules", "dist", "build", ".pytest_cache",
    "migrations", "static", "assets", "tests"
]

SKIP_FILES = [
    "test_", "_test.py", "conftest", "setup.py"
]

ROLE_SIGNATURES = {
    "document_parser":   ["chunk", "section", "parse", "document"],
    "rag_retriever":     ["retrieve", "embedding", "similarity", "vector"],
    "intent_classifier": ["intent", "classify", "category"],
    "risk_analyzer":     ["risk", "score", "flag", "deviation"],
    "decision_agent":    ["action", "decide", "recommend", "policy"],
    "report_generator":  ["report", "summary", "synthesis"],
    "validator":         ["validate", "cross_reference", "verify"],
    "action_executor":   ["execute", "refund", "escalate", "resolve"]
}

PATTERN_SIGNATURES = {
    "truncation_risk":  ["[:100]", "[:200]", "[:500]", ".strip()", "summarize", "truncat"],
    "retrieval_call":   ["embed", "similarity", "retrieve", "vector", "cosine"],
    "handoff_point":    ["return {", "handoff", "pass_to", "output_payload"],
    "state_mutation":   ["shared_state", "state[", "state.update"],
    "jurisdiction":     ["jurisdiction", "governing_law", "applicable_law"],
    "citation":         ["cite", "citation", "precedent", "case_law"]
}


def scan_directory(directory: str) -> dict:
    """
    Walk a project directory.
    Return all relevant files with parsed metadata.
    """
    directory = os.path.abspath(directory)
    results = {
        "directory": directory,
        "files": [],
        "skipped": 0,
        "total_functions": 0,
        "handoff_points": [],
        "state_mutations": []
    }

    for root, dirs, files in os.walk(directory):
        dirs[:] = [
            d for d in dirs
            if d not in SKIP_DIRS and not d.startswith(".")
        ]

        for filename in files:
            if not filename.endswith(".py"):
                continue
            if any(skip in filename for skip in SKIP_FILES):
                results["skipped"] += 1
                continue

            file_path = os.path.join(root, filename)
            relative_path = os.path.relpath(file_path, directory)

            try:
                with open(file_path, 'r', encoding='utf-8') as f:
                    source = f.read()
            except Exception:
                results["skipped"] += 1
                continue

            # Only keep agent-related files
            is_relevant = any(
                kw in filename.lower() or kw in source.lower()
                for kw in AGENT_KEYWORDS
            )
            if not is_relevant:
                results["skipped"] += 1
                continue

            # Parse the file
            parsed = _parse_file(source, relative_path)
            if not parsed["functions"]:
                continue

            results["files"].append(parsed)
            results["total_functions"] += len(parsed["functions"])
            results["handoff_points"].extend(parsed["handoff_points"])
            results["state_mutations"].extend(parsed["state_mutations"])

    return results


def _parse_file(source: str, relative_path: str) -> dict:
    """Parse a Python file into structured metadata."""
    result = {
        "path": relative_path,
        "source": source,
        "size": len(source),
        "functions": [],
        "classes": [],
        "handoff_points": [],
        "state_mutations": []
    }

    try:
        tree = ast.parse(source)
    except SyntaxError:
        return result

    lines = source.split('\n')

    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue

        func_lines = lines[node.lineno - 1:node.end_lineno]
        func_source = '\n'.join(func_lines)

        patterns = _extract_patterns(func_source)
        role = _infer_role(func_source, node.name)

        func_data = {
            "name": node.name,
            "line_start": node.lineno,
            "line_end": node.end_lineno,
            "source": func_source,
            "patterns": patterns,
            "inferred_role": role,
            "calls": _extract_calls(node)
        }

        result["functions"].append(func_data)

        if "handoff_point" in patterns:
            result["handoff_points"].append({
                "function": node.name,
                "file": relative_path,
                "line": node.lineno
            })

        if "state_mutation" in patterns:
            result["state_mutations"].append({
                "function": node.name,
                "file": relative_path,
                "line": node.lineno
            })

    return result


def _extract_patterns(code: str) -> list:
    patterns = []
    code_lower = code.lower()
    for pattern, signatures in PATTERN_SIGNATURES.items():
        if any(sig in code_lower for sig in signatures):
            patterns.append(pattern)
    return patterns


def _infer_role(code: str, func_name: str) -> str:
    combined = (code + " " + func_name).lower()
    for role, signatures in ROLE_SIGNATURES.items():
        if any(sig in combined for sig in signatures):
            return role
    return "unknown"


def _extract_calls(node: ast.AST) -> list:
    calls = []
    for child in ast.walk(node):
        if isinstance(child, ast.Call):
            if isinstance(child.func, ast.Name):
                calls.append(child.func.id)
            elif isinstance(child.func, ast.Attribute):
                calls.append(child.func.attr)
    return list(set(calls))
