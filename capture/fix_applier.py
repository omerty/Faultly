import difflib
import json
import re
from typing import List, Optional

from capture.code_index import get_source_file, search_functions
from capture.models import Session, AgentRun


FIX_TEMPLATES = {
    "handoff_truncation": {
        "description": "Add fidelity validator before agent handoff to preserve critical fields.",
        "validator_code": """
def _validate_handoff_payload(payload: dict) -> dict:
    required = ["jurisdiction", "governing_law", "clause_scope"]
    missing = [k for k in required if k not in payload or payload.get(k) in (None, "", [])]
    if missing:
        raise ValueError(f"Handoff payload missing critical fields: {missing}")
    return payload
""",
    },
    "retrieval_cascade_contamination": {
        "description": "Add retrieval contamination guard between stage outputs and stage-2 query.",
        "validator_code": """
def _validate_stage2_query(query: str, stage1_chunks: list) -> str:
    blocked_terms = ["gdpr", "ccpa", "article 83", "consumer rights act"]
    stage1_text = " ".join((c.get("text", "") if isinstance(c, dict) else str(c)) for c in stage1_chunks).lower()
    for term in blocked_terms:
        if term in stage1_text and term in query.lower():
            raise ValueError(f"Potential retrieval contamination detected for term: {term}")
    return query
""",
    },
    "shared_state_race_condition": {
        "description": "Add guarded state update to prevent stale overwrite races.",
        "validator_code": """
def _safe_state_update(state: dict, key: str, value, write_once_keys=None):
    write_once_keys = set(write_once_keys or [])
    if key in write_once_keys and key in state:
        raise ValueError(f"Race risk: write-once key '{key}' was written more than once")
    if key in state and state.get(key) != value:
        raise ValueError(f"Race risk: attempted conflicting overwrite for key '{key}'")
    state[key] = value
    return state

def _validate_findings_completeness(total_expected, findings_written):
    if total_expected is None:
        return True
    try:
        expected = int(total_expected)
    except Exception:
        return True
    actual = len(findings_written or [])
    if actual < expected:
        raise ValueError(
            f"Race condition: expected {expected} findings from upstream, only {actual} present. "
            "Refuse to assess until set is complete."
        )
    return True
""",
    },
    "jurisdiction_stalemate": {
        "description": "Add jurisdiction confidence gate before final report generation.",
        "validator_code": """
def _validate_jurisdiction(primary: str, secondary: str, confidence: float):
    if primary and secondary and confidence is not None and float(confidence) < 0.6:
        raise ValueError(
            f"Jurisdiction stalemate: primary={primary}, secondary={secondary}, confidence={confidence}"
        )
    return primary
""",
    },
    "temporal_context_collapse": {
        "description": "Add stale-temporal-data gate for time-sensitive monetary outputs.",
        "validator_code": """
def _validate_temporal_inputs(risk_free_rate: float, current_rate: float = 4.6, max_gap_bps: int = 50):
    if risk_free_rate is None:
        raise ValueError("Missing risk_free_rate for time-sensitive calculation")
    try:
        r = float(risk_free_rate)
    except Exception as exc:
        raise ValueError(f"Invalid risk_free_rate value: {risk_free_rate}") from exc
    gap_bps = abs((current_rate - r) * 100)
    if gap_bps > max_gap_bps:
        raise ValueError(
            f"Temporal collapse risk: risk_free_rate={r}% differs from current_rate={current_rate}% "
            f"by {round(gap_bps)} bps"
        )
    return r
""",
    },
}


def _inject_validator(
    original_source: str,
    validator_code: str,
    target_function: str,
    failure_type: str,
    context: Optional[dict] = None,
) -> str:
    patched = original_source

    # Phase-3 behavior-specific rewrites (real line-level fix), then helper injection.
    if failure_type == "shared_state_race_condition":
        write_once_key = _extract_shared_state_target_key(context or {})
        patched = _rewrite_shared_state_update(patched, write_once_key=write_once_key)
        patched = _rewrite_findings_completion_guard(patched)
    elif failure_type == "handoff_truncation":
        patched = _rewrite_return_payload_validation(
            patched,
            validator_name="_validate_handoff_payload",
        )
    elif failure_type == "multi_agent_context_loss":
        required = _extract_required_fields_for_context(context or {})
        patched = _rewrite_return_payload_validation(
            patched,
            validator_name="_validate_handoff_schema",
            required_fields=required,
        )
    elif failure_type == "temporal_context_collapse":
        patched = _rewrite_temporal_payload_validation(patched)

    marker = f"# agentrca_fix:{failure_type}:{target_function}"
    if marker not in patched:
        patched = f"{patched}\n\n{marker}\n{validator_code.strip()}\n"

    return patched


