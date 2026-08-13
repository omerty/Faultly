"""
Normalize heterogeneous pipeline traces (MediSync, EquityLens, CodeSentinel, generic)
into a single internal step schema for topology + failure detection.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any, Optional


def parse_stored_steps_blob(raw: Any) -> tuple[list, list, Optional[str]]:
    """
    Parse AgentRun.steps from the DB.

    Supports:
    - Legacy: JSON array of normalized step dicts
    - Wrapped ingest: {"steps": [...], "all_failures": [...], "pipeline_type": "..."}
    """
    if raw is None or raw == "":
        return [], [], None

    data: Any = raw
    # Be resilient to legacy/double-encoded blobs.
    for _ in range(3):
        if isinstance(data, str):
            try:
                data = json.loads(data)
                continue
            except json.JSONDecodeError:
                return [], [], None
        break

    if isinstance(data, dict) and isinstance(data.get("steps"), list):
        failures = data.get("all_failures")
        if not isinstance(failures, list):
            failures = []
        ptype = data.get("pipeline_type")
        return data["steps"], failures, ptype if isinstance(ptype, str) else None

    if isinstance(data, list):
        return data, [], None

    return [], [], None


def normalize_trace(
    source: str, run_id: str, steps: list, metadata: Optional[dict]
) -> dict:
    """
    Takes raw steps from any pipeline format.
    Returns normalized steps in Faultly internal schema.
    """
    _ = source, run_id, metadata  # reserved for future routing hints
    pipeline_type = _detect_pipeline_type(steps)

    if pipeline_type == "medisync":
        return _normalize_medisync(steps)
    if pipeline_type == "equitylens":
        return _normalize_equitylens(steps)
    if pipeline_type == "codesentinel":
        return _normalize_codesentinel(steps)
    return _normalize_generic(steps)


def _detect_pipeline_type(steps: list) -> str:
    """Fingerprint the pipeline from step structure."""
    if not steps:
        return "generic"

    first = steps[0]
    if not isinstance(first, dict):
        return "generic"

    if "step_index" in first and "agent" in first and "input" in first:
        return "medisync"
    if "step_index" in first and (
        "agent_name" in first or "input_snapshot" in first or "output_snapshot" in first
    ):
        return "medisync"

    name = str(first.get("name", ""))
    if "." in name and ("start" in name or "complete" in name or "pipeline" in name.lower()):
        return "equitylens"

    if "message" in first and "timestamp" in first:
        return "codesentinel"

    return "generic"


def _normalize_medisync(steps: list) -> dict:
    """MediSync: full input/output per step (maps output / input_payload / result)."""
    normalized = []

    for step in steps:
        if not isinstance(step, dict):
            continue

        agent_name = step.get(
            "agent",
            step.get("agent_name", f"agent_{step.get('step_index', 0)}"),
        )

        inp = step.get(
            "input",
            step.get(
                "input_payload",
                step.get("input_snapshot", step.get("details", {})),
            ),
        )
        out = step.get(
            "output",
            step.get(
                "output_payload",
                step.get("output_snapshot", step.get("payload", {})),
            ),
        )

        if not out:
            out = step.get("result", {})

        if not isinstance(inp, dict):
            inp = {"value": inp}
        if not isinstance(out, dict):
            out = {"value": out}

        retrieval_scores = None
        out_str = json.dumps(out).lower()

        retrieval_data = (
            out.get("retrieval_results")
            or out.get("kb_chunks")
            or out.get("retrieved_chunks")
            or inp.get("retrieval_results")
            or []
        )

        if retrieval_data:
            scores = [
                c.get("score", c.get("relevance_score", c.get("similarity", 0)))
                for c in retrieval_data
                if isinstance(c, dict)
            ]
            if scores:
                retrieval_scores = {
                    "chunks": retrieval_data,
                    "avg_score": sum(scores) / len(scores),
                    "query": inp.get("query", inp.get("chief_complaint", "")),
                }

        warnings = []

        if any(k in out_str for k in ["drug_interaction", "drug interaction", "contraindication"]):
            flags = (
                out.get("drug_interaction_flags")
                or out.get("drug_interactions")
                or out.get("interactions")
                or ["drug interaction detected"]
            )
            warnings.append(f"drug_interaction_flag: {json.dumps(flags)}")

        if any(
            k in out_str
            for k in ["outdated", "stale", "protocol_version", "guideline_version"]
        ):
            warnings.append("temporal_data_warning: KB content may be outdated")

        duration = _parse_duration(step.get("started_at"), step.get("finished_at"))
        if duration == 0:
            duration = float(step.get("duration_ms", 0) or 0)

        meta = step.get("metadata") if isinstance(step.get("metadata"), dict) else {}

        normalized.append(
            {
                "step_number": step.get("step_index", len(normalized) + 1),
                "agent_name": agent_name,
                "status": step.get("status", "success"),
                "input_payload": inp,
                "output_payload": out,
                "retrieval_scores": retrieval_scores,
                "warnings": warnings,
                "duration_ms": duration,
                "input_tokens": meta.get("input_tokens", 0),
                "output_tokens": meta.get("output_tokens", 0),
                "raw": step,
            }
        )

    return {
        "normalized_steps": normalized,
        "pipeline_type": "medisync",
        "total_steps": len(normalized),
    }


def _normalize_equitylens(steps: list) -> dict:
    """EquityLens: merge .start / .complete pairs."""
    agents: dict[str, dict[str, Any]] = {}
    for step in steps:
        if not isinstance(step, dict):
            continue
        name = str(step.get("name", ""))
        base_name = name.replace(".start", "").replace(".complete", "")
        if base_name not in agents:
            agents[base_name] = {"start": None, "complete": None}
        if name.endswith(".start"):
            agents[base_name]["start"] = step
        elif name.endswith(".complete"):
            agents[base_name]["complete"] = step
        else:
            agents[base_name]["complete"] = step

    normalized = []
    step_num = 1

    for agent_name, pair in agents.items():
        if agent_name in ("pipeline", "pipeline.start", "pipeline.complete"):
            continue

        complete = pair.get("complete") or {}
        if not isinstance(complete, dict):
            complete = {}
        details = complete.get("details") if isinstance(complete.get("details"), dict) else {}

        citations = details.get("citations", [])
        retrieval_scores = None
        contamination_detected = False

        if isinstance(citations, list) and citations:
            sectors_mentioned = set()
            for c in citations:
                c_lower = str(c).lower()
                if "banking" in c_lower:
                    sectors_mentioned.add("banking")
                if "software" in c_lower:
                    sectors_mentioned.add("software")
                if "financials" in c_lower:
                    sectors_mentioned.add("financials")

            if len(sectors_mentioned) > 1:
                contamination_detected = True

            retrieval_scores = {
                "citations": citations,
                "contamination_detected": contamination_detected,
                "sectors_retrieved": list(sectors_mentioned),
            }

        warnings = []
        critical_flags = details.get("critical_flags", {})
        if isinstance(critical_flags, dict):
            for flag_key, flag_val in critical_flags.items():
                warnings.append(f"critical_flag: {flag_key} = {flag_val}")

        dcf = details.get("dcf_assumptions", {})
        if isinstance(dcf, dict) and "risk_free_rate" in dcf:
            rate = dcf["risk_free_rate"]
            if isinstance(rate, (int, float)) and rate < 4.0:
                warnings.append(
                    f"temporal_warning: risk_free_rate={rate} may be stale (current ~4.6%)"
                )

        valuation_notes = details.get("valuation_notes", [])
        dcf_notes_str = " ".join(str(n) for n in valuation_notes).lower()
        if "ttm" in dcf_notes_str or "trailing" in dcf_notes_str:
            ev_multiple = dcf.get("selected_ev_ebitda_multiple") if isinstance(dcf, dict) else None
            if ev_multiple:
                warnings.append(
                    f"multiple_basis_warning: EV/EBITDA {ev_multiple}x basis (TTM vs forward) unclear"
                )

        start = pair.get("start")
        start_details = (
            start.get("details", {})
            if isinstance(start, dict) and isinstance(start.get("details"), dict)
            else {}
        )

        normalized.append(
            {
                "step_number": step_num,
                "agent_name": agent_name,
                "status": "success",
                "input_payload": start_details,
                "output_payload": details,
                "retrieval_scores": retrieval_scores,
                "warnings": warnings,
                "duration_ms": complete.get("duration_ms", 0) if isinstance(complete, dict) else 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "raw": complete,
            }
        )
        step_num += 1

    return {
        "normalized_steps": normalized,
        "pipeline_type": "equitylens",
        "total_steps": len(normalized),
    }


def _normalize_codesentinel(steps: list) -> dict:
    """CodeSentinel: aggregate streamed events per agent."""
    agent_events: dict[str, list] = {}
    finding_ids: set[str] = set()
    assessed_count = 0
    reported_count = 0

    for step in steps:
        if not isinstance(step, dict):
            continue
        name = str(step.get("name", "unknown"))
        metadata = step.get("metadata") if isinstance(step.get("metadata"), dict) else {}

        if name not in agent_events:
            agent_events[name] = []
        agent_events[name].append(step)

        if name == "agent3" and "finding_id" in metadata:
            finding_ids.add(str(metadata["finding_id"]))

        if name == "agent4" and "assessed" in metadata:
            assessed_count = int(metadata["assessed"])

        if name == "agent6" and "reported_findings" in metadata:
            reported_count = int(metadata["reported_findings"])

    total_findings = len(finding_ids)
    normalized = []
    step_num = 1

    for agent_name in ["agent1", "agent2", "agent3", "agent4", "agent5", "agent6"]:
        events = agent_events.get(agent_name, [])
        if not events:
            continue

        all_metadata: dict = {}
        for e in events:
            md = e.get("metadata")
            if isinstance(md, dict):
                all_metadata.update(md)

        warnings = []
        if agent_name == "agent4" and assessed_count < total_findings and total_findings > 0:
            warnings.append(
                f"race_condition: agent4 assessed {assessed_count} findings "
                f"but agent3 wrote {total_findings} total. "
                f"{total_findings - assessed_count} findings never assessed."
            )

        if agent_name == "agent6":
            if reported_count < assessed_count and assessed_count > 0:
                warnings.append(
                    f"findings_dropped: agent6 reported {reported_count} findings "
                    f"but agent4 assessed {assessed_count}. "
                    f"{assessed_count - reported_count} vulnerabilities silently dropped."
                )
            if reported_count < total_findings and total_findings > 0:
                warnings.append(
                    f"findings_suppressed: {total_findings} vulnerabilities found, "
                    f"only {reported_count} in final report."
                )

        retrieval_scores = None
        if agent_name == "agent2":
            cve_refs = all_metadata.get("cve_refs", [])
            pattern_count = all_metadata.get("pattern_count", 0)
            retrieval_scores = {"cve_refs": cve_refs, "pattern_count": pattern_count}

        normalized.append(
            {
                "step_number": step_num,
                "agent_name": agent_name,
                "status": "success",
                "input_payload": {"events": len(events)},
                "output_payload": {
                    "agent": agent_name,
                    "events": [e.get("message", "") for e in events],
                    "metadata": all_metadata,
                    "total_findings_written": total_findings if agent_name == "agent3" else None,
                    "assessed_count": assessed_count if agent_name == "agent4" else None,
                    "reported_count": reported_count if agent_name == "agent6" else None,
                },
                "retrieval_scores": retrieval_scores,
                "warnings": warnings,
                "duration_ms": sum(
                    float(e.get("duration_ms", 0) or 0)
                    for e in events
                    if isinstance(e, dict)
                ),
                "raw": events,
            }
        )
        step_num += 1

    return {
        "normalized_steps": normalized,
        "pipeline_type": "codesentinel",
        "total_steps": len(normalized),
        "summary": {
            "total_findings": total_findings,
            "assessed": assessed_count,
            "reported": reported_count,
            "dropped": max(0, total_findings - reported_count),
        },
    }


def _normalize_generic(steps: list) -> dict:
    """Fallback for unknown pipeline formats."""
    normalized = []
    for i, step in enumerate(steps):
        if not isinstance(step, dict):
            continue
        normalized.append(
            {
                "step_number": i + 1,
                "agent_name": step.get("name", step.get("agent_name", f"step_{i + 1}")),
                "status": step.get("status", "success"),
                "input_payload": step.get(
                    "input_payload",
                    step.get("input", step.get("input_snapshot", step.get("details", {}))),
                ),
                "output_payload": step.get(
                    "output_payload",
                    step.get("output", step.get("output_snapshot", step.get("payload", {}))),
                ),
                "retrieval_scores": step.get("retrieval_scores"),
                "warnings": step.get("warnings", []),
                "duration_ms": step.get("duration_ms", 0),
                "raw": step,
            }
        )
    return {
        "normalized_steps": normalized,
        "pipeline_type": "generic",
        "total_steps": len(normalized),
    }


def _parse_duration(started_at: Any, finished_at: Any) -> float:
    """Parse ISO timestamps into milliseconds."""
    if not started_at or not finished_at:
        return 0.0
    try:
        s = str(started_at).replace("Z", "+00:00")
        e = str(finished_at).replace("Z", "+00:00")
        start = datetime.fromisoformat(s)
        end = datetime.fromisoformat(e)
        return (end - start).total_seconds() * 1000
    except Exception:
        return 0.0


def detect_source_from_content(steps: list) -> str:
    """Infer source label from step payloads when client sends source: unknown."""
    if not steps:
        return "unknown"
    content = json.dumps(steps).lower()
    if any(k in content for k in ["intake", "triage", "patient", "medical", "drug", "clinical"]):
        return "medisync"
    if any(k in content for k in ["ticker", "dcf", "wacc", "ebitda", "portfolio"]):
        return "equitylens"
    if any(k in content for k in ["cve", "vuln", "exploit", "owasp", "cvss"]):
        return "codesentinel"
    if any(k in content for k in ["clause", "liability", "jurisdiction", "contract"]):
        return "nexusai"
    return "unknown"


def is_batch_payload(steps: list) -> bool:
    """True when steps look like a MediSync-style full batch."""
    if not steps or not isinstance(steps[0], dict):
        return False
    first = steps[0]
    if "step_index" in first:
        return True
    if "input" in first and "output" in first:
        return True
    return False
