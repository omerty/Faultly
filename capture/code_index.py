import uuid
import re

from capture.models import Session, SourceFile, IndexedFunction


def index_from_payload(payload: dict) -> dict:
    source_id = payload.get("source_id", "unknown")
    files = payload.get("files", [])
    return store_indexed_files(source_id, files)


def store_indexed_files(source_id: str, files: list) -> dict:
    """
    Store all scanned files and functions in the DB.
    No filesystem writes. Works from any machine.
    """
    session = Session()

    # Clear existing index for this source
    session.query(IndexedFunction).filter(IndexedFunction.source_id == source_id).delete()
    session.query(SourceFile).filter(SourceFile.source_id == source_id).delete()
    session.commit()

    functions_indexed = 0
    handoff_points = 0
    state_mutations = 0

    for file_data in files:
        # Store the full source file
        source_file = SourceFile(
            id=str(uuid.uuid4()),
            source_id=source_id,
            relative_path=file_data["path"],
            source_code=file_data["source"],
            file_size=file_data.get("size", len(file_data["source"])),
        )
        session.add(source_file)
        session.flush()  # get the id

        # Store each function
        for fn in file_data.get("functions", []):
            indexed_fn = IndexedFunction(
                id=str(uuid.uuid4()),
                source_id=source_id,
                source_file_id=source_file.id,
                name=fn["name"],
                relative_path=file_data["path"],
                line_start=fn["line_start"],
                line_end=fn["line_end"],
                function_source=fn["source"],
                patterns=fn["patterns"],
                inferred_role=fn["inferred_role"],
                calls=fn["calls"],
            )
            session.add(indexed_fn)
            functions_indexed += 1

            if "handoff_point" in fn["patterns"]:
                handoff_points += 1
            if "state_mutation" in fn["patterns"]:
                state_mutations += 1

    session.commit()
    session.close()

    return {
        "files_stored": len(files),
        "functions_indexed": functions_indexed,
        "handoff_points": handoff_points,
        "state_mutations": state_mutations,
    }


def get_source_file(source_id: str, relative_path: str) -> str:
    """Retrieve source code from DB. No filesystem."""
    session = Session()
    result = (
        session.query(SourceFile)
        .filter(SourceFile.source_id == source_id, SourceFile.relative_path == relative_path)
        .first()
    )
    session.close()
    return result.source_code if result else None


def get_function(source_id: str, function_name: str) -> dict:
    """Retrieve a specific function from DB."""
    session = Session()
    result = (
        session.query(IndexedFunction)
        .filter(IndexedFunction.source_id == source_id, IndexedFunction.name == function_name)
        .first()
    )
    session.close()

    if not result:
        return None

    return {
        "name": result.name,
        "file": result.relative_path,
        "line_start": result.line_start,
        "line_end": result.line_end,
        "source": result.function_source,
        "patterns": result.patterns,
        "inferred_role": result.inferred_role,
    }


def get_all_source_files(source_id: str) -> list[dict]:
    """Return full indexed source snapshot for sandbox integration replay."""
    session = Session()
    results = (
        session.query(SourceFile)
        .filter(SourceFile.source_id == source_id)
        .all()
    )
    session.close()
    return [{"path": r.relative_path, "source": r.source_code} for r in results]


def search_functions(
    source_id: str,
    failure_type: str,
    agent_name: str,
    evidence: dict,
) -> list:
    """
    Search indexed functions for failure attribution.
    Fully DB-driven, no filesystem reads.
    """
    session = Session()

    # Map failure types to patterns and likely roles
    failure_pattern_map = {
        "handoff_truncation": ["truncation_risk", "handoff_point"],
        "retrieval_cascade_contamination": ["retrieval_call"],
        "multi_agent_context_loss": ["handoff_point", "state_mutation"],
        "shared_state_race_condition": ["state_mutation"],
        "cross_reference_deadlock": ["handoff_point"],
        "jurisdiction_stalemate": ["jurisdiction"],
        "semantic_drift_hallucination": ["citation"],
        "prompt_injection": ["retrieval_call"],
        "temporal_context_collapse": ["citation"],
    }
    failure_role_map = {
        "handoff_truncation": {"decision_agent", "report_generator", "validator"},
        "retrieval_cascade_contamination": {"rag_retriever", "document_parser"},
        "multi_agent_context_loss": {"decision_agent", "validator", "report_generator"},
        "shared_state_race_condition": {"action_executor", "validator"},
        "temporal_context_collapse": {"risk_analyzer", "decision_agent"},
        "prompt_injection": {"intent_classifier", "validator"},
    }

    target_patterns = failure_pattern_map.get(failure_type, [])
    agent_keyword = agent_name.lower().replace(" ", "_")
    target_roles = failure_role_map.get(failure_type, set())
    evidence_text = " ".join(
        str(v) for v in (evidence or {}).values() if v is not None
    ).lower()
    evidence_terms = [
        t
        for t in re.findall(r"[a-zA-Z_][a-zA-Z0-9_]{3,}", evidence_text)
        if t not in {"unknown", "false", "true", "none"}
    ][:20]

    # Pull all functions for this source
    all_functions = session.query(IndexedFunction).filter(IndexedFunction.source_id == source_id).all()

    candidates = []
    for fn in all_functions:
        score = 0

        # Pattern match
        fn_patterns = fn.patterns or []
        matching = [p for p in target_patterns if p in fn_patterns]
        score += len(matching) * 10
        if "handoff_point" in matching and "state_mutation" in matching:
            score += 8

        # Agent name match
        if agent_keyword in fn.relative_path.lower():
            score += 20
        if agent_keyword in fn.name.lower():
            score += 15
        if agent_keyword and agent_keyword in str(fn.function_source or "").lower():
            score += 8

        # Role match
        inferred_role = (fn.inferred_role or "").strip().lower()
        if inferred_role in target_roles:
            score += 12

        # Evidence-term overlap with file/function source
        fn_text = (
            f"{fn.relative_path}\n{fn.name}\n{fn.function_source or ''}\n"
            f"{' '.join(fn_patterns)}\n{inferred_role}"
        ).lower()
        overlap = [t for t in evidence_terms if t in fn_text]
        score += min(len(overlap) * 2, 20)

        # Call graph hints
        fn_calls = fn.calls or []
        if isinstance(fn_calls, list):
            call_text = " ".join(str(c) for c in fn_calls).lower()
            if agent_keyword and agent_keyword in call_text:
                score += 6
            score += min(
                sum(1 for t in evidence_terms[:8] if t in call_text),
                4,
            ) * 2

        if score > 0:
            candidates.append(
                {
                    "function": fn.name,
                    "file": fn.relative_path,
                    "line_start": fn.line_start,
                    "line_end": fn.line_end,
                    "code": fn.function_source,
                    "inferred_role": fn.inferred_role,
                    "score": score,
                    "matching_patterns": matching,
                    "evidence_overlap_terms": overlap[:8],
                }
            )

    session.close()
    candidates.sort(key=lambda c: c["score"], reverse=True)
    return candidates[:3]