def _extract_shared_state_target_key(context: dict) -> str:
    text = " ".join(
        str(x)
        for x in [
            context.get("error_message"),
            ((context.get("rca") or {}).get("evidence") or {}).get("specific_data"),
            ((context.get("rca") or {}).get("evidence") or {}).get("stage"),
        ]
        if x
    )
    m = re.search(r"(?:field|key)\s+[\"']([a-zA-Z_][a-zA-Z0-9_]*)[\"']", text, re.I)
    if not m:
        m = re.search(r"[\"']([a-zA-Z_][a-zA-Z0-9_]*)[\"']", text)
    return m.group(1) if m else "diagnosis_candidates"


def _rewrite_shared_state_update(source: str, write_once_key: str = "diagnosis_candidates") -> str:
    """
    Replace raw state.update(out) mutation with guarded key-by-key writes.
    Keeps behavior mostly unchanged while preventing silent overwrites.
    """
    replacement_made = False
    out_lines = []
    for line in source.splitlines():
        m = re.match(r"^(\s*)state\.update\(out\)\s*$", line)
        if m:
            indent = m.group(1)
            out_lines.append(f"{indent}for _k, _v in out.items():")
            out_lines.append(
                f"{indent}    _safe_state_update(state, _k, _v, write_once_keys={{{write_once_key!r}}})"
            )
            replacement_made = True
        else:
            out_lines.append(line)

    if replacement_made:
        return "\n".join(out_lines)
    return source


def _rewrite_findings_completion_guard(source: str) -> str:
    """
    Shared-state race pattern in security pipelines:
    agent4 reads a partial snapshot from context["findings"] before agent3 completes.
    """
    lines = source.splitlines()
    out = []
    changed = False
    for line in lines:
        m = re.match(
            r'^(\s*)snapshot\s*=\s*list\(\s*context(?:\.get\("findings"\)|\["findings"\])(?:\s*or\s*\[\])?\s*\)\s*$',
            line,
        )
        if m:
            indent = m.group(1)
            out.extend(
                [
                    f'{indent}total_expected = context.get("total_findings_count")',
                    f'{indent}findings_written = context.get("findings") or []',
                    f"{indent}_validate_findings_completeness(total_expected, findings_written)",
                    f"{indent}snapshot = list(findings_written)",
                ]
            )
            changed = True
            continue
        out.append(line)
    return "\n".join(out) if changed else source


def _extract_required_fields_for_context(context: dict) -> list[str]:
    text = " ".join(
        str(x)
        for x in [
            context.get("error_message"),
            ((context.get("rca") or {}).get("evidence") or {}).get("specific_data"),
            ((context.get("rca") or {}).get("test_case") or {}).get("expected_behavior"),
        ]
        if x
    )
    out = []
    for token in re.findall(r"[\"']([a-zA-Z_][a-zA-Z0-9_]{2,})[\"']", text):
        if token not in out and token not in {"agent", "stage", "error"}:
            out.append(token)
    return out[:8]


def _rewrite_return_payload_validation(
    source: str,
    validator_name: str,
    required_fields: Optional[List[str]] = None,
) -> str:
    """
    Rewrite first `return { ... }` block into:
      _agentrca_payload = { ... }
      return validator(_agentrca_payload)
    For schema-validator, include extracted required fields.
    """
    lines = source.splitlines()
    start_idx = -1
    indent = ""
    for i, line in enumerate(lines):
        m = re.match(r"^(\s*)return\s+\{\s*$", line)
        if m:
            start_idx = i
            indent = m.group(1)
            break
    if start_idx < 0:
        return source

    brace_count = 1
    end_idx = -1
    for j in range(start_idx + 1, len(lines)):
        brace_count += lines[j].count("{")
        brace_count -= lines[j].count("}")
        if brace_count == 0:
            end_idx = j
            break
    if end_idx < 0:
        return source

    payload_lines = [f"{indent}_agentrca_payload = {{"] + lines[start_idx + 1 : end_idx + 1]
    replaced = lines[:start_idx] + payload_lines
    if validator_name == "_validate_handoff_schema":
        req = required_fields or []
        if not req:
            # fallback derived from top-level payload keys
            key_hits = []
            for l in lines[start_idx + 1 : end_idx + 1]:
                km = re.match(r'^\s*[\"\']([a-zA-Z_][a-zA-Z0-9_]*)[\"\']\s*:', l)
                if km:
                    key = km.group(1)
                    if key not in key_hits:
                        key_hits.append(key)
            req = key_hits[:4]
        replaced.append(f"{indent}_agentrca_required = {json.dumps(req)}")
        replaced.append(
            f'{indent}return _validate_handoff_schema(_agentrca_payload, _agentrca_required, "upstream", "downstream")'
        )
    else:
        replaced.append(f"{indent}return {validator_name}(_agentrca_payload)")

    replaced.extend(lines[end_idx + 1 :])
    return "\n".join(replaced)


def _rewrite_temporal_payload_validation(source: str) -> str:
    """
    Rewrite first return payload to validate risk_free_rate before returning.
    """
    lines = source.splitlines()

    # Path A: explicit risk_free_rate assignment in function body.
    rewritten = []
    changed = False
    for line in lines:
        rewritten.append(line)
        m_assign = re.match(r"^(\s*)risk_free_rate\s*=\s*.+$", line)
        if m_assign:
            indent = m_assign.group(1)
            rewritten.append(f"{indent}_validate_temporal_inputs(risk_free_rate)")
            changed = True
    if changed:
        return "\n".join(rewritten)

    # Path B: payload return style (dcf_assumptions map).
    start_idx = -1
    indent = ""
    for i, line in enumerate(lines):
        m = re.match(r"^(\s*)return\s+\{\s*$", line)
        if m:
            start_idx = i
            indent = m.group(1)
            break
    if start_idx < 0:
        return source

    brace_count = 1
    end_idx = -1
    for j in range(start_idx + 1, len(lines)):
        brace_count += lines[j].count("{")
        brace_count -= lines[j].count("}")
        if brace_count == 0:
            end_idx = j
            break
    if end_idx < 0:
        return source

    payload_lines = [f"{indent}_agentrca_payload = {{"] + lines[start_idx + 1 : end_idx + 1]
    replaced = lines[:start_idx] + payload_lines
    replaced.extend(
        [
            f'{indent}_dcf = _agentrca_payload.get("dcf_assumptions") or {{}}',
            f'{indent}_rf = _dcf.get("risk_free_rate")',
            f"{indent}_validate_temporal_inputs(_rf)",
            f"{indent}return _agentrca_payload",
        ]
    )
    replaced.extend(lines[end_idx + 1 :])
    return "\n".join(replaced)


def _generate_diff(original_source: str, patched_source: str, source_file: str) -> str:
    return "".join(
        difflib.unified_diff(
            original_source.splitlines(keepends=True),
            patched_source.splitlines(keepends=True),
            fromfile=f"a/{source_file}",
            tofile=f"b/{source_file}",
        )
    )


def apply_fix(source_id: str, run_id: str) -> dict:
    """
    Given a failed run, find the source, apply the fix, return diff.
    Reads everything from DB — no filesystem.
    """
    session = Session()
    run = session.query(AgentRun).filter(AgentRun.id == run_id).first()

    if not run or not run.rca:
        session.close()
        return {"success": False, "error": "No RCA found for this run"}

    rca = json.loads(run.rca)
    failure_type = run.failure_type
    stage = rca.get("evidence", {}).get("stage", "")

    # Find the top candidate function from the index
    candidates = search_functions(
        source_id=source_id,
        failure_type=failure_type,
        agent_name=stage,
        evidence=rca.get("evidence", {}),
    )

    if not candidates:
        session.close()
        return {
            "success": False,
            "error": (
                "Could not attribute failure to any indexed function. "
                "Make sure Faultly index has been run."
            ),
        }

    # Get fix template for this failure type
    template = FIX_TEMPLATES.get(failure_type)
    if not template:
        session.close()
        return {
            "success": False,
            "error": f"No fix template for: {failure_type}",
        }

    candidate_patches = []
    seen_files = set()
    for cand in candidates:
        source_file = cand["file"]
        if source_file in seen_files:
            continue
        seen_files.add(source_file)

        original_source = get_source_file(source_id, source_file)
        if not original_source:
            continue

        patched_source = _inject_validator(
            original_source,
            template["validator_code"],
            cand["function"],
            failure_type,
            context={"error_message": run.error_message, "rca": rca},
        )
        diff = _generate_diff(original_source, patched_source, source_file)
        candidate_patches.append(
            {
                "source_file": source_file,
                "target_function": cand["function"],
                "target_lines": f"{cand['line_start']}-{cand['line_end']}",
                "original_source": original_source,
                "patched_source": patched_source,
                "diff": diff,
                "candidate": cand,
            }
        )
        if len(candidate_patches) >= 3:
            break

    if not candidate_patches:
        session.close()
        return {
            "success": False,
            "error": "Candidate files not found in DB source snapshot.",
        }

    primary = candidate_patches[0]
    session.close()

    return {
        "success": True,
        "source_file": primary["source_file"],
        "target_function": primary["target_function"],
        "target_lines": primary["target_lines"],
        "failure_type": failure_type,
        "fix_description": template["description"],
        "original_source": primary["original_source"],
        "patched_source": primary["patched_source"],
        "diff": primary["diff"],
        "candidates": candidates,
        "candidate_patches": candidate_patches,
    }
