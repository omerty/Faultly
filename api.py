from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from capture.autodiscovery import discover_pipeline, detect_failures
from capture.code_index import store_indexed_files, get_all_source_files
from capture.fix_applier import apply_fix as _apply_fix
from capture.normalizer import (
    detect_source_from_content,
    is_batch_payload,
    normalize_trace,
    parse_stored_steps_blob,
)
from capture.run_accumulator import accumulate_steps, clear_run, get_accumulated_steps
from capture.sandbox_runner import run_in_sandbox
from capture.models import Session, AgentRun, Base, engine, SourceFile, IndexedFunction
from capture.rca import generate_rca_from_text
from pydantic import BaseModel
import json
import time
import threading
import uuid
import re
from datetime import timezone, datetime
from typing import Any, Dict, List, Optional
from pathlib import Path

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class DiagnoseRequest(BaseModel):
    trace: str
    tools_context: str = ""
    framework: str = ""


_finalized_stream_runs: set[str] = set()
_TELEMETRY_PATH = Path("diagnose_telemetry.jsonl")


def _emit_telemetry(event: str, payload: Optional[dict] = None) -> None:
    try:
        rec = {
            "event": event,
            "ts": datetime.utcnow().replace(tzinfo=timezone.utc).isoformat().replace("+00:00", "Z"),
            "payload": payload or {},
        }
        _TELEMETRY_PATH.parent.mkdir(parents=True, exist_ok=True)
        with _TELEMETRY_PATH.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, default=str) + "\n")
    except Exception:
        # Telemetry should never break user-facing flows.
        pass


def _generate_rca_for_run(run_id: str) -> None:
    """Generate RCA asynchronously so /ingest returns quickly."""
    session = Session()
    try:
        run = session.query(AgentRun).filter(AgentRun.id == run_id).first()
        if not run or run.rca is not None or run.status != "failed":
            return

        from capture.rca import generate_rca

        try:
            rca = generate_rca(run)
            run.rca = json.dumps(rca)
            session.commit()
            print(f"[RCA] Generated for {run.id}")
        except Exception as e:
            print(f"[RCA] Failed for {run_id}: {e}")
            # One lightweight retry without blocking ingest path.
            try:
                time.sleep(1)
                rca = generate_rca(run)
                run.rca = json.dumps(rca)
                session.commit()
                print(f"[RCA] Retry succeeded for {run.id}")
            except Exception as e2:
                print(f"[RCA] Retry failed for {run_id}: {e2}")
                # Keep RCA coverage > 0% even if model is unavailable/slow.
                fallback_rca = {
                    "root_cause": (
                        f"Pipeline failed with {run.failure_type or 'unknown_failure'}: "
                        f"{str(run.error_message or 'No details available.')[:200]}"
                    ),
                    "failure_category": run.failure_type or "unknown_failure",
                    "category_explanation": (
                        "Automatic RCA model generation timed out or failed; "
                        "this is a deterministic fallback RCA."
                    ),
                    "evidence": {
                        "stage": "unknown",
                        "specific_data": str(run.error_message or "")[:300],
                        "impact": "Run failed and needs review.",
                    },
                    "fix": {
                        "description": (
                            "Reduce RCA prompt size or use a faster local model; "
                            "keep timeout/retry guardrails enabled."
                        ),
                        "code_snippet": (
                            "llm = build_chat_llm(json_object=True)\\n"
                            "# enforce timeout + fallback RCA on failure"
                        ),
                        "prevents": "RCA coverage dropping to 0% during model timeouts.",
                    },
                    "test_case": {
                        "input": run.input or "unknown",
                        "expected_behavior": "Failed run should have RCA attached.",
                        "actual_behavior": "Model-based RCA generation failed/timed out.",
                        "why_it_fails": "Local LLM latency or non-JSON/timeout response.",
                    },
                    "severity": "high",
                    "confidence": "medium",
                }
                run.rca = json.dumps(fallback_rca)
                session.commit()
                print(f"[RCA] Fallback stored for {run.id}")
    finally:
        session.close()


def _coalesce_pipeline_steps(payload: dict) -> list:
    for key in (
        "pipeline_steps",
        "steps",
        "pipelineSteps",
        "events",
        "execution_steps",
        "pipeline_trace",
    ):
        v = payload.get(key)
        if isinstance(v, list) and len(v) > 0:
            return v
    meta = payload.get("metadata")
    if isinstance(meta, dict):
        for key in (
            "pipeline_steps",
            "steps",
            "pipelineSteps",
            "events",
            "execution_steps",
            "trace_steps",
        ):
            v = meta.get(key)
            if isinstance(v, list) and len(v) > 0:
                return v
    return []


def _resolve_run_id(payload: dict, raw_steps: list) -> str:
    rid = str(payload.get("run_id") or "").strip()
    if rid:
        return rid
    meta = payload.get("metadata")
    if isinstance(meta, dict):
        mr = meta.get("run_id")
        if mr:
            return str(mr)
    if raw_steps and isinstance(raw_steps[0], dict):
        s0 = raw_steps[0]
        nested = s0.get("input")
        if isinstance(nested, dict) and nested.get("run_id"):
            return str(nested["run_id"])
        if s0.get("run_id"):
            return str(s0["run_id"])
    return str(uuid.uuid4())


def _resolve_source(payload: dict, raw_steps: list) -> str:
    src = str(payload.get("source") or "").strip()
    if src and src != "unknown":
        return src
    inferred = detect_source_from_content(raw_steps)
    if inferred != "unknown":
        return inferred
    return "unknown"


def _infer_source_id_from_run_input(run_input: str) -> str:
    """
    Parse source prefix from stored run input:
    e.g. "[medisync:abcd] ..." -> "medisync".
    """
    if not run_input:
        return "unknown"

    # Legacy shape: "[medisync:abcd] ..."
    if run_input.startswith("["):
        close_idx = run_input.find("]")
        if close_idx != -1:
            token = run_input[1:close_idx]
            if ":" in token:
                src = token.split(":", 1)[0].strip().lower()
                if src:
                    return src

    text = run_input.lower().strip()
    aliases = {
        "medisync": "medisync",
        "equitylens": "equitylens",
        "codesentinel": "codesentinel",
        "nexusai": "nexusai",
    }
    for prefix, sid in aliases.items():
        if text.startswith(prefix):
            return sid
    return "unknown"


def _to_iso_utc(dt) -> str:
    """
    Return stable ISO8601 with timezone for frontend relative-time parsing.
    DB datetimes are stored as naive UTC in this project.
    """
    if not dt:
        return ""
    try:
        if getattr(dt, "tzinfo", None) is None:
            dt = dt.replace(tzinfo=timezone.utc)
        else:
            dt = dt.astimezone(timezone.utc)
        return dt.isoformat().replace("+00:00", "Z")
    except Exception:
        return str(dt)


def _source_label(source: str) -> str:
    key = str(source or "").strip().lower()
    labels = {
        "medisync": "MediSync",
        "equitylens": "EquityLens",
        "codesentinel": "CodeSentinel",
        "nexusai": "NexusAI",
    }
    return labels.get(key, key.capitalize() if key else "Unknown")


def _failure_exec_summary(failure_type: str) -> str:
    mapping = {
        "shared_state_race_condition": "Race Condition",
        "temporal_context_collapse": "Stale Context",
        "multi_agent_context_loss": "Context Loss",
        "handoff_truncation": "Handoff Loss",
        "rag_quality_failure": "RAG Quality",
        "prompt_injection": "Prompt Injection",
        "semantic_drift_hallucination": "Semantic Drift",
    }
    return mapping.get((failure_type or "").strip().lower(), "Pipeline Failure")


def _derive_failure_origin(source: str, primary_failure: dict, pipeline_summary: str) -> str:
    """
    Human-readable source of failure for quick scanning in UI.
    """
    src = _source_label(source)
    if not primary_failure:
        return f"{src} - {pipeline_summary}"

    evidence = primary_failure.get("evidence") if isinstance(primary_failure, dict) else {}
    details = str(primary_failure.get("details", "")) if isinstance(primary_failure, dict) else ""
    stage = ""
    if isinstance(evidence, dict):
        stage = str(evidence.get("agent") or evidence.get("stage") or "").strip()
    if not stage:
        m = re.search(r"\b(agent[_\s-]?\d+[a-zA-Z0-9_\-\s]*)", details, re.I)
        if m:
            stage = m.group(1).strip()
    if stage:
        return f"{src} - {stage}"
    return f"{src} - {pipeline_summary}"


def _parse_steps_from_diagnose_trace(trace_text: str, tools_context: str, framework: str) -> list:
    """
    Best-effort parser for pasted traces in /diagnose.
    Accepts:
      - JSON array of steps
      - JSON object with steps/pipeline_steps/events/etc
      - fenced JSON blocks
      - raw text fallback
    """
    raw = (trace_text or "").strip()
    if not raw:
        return []

    def _decode_json_blob(text: str) -> Any:
        try:
            return json.loads(text)
        except Exception:
            return None

    parsed = _decode_json_blob(raw)
    if isinstance(parsed, list):
        return parsed
    if isinstance(parsed, dict):
        steps = _coalesce_pipeline_steps(parsed)
        if steps:
            return steps
        if isinstance(parsed.get("steps"), list):
            return parsed["steps"]

    fence = re.search(r"```(?:json)?\s*(.*?)```", raw, flags=re.DOTALL | re.IGNORECASE)
    if fence:
        inside = _decode_json_blob(fence.group(1).strip())
        if isinstance(inside, list):
            return inside
        if isinstance(inside, dict):
            steps = _coalesce_pipeline_steps(inside)
            if steps:
                return steps

    return [
        {
            "name": "pasted_trace",
            "agent_name": "pasted_trace",
            "status": "failed",
            "input_payload": {
                "trace_excerpt": raw[:1500],
                "tools_context": tools_context,
                "framework": framework,
            },
            "output_payload": {},
            "warnings": [],
        }
    ]


def _estimate_failure_evidence_strength(failure: dict) -> float:
    score = 0.25
    details = str(failure.get("details", ""))
    evidence = failure.get("evidence", {})
    if details:
        score += 0.2
    if len(details) > 120:
        score += 0.1
    if isinstance(evidence, dict):
        if evidence.get("agent") or evidence.get("stage"):
            score += 0.2
        if evidence.get("specific_data"):
            score += 0.2
        if any(k in evidence for k in ["stale_rate", "discrepancy_bps", "missing_fields", "target_key"]):
            score += 0.1
    return max(0.0, min(1.0, score))


def _rank_failure_hypotheses(failures: list, topology: dict) -> List[Dict[str, Any]]:
    severity_weight = {"critical": 1.0, "high": 0.8, "medium": 0.55, "low": 0.3}
    risk_surfaces = topology.get("risk_surfaces", []) if isinstance(topology, dict) else []
    risk_surface_count = len(risk_surfaces) if isinstance(risk_surfaces, list) else 0
    stage_names = [
        str(a.get("name", "")).lower()
        for a in (topology.get("agents", []) if isinstance(topology, dict) else [])
        if isinstance(a, dict)
    ]
    hypotheses = []
    for idx, f in enumerate(failures or []):
        if not isinstance(f, dict):
            continue
        sev = str(f.get("severity", "low")).lower()
        base = severity_weight.get(sev, 0.3)
        evidence_strength = _estimate_failure_evidence_strength(f)
        stage_hint = ""
        if isinstance(f.get("evidence"), dict):
            stage_hint = str(f["evidence"].get("agent") or f["evidence"].get("stage") or "")
        stage_match = 1.0 if stage_hint and any(stage_hint.lower() in s for s in stage_names) else 0.0
        surface_boost = min(0.12, risk_surface_count * 0.01)
        rank_score = round((base * 0.45 + evidence_strength * 0.35 + stage_match * 0.12 + surface_boost), 4)
        hypotheses.append(
            {
                "rank": idx + 1,
                "type": f.get("type"),
                "severity": sev,
                "details": f.get("details"),
                "evidence": f.get("evidence", {}),
                "evidence_strength": evidence_strength,
                "stage_match": bool(stage_match),
                "score": rank_score,
            }
        )
    hypotheses.sort(key=lambda h: h.get("score", 0), reverse=True)
    for i, h in enumerate(hypotheses, start=1):
        h["rank"] = i
    return hypotheses


def _compute_diagnose_confidence(hypotheses: list, topology: dict, failures_found: int) -> dict:
    if not hypotheses:
        return {
            "tier": "low",
            "score": 20,
            "signals": {
                "failures_found": failures_found,
                "reason": "No deterministic failure hypothesis matched",
            },
        }
    top = hypotheses[0]
    score = 35
    sev = str(top.get("severity", "low"))
    if sev == "critical":
        score += 25
    elif sev == "high":
        score += 18
    elif sev == "medium":
        score += 12
    evidence_strength = float(top.get("evidence_strength", 0))
    score += int(evidence_strength * 20)
    if top.get("stage_match"):
        score += 8
    if failures_found > 1:
        score += 6
    if isinstance(topology, dict) and int(topology.get("agent_count", 0) or 0) > 1:
        score += 4
    score = max(0, min(100, score))
    tier = "high" if score >= 75 else "medium" if score >= 45 else "low"
    return {
        "tier": tier,
        "score": score,
        "signals": {
            "failures_found": failures_found,
            "top_hypothesis_type": top.get("type"),
            "top_hypothesis_severity": sev,
            "top_hypothesis_score": top.get("score"),
            "evidence_strength": evidence_strength,
            "agent_count": topology.get("agent_count") if isinstance(topology, dict) else None,
        },
    }


def _deterministic_rca_from_failure(primary_failure: dict, original_trace: str) -> dict:
    failure_type = str((primary_failure or {}).get("type") or "unknown_failure")
    details = str((primary_failure or {}).get("details") or "")
    evidence = (primary_failure or {}).get("evidence") if isinstance(primary_failure, dict) else {}
    if not isinstance(evidence, dict):
        evidence = {}
    stage = str(evidence.get("agent") or evidence.get("stage") or "").strip()
    if not stage:
        m = re.search(r"\b(agent[_\s-]?\d+[a-zA-Z0-9_\-\s]*)", details, re.I)
        stage = m.group(1).strip() if m else "unknown"

    templates = {
        "shared_state_race_condition": {
            "root_cause": f"{stage} consumed partial shared state, causing a race condition: {details}",
            "fix": {
                "description": "Guard shared-state writes and validate completeness before downstream assessment.",
                "code_snippet": (
                    "def _validate_findings_completeness(total_expected, findings_written):\n"
                    "    if total_expected is not None and len(findings_written or []) < int(total_expected):\n"
                    "        raise ValueError('incomplete findings set')\n"
                    "    return True\n"
                ),
                "prevents": "Partial-state reads and dropped findings in asynchronous agent handoffs.",
            },
        },
        "temporal_context_collapse": {
            "root_cause": f"{stage} used stale temporal assumptions: {details}",
            "fix": {
                "description": "Reject stale temporal inputs before valuation/report generation.",
                "code_snippet": (
                    "def _validate_temporal_inputs(risk_free_rate):\n"
                    "    if float(risk_free_rate) < 4.0:\n"
                    "        raise ValueError('stale risk_free_rate')\n"
                    "    return risk_free_rate\n"
                ),
                "prevents": "Propagation of stale market assumptions across financial agents.",
            },
        },
        "multi_agent_context_loss": {
            "root_cause": f"{stage} dropped required context during handoff: {details}",
            "fix": {
                "description": "Enforce strict handoff schema validation between agents.",
                "code_snippet": (
                    "from pydantic import BaseModel\n\n"
                    "class HandoffSchema(BaseModel):\n"
                    "    jurisdiction: str\n"
                    "    order_id: str\n\n"
                    "def validate_handoff(payload: dict) -> dict:\n"
                    "    return HandoffSchema(**payload).dict()\n"
                ),
                "prevents": "Silent context drops that change downstream decision behavior.",
            },
        },
        "handoff_truncation": {
            "root_cause": f"{stage} produced truncated payload at handoff boundary: {details}",
            "fix": {
                "description": "Validate required payload fields before returning handoff object.",
                "code_snippet": (
                    "def _validate_handoff_payload(payload):\n"
                    "    required = ['jurisdiction', 'governing_law', 'clause_scope']\n"
                    "    missing = [k for k in required if k not in payload]\n"
                    "    if missing:\n"
                    "        raise ValueError(f'missing fields: {missing}')\n"
                    "    return payload\n"
                ),
                "prevents": "Data truncation and incomplete legal/ops context transfer.",
            },
        },
    }
    chosen = templates.get(
        failure_type,
        {
            "root_cause": details or f"Detected {failure_type} from normalized trace evidence.",
            "fix": {
                "description": "Add explicit validator/guard at the failing stage.",
                "code_snippet": "# Add type-specific guard around the failing transformation step.",
                "prevents": "Recurrence of the same failure signature.",
            },
        },
    )
    return {
        "failure_category": failure_type,
        "root_cause": chosen["root_cause"],
        "evidence": {
            "stage": stage,
            "specific_data": details[:300],
            "impact": "Failure signature reproduced in normalized trace and should be blocked at source.",
        },
        "test_case": {
            "input": original_trace[:180],
            "expected_behavior": "Pipeline preserves integrity checks and rejects invalid intermediate state.",
            "actual_behavior": details[:200] or f"{failure_type} observed in trace.",
            "why_it_fails": f"Missing guardrails for {failure_type}.",
        },
        "fix": chosen["fix"],
        "severity": str((primary_failure or {}).get("severity") or "high"),
        "confidence": "high",
    }


def _align_rca_with_primary_failure(
    rca: dict,
    primary_failure: Optional[dict],
    original_trace: str,
) -> dict:
    if not isinstance(rca, dict):
        rca = {}
    if not primary_failure:
        return rca
    primary_type = str(primary_failure.get("type") or "").strip()
    llm_type = str(rca.get("failure_category") or "").strip()
    if not primary_type:
        return rca
    if llm_type and llm_type != primary_type:
        aligned = _deterministic_rca_from_failure(primary_failure, original_trace)
        aligned["model_category_disagreed"] = llm_type
        aligned["alignment_mode"] = "deterministic_override"
        return aligned
    rca["failure_category"] = primary_type
    rca["alignment_mode"] = "deterministic_match"
    return rca


def _has_index_for_source(source_id: str) -> bool:
    session = Session()
    try:
        return (
            session.query(IndexedFunction)
            .filter(IndexedFunction.source_id == source_id)
            .count()
            > 0
        )
    finally:
        session.close()


def _compute_fix_confidence(
    fix_result: dict,
    sandbox_result: dict,
    sandbox_attempts: list,
    mode: str,
) -> dict:
    """
    Confidence model for whether a generated fix is safe to promote.
    Score is 0-100 and intentionally conservative.
    """
    score = 0
    if sandbox_result.get("fix_worked"):
        score += 50
    else:
        return {
            "confidence_score": 0,
            "confidence_tier": "low",
            "open_pr_recommended": False,
            "signals": {"sandbox_passed": False},
        }

    if mode == "integration":
        score += 25
    else:
        score += 10

    selected_idx = (fix_result or {}).get("selected_candidate_index", 0)
    if selected_idx == 0:
        score += 10
    elif selected_idx == 1:
        score += 5

    attempts = len(sandbox_attempts or [])
    if attempts <= 1:
        score += 10
    elif attempts == 2:
        score += 5

    checks = sandbox_result.get("checks") or []
    if isinstance(checks, list):
        passed_checks = [c for c in checks if isinstance(c, dict) and c.get("passed")]
        score += min(len(passed_checks), 5)

    structured = sandbox_result.get("structured_result") or {}
    if not isinstance(structured, dict):
        structured = {}
    delta_signals = structured.get("delta_signals") or {}
    if not isinstance(delta_signals, dict):
        delta_signals = {}
    delta_proof_passed = structured.get("delta_proof_passed")
    delta_supported = delta_signals.get("delta_supported")

    if delta_proof_passed is False:
        score = min(score, 45)
    if delta_signals.get("patched_failure_signature_present") is True:
        score = min(score, 35)
    if delta_signals.get("baseline_failure_signature_present") is False:
        score = min(score, 40)
    if delta_supported is False or delta_supported is None:
        score = min(score, 50)
    if delta_signals.get("baseline_failure_signature_present") is None:
        score = min(score, 50)
    if delta_signals.get("patched_failure_signature_present") is None:
        score = min(score, 50)

    stdout_text = str(sandbox_result.get("stdout") or "")
    # Cap confidence when sandbox executed only generic/no-op checks.
    if (
        "No specific checks for this failure type" in stdout_text
        or "signature-specific replay not implemented" in stdout_text
    ):
        score = min(score, 45)

    score = max(0, min(100, int(score)))
    if score >= 85:
        tier = "high"
    elif score >= 70:
        tier = "medium"
    else:
        tier = "low"

    return {
        "confidence_score": score,
        "confidence_tier": tier,
        "open_pr_recommended": score >= 85 and delta_proof_passed is not False,
        "signals": {
            "sandbox_passed": bool(sandbox_result.get("fix_worked")),
            "mode": mode,
            "selected_candidate_index": selected_idx,
            "attempt_count": attempts,
            "passed_check_count": len([c for c in checks if isinstance(c, dict) and c.get("passed")]),
            "delta_proof_passed": delta_proof_passed,
            "delta_supported": delta_supported,
            "delta_signals": delta_signals,
            "generic_checks_detected": (
                "No specific checks for this failure type" in stdout_text
                or "signature-specific replay not implemented" in stdout_text
            ),
        },
    }


def _coalesce_repo_files(payload: dict, metadata: dict) -> list:
    """
    Optional code-index payload that can be shipped with /ingest.
    Expected item shape matches /index `files` schema.
    """
    candidates = [
        payload.get("repo_files"),
        payload.get("source_files"),
        metadata.get("repo_files") if isinstance(metadata, dict) else None,
        metadata.get("source_files") if isinstance(metadata, dict) else None,
        (metadata.get("index_payload") or {}).get("files") if isinstance(metadata, dict) else None,
    ]
    for c in candidates:
        if isinstance(c, list) and c:
            return c
    return []


def _looks_like_index_files(files: list) -> bool:
    if not isinstance(files, list) or not files:
        return False
    first = files[0]
    if not isinstance(first, dict):
        return False
    return "path" in first and "source" in first and "functions" in first


def _attach_index_required_fields(resp: dict, source: str, warning: str) -> dict:
    resp["source_indexed"] = False
    resp["index_warning"] = warning
    resp["action_required"] = "send_repo_index"
    resp["required_source_id"] = source
    resp["required_endpoint"] = "/index"
    resp["required_payload_shape"] = {
        "source_id": source,
        "files": [
            {
                "path": "relative/path.py",
                "source": "...full file source...",
                "functions": [
                    {
                        "name": "func_name",
                        "line_start": 1,
                        "line_end": 20,
                        "source": "...function source...",
                        "patterns": [],
                        "inferred_role": "unknown",
                        "calls": [],
                    }
                ],
            }
        ],
    }
    return resp


def _process_complete_run(
    source: str,
    run_id: str,
    raw_steps: list,
    metadata: dict,
) -> dict:
    normalized_bundle = normalize_trace(source, run_id, raw_steps, metadata or {})
    steps = normalized_bundle["normalized_steps"]
    pipeline_type = normalized_bundle.get("pipeline_type", "generic")

    topology = discover_pipeline(steps)
    if topology.get("error"):
        raise HTTPException(status_code=400, detail=topology["error"])

    failures = detect_failures(steps=steps, topology=topology)
    pipeline_summary = topology.get("pipeline_summary", f"{pipeline_type} pipeline")

    primary_failure = failures[0] if failures else None
    summary = _failure_exec_summary(primary_failure["type"]) if primary_failure else "Success"
    input_label = _derive_failure_origin(source, primary_failure or {}, pipeline_summary)

    session = Session()
    run = AgentRun(
        id=str(uuid.uuid4()),
        input=input_label,
        summary=summary,
        status="failed" if failures else "success",
        failure_type=primary_failure["type"] if primary_failure else None,
        error_message=primary_failure["details"] if primary_failure else None,
        steps={
            "steps": steps,
            "all_failures": failures,
            "pipeline_type": pipeline_type,
        },
        duration_ms=sum(float(s.get("duration_ms", 0) or 0) for s in steps),
    )
    session.add(run)
    session.commit()

    if failures:
        threading.Thread(
            target=_generate_rca_for_run,
            args=(run.id,),
            daemon=True,
        ).start()

    result = {
        "faultly_run_id": run.id,
        "source_run_id": run_id,
        "pipeline_type": pipeline_type,
        "topology_detected": topology,
        "normalized_step_count": len(steps),
        "failures_found": len(failures),
        "failures": failures,
        "status": run.status,
        "rca_generated": run.rca is not None,
    }
    session.close()

    if failures:
        print(f"\n[Faultly] {source} — {len(failures)} failure(s):")
        for f in failures:
            detail = str(f.get("details", ""))[:80]
            print(f"  → {f.get('type')} ({f.get('severity')}): {detail}")

    return result


@app.get("/runs")
def get_runs():
    session = Session()
    runs = session.query(AgentRun).filter(
        AgentRun.status.in_(["success", "failed"])
    ).order_by(AgentRun.started_at.desc()).limit(50).all()
    
    result = []
    for r in runs:
        result.append({
            "run_id": r.id,
            "id": r.id,
            "input": r.input,
            "summary": r.summary,
            "status": r.status,
            "failure_type": r.failure_type,
            "duration_ms": r.duration_ms,
            "timestamp": _to_iso_utc(r.started_at),
            "started_at": _to_iso_utc(r.started_at),
            "has_rca": r.rca is not None
        })
    session.close()
    return result

@app.get("/runs/{run_id}")
def get_run(run_id: str):
    session = Session()
    r = session.query(AgentRun).filter(AgentRun.id == run_id).first()
    if not r:
        return {"error": "not found"}

    steps_list, all_failures, _ptype = parse_stored_steps_blob(r.steps)

    trace = ""
    if steps_list:
        trace = json.dumps(steps_list, indent=2)
    elif r.steps:
        if isinstance(r.steps, str):
            trace = r.steps
        else:
            trace = json.dumps(r.steps, indent=2)
    elif r.error_message:
        trace = r.error_message

    result = {
        "run_id": r.id,
        "id": r.id,
        "input": r.input,
        "summary": r.summary,
        "status": r.status,
        "failure_type": r.failure_type,
        "error_message": r.error_message,
        "duration_ms": r.duration_ms,
        "timestamp": _to_iso_utc(r.started_at),
        "started_at": _to_iso_utc(r.started_at),
        "steps": steps_list,
        "all_failures": all_failures,
        "trace": trace,
        "rca": json.loads(r.rca) if r.rca else None,
        "sandbox_payload": json.loads(r.sandbox_result) if r.sandbox_result else None,
    }
    session.close()
    return result


@app.post("/telemetry")
async def ingest_telemetry(payload: dict):
    if not isinstance(payload, dict):
        return {"ok": False, "error": "payload must be object"}
    _emit_telemetry(
        event=str(payload.get("event") or "frontend.event"),
        payload={
            "meta": payload.get("meta", {}),
            "run_id": payload.get("run_id"),
            "source": "frontend",
        },
    )
    return {"ok": True}


@app.post("/diagnose")
async def diagnose(payload: DiagnoseRequest):
    if not payload.trace or len(payload.trace.strip()) < 20:
        return {"error": "Trace is too short to analyze"}
    started_at = time.time()
    _emit_telemetry(
        "diagnose.submitted",
        {
            "trace_length": len(payload.trace or ""),
            "has_tools": bool(payload.tools_context),
            "has_framework": bool(payload.framework),
        },
    )

    raw_steps = _parse_steps_from_diagnose_trace(
        trace_text=payload.trace,
        tools_context=payload.tools_context,
        framework=payload.framework,
    )
    source = detect_source_from_content(raw_steps)
    source = source if source != "unknown" else "manual"
    source_run_id = f"diag-{uuid.uuid4().hex[:10]}"

    normalized_bundle = normalize_trace(
        source=source,
        run_id=source_run_id,
        steps=raw_steps,
        metadata={"framework": payload.framework, "tools_context": payload.tools_context},
    )
    steps = normalized_bundle.get("normalized_steps", [])
    if not steps:
        steps = _parse_steps_from_diagnose_trace(payload.trace, payload.tools_context, payload.framework)
    pipeline_type = normalized_bundle.get("pipeline_type", "generic")

    topology = discover_pipeline(steps) if steps else {"error": "no steps provided"}
    if isinstance(topology, dict) and topology.get("error"):
        topology = {
            "framework": payload.framework or "custom",
            "agent_count": 1,
            "agents": [{"name": "pasted_trace", "inferred_role": "unknown"}],
            "risk_surfaces": [],
            "pipeline_summary": "manual diagnose trace",
        }
    failures = detect_failures(steps=steps, topology=topology)
    hypotheses = _rank_failure_hypotheses(failures=failures, topology=topology)
    primary_failure = next(
        (f for f in failures if f.get("type") == hypotheses[0].get("type")),
        failures[0] if failures else None,
    )

    pipeline_summary = topology.get("pipeline_summary", f"{pipeline_type} pipeline")
    input_label = _derive_failure_origin(source, primary_failure or {}, pipeline_summary)
    summary = _failure_exec_summary(primary_failure["type"]) if primary_failure else "Needs Review"
    diagnose_conf = _compute_diagnose_confidence(
        hypotheses=hypotheses,
        topology=topology,
        failures_found=len(failures),
    )

    session = Session()
    computed_duration_ms = (
        sum(float(s.get("duration_ms", 0) or 0) for s in steps) if isinstance(steps, list) else 0
    )
    if computed_duration_ms <= 0:
        computed_duration_ms = max(300, len(steps) * 250 if isinstance(steps, list) else 300)

    run = AgentRun(
        id=str(uuid.uuid4()),
        input=input_label,
        summary=summary,
        status="failed",
        failure_type=primary_failure["type"] if primary_failure else "unknown_failure",
        error_message=(
            primary_failure.get("details")
            if primary_failure
            else f"No detector matched; fallback analyze raw trace. {payload.trace[:240]}"
        ),
        steps={
            "steps": steps,
            "all_failures": failures,
            "pipeline_type": pipeline_type,
            "topology": topology,
            "diagnose_hypotheses": hypotheses,
            "raw_trace_excerpt": payload.trace[:1800],
        },
        duration_ms=computed_duration_ms,
    )
    session.add(run)
    session.commit()

    try:
        rca = generate_rca_from_text(
            trace_text=payload.trace,
            tools_context=payload.tools_context,
            framework=payload.framework,
            failure_hints=failures,
            selected_failure=primary_failure,
            topology=topology,
            pipeline_type=pipeline_type,
        )
        rca = _align_rca_with_primary_failure(rca, primary_failure, payload.trace)
        if primary_failure and not rca.get("failure_category"):
            rca["failure_category"] = primary_failure["type"]
        if not primary_failure and not rca.get("failure_category"):
            rca["failure_category"] = "unknown_failure"
        rca["diagnose_hypotheses"] = hypotheses
        rca["diagnose_confidence_signals"] = diagnose_conf["signals"]
        rca["confidence"] = diagnose_conf["tier"]
        run.rca = json.dumps(rca)
        run.failure_type = rca.get("failure_category", run.failure_type or "unknown_failure")
        run.summary = _failure_exec_summary(run.failure_type)
        session.commit()
        _emit_telemetry(
            "diagnose.completed",
            {
                "run_id": run.id,
                "latency_ms": round((time.time() - started_at) * 1000),
                "failure_category": run.failure_type,
                "hypothesis_count": len(hypotheses),
                "confidence": rca.get("confidence"),
            },
        )
        return {
            "run_id": run.id,
            "rca": rca,
            "hypotheses": hypotheses,
            "topology": topology,
            "confidence_signals": diagnose_conf["signals"],
        }
    except Exception as e:
        fallback = {
            "failure_category": run.failure_type or "unknown_failure",
            "root_cause": run.error_message or "Unable to derive structured root cause from trace.",
            "evidence": {
                "stage": ((primary_failure or {}).get("evidence") or {}).get("agent", "pasted_trace"),
                "specific_data": str(run.error_message or "")[:260],
                "impact": "Diagnosis fell back due to RCA generation error.",
            },
            "fix": {
                "description": "Provide a structured JSON trace to improve diagnose precision.",
                "code_snippet": "# Fallback RCA: inspect run hypotheses and rerun diagnose.",
                "prevents": "Model-only classification failures on low-structure traces.",
            },
            "test_case": {
                "input": payload.trace[:160],
                "expected_behavior": "Structured RCA generated successfully",
                "actual_behavior": str(e),
                "why_it_fails": "RCA generation path raised before parse",
            },
            "severity": "high",
            "confidence": diagnose_conf["tier"],
            "diagnose_hypotheses": hypotheses,
            "diagnose_confidence_signals": diagnose_conf["signals"],
        }
        run.rca = json.dumps(fallback)
        session.commit()
        _emit_telemetry(
            "diagnose.completed",
            {
                "run_id": run.id,
                "latency_ms": round((time.time() - started_at) * 1000),
                "failure_category": fallback.get("failure_category"),
                "hypothesis_count": len(hypotheses),
                "confidence": fallback.get("confidence"),
                "fallback_used": True,
            },
        )
        return {"run_id": run.id, "rca": fallback, "hypotheses": hypotheses, "topology": topology}
    finally:
        session.close()


@app.post("/ingest")
async def ingest_trace(payload: dict):
    """
    Universal ingest: batch (e.g. MediSync) or streamed chunks (CodeSentinel / EquityLens).
    Raw steps are normalized, then topology + failure detection + optional RCA.
    """
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Request body must be a JSON object")

    raw_steps = _coalesce_pipeline_steps(payload)
    run_id = _resolve_run_id(payload, raw_steps)
    source = _resolve_source(payload, raw_steps)
    metadata = payload.get("metadata") if isinstance(payload.get("metadata"), dict) else {}
    repo_files = _coalesce_repo_files(payload, metadata)

    if not raw_steps:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "empty_pipeline_steps",
                "message": "Ingest needs a non-empty JSON array of step objects.",
                "send_as": [
                    "Top-level: pipeline_steps, steps, pipelineSteps, events, execution_steps, or pipeline_trace",
                    "Or under metadata: pipeline_steps / steps / events / …",
                ],
                "resolved_run_id": run_id,
                "resolved_source": source,
            },
        )

    if run_id in _finalized_stream_runs:
        return {"status": "already_processed", "run_id": run_id}

    index_result = None
    index_warning = None
    if repo_files:
        if _looks_like_index_files(repo_files):
            index_result = store_indexed_files(source, repo_files)
        else:
            index_warning = (
                "repo_files/source_files provided but invalid schema. "
                "Expected list of {path, source, functions[]} entries."
            )

    if is_batch_payload(raw_steps):
        result = _process_complete_run(source, run_id, raw_steps, metadata)
        if index_result:
            result["source_indexed"] = True
            result["index_summary"] = index_result
        elif not _has_index_for_source(source):
            warning = (
                f"No index available for source '{source}'. "
                "Include repo_files/source_files with /ingest or call POST /index."
            )
            _attach_index_required_fields(result, source, warning)
        if index_warning:
            result["index_warning"] = index_warning
        return result

    is_final = accumulate_steps(source, run_id, raw_steps)
    if is_final:
        all_steps = get_accumulated_steps(run_id)
        clear_run(run_id)
        _finalized_stream_runs.add(run_id)
        result = _process_complete_run(source, run_id, all_steps, metadata)
        if index_result:
            result["source_indexed"] = True
            result["index_summary"] = index_result
        elif not _has_index_for_source(source):
            warning = (
                f"No index available for source '{source}'. "
                "Include repo_files/source_files with /ingest or call POST /index."
            )
            _attach_index_required_fields(result, source, warning)
        if index_warning:
            result["index_warning"] = index_warning
        return result

    pending = {
        "status": "accumulating",
        "run_id": run_id,
        "source": source,
        "steps_received": len(get_accumulated_steps(run_id)),
    }
    if index_result:
        pending["source_indexed"] = True
        pending["index_summary"] = index_result
    elif not _has_index_for_source(source):
        warning = (
            f"No index available for source '{source}'. "
            "Include repo_files/source_files with /ingest or call POST /index."
        )
        _attach_index_required_fields(pending, source, warning)
    elif index_warning:
        pending["index_warning"] = index_warning
    return pending


@app.post("/index")
async def index_source_code(payload: dict):
    """
    Receives scanned codebase from the CLI.
    Stores source files and builds attribution index.
    """
    source_id = payload.get("source_id", "unknown")
    files = payload.get("files", [])

    if not files:
        return {"error": "no files in payload"}

    # Store everything
    result = store_indexed_files(source_id, files)

    return {
        "indexed": True,
        "source_id": source_id,
        "files_stored": result["files_stored"],
        "functions_indexed": result["functions_indexed"],
        "handoff_points": result["handoff_points"],
        "state_mutations": result["state_mutations"],
    }


@app.get("/sources/{source_id}")
async def list_source_files(source_id: str):
    session = Session()
    files = session.query(SourceFile).filter(SourceFile.source_id == source_id).all()
    functions = session.query(IndexedFunction).filter(IndexedFunction.source_id == source_id).all()
    session.close()

    return {
        "source_id": source_id,
        "files": [
            {
                "path": f.relative_path,
                "size": f.file_size,
                "indexed_at": str(f.indexed_at),
            }
            for f in files
        ],
        "functions": [
            {
                "name": fn.name,
                "file": fn.relative_path,
                "role": fn.inferred_role,
                "patterns": fn.patterns,
                "lines": f"{fn.line_start}-{fn.line_end}",
            }
            for fn in functions
        ],
        "total_files": len(files),
        "total_functions": len(functions),
    }


@app.post("/runs/{run_id}/apply-fix")
async def apply_fix_endpoint(run_id: str, payload: dict = {}):
    source_id = payload.get("source_id")
    if not source_id:
        session = Session()
        run = session.query(AgentRun).filter(AgentRun.id == run_id).first()
        inferred = _infer_source_id_from_run_input(run.input if run else "")
        session.close()
        source_id = inferred if inferred != "unknown" else "nexusai"
    result = _apply_fix(source_id=source_id, run_id=run_id)
    if not result.get("success"):
        result["source_id_used"] = source_id
    return result


@app.post("/runs/{run_id}/sandbox")
async def run_sandbox_endpoint(run_id: str, payload: dict = {}):
    """
    Full flow: apply fix → run in E2B sandbox → return verdict.
    One endpoint does everything.
    """
    source_id = payload.get("source_id")
    started_at = time.time()
    if not source_id:
        session = Session()
        run = session.query(AgentRun).filter(AgentRun.id == run_id).first()
        inferred = _infer_source_id_from_run_input(run.input if run else "")
        session.close()
        source_id = inferred if inferred != "unknown" else "nexusai"

    if not _has_index_for_source(source_id):
        return {
            "success": False,
            "error": (
                f"No indexed functions found for source_id='{source_id}'. "
                "Run POST /index with this source_id first."
            ),
            "stage": "fix_applier",
            "source_id_used": source_id,
        }
    mode = payload.get("mode", "targeted")
    dependencies = payload.get("dependencies")
    candidate_index = payload.get("candidate_index", 0)
    try:
        candidate_index = int(candidate_index)
    except Exception:
        candidate_index = 0
    manual_candidate_selected = "candidate_index" in payload
    auto_select_candidates = payload.get(
        "auto_select_candidates", not manual_candidate_selected
    )
    max_candidates = payload.get("max_candidates", 3)
    try:
        max_candidates = int(max_candidates)
    except Exception:
        max_candidates = 3
    max_candidates = max(1, min(max_candidates, 5))
    if mode not in {"targeted", "integration"}:
        return {"success": False, "error": "mode must be 'targeted' or 'integration'"}

    # Step 1: Apply fix and get patched source
    fix_result = _apply_fix(source_id=source_id, run_id=run_id)

    if not fix_result.get("success"):
        return {
            "success": False,
            "error": fix_result.get("error"),
            "stage": "fix_applier",
            "source_id_used": source_id,
        }

    candidate_patches = fix_result.get("candidate_patches") or []
    if not candidate_patches:
        candidate_patches = [
            {
                "source_file": fix_result["source_file"],
                "target_function": fix_result["target_function"],
                "target_lines": fix_result["target_lines"],
                "original_source": fix_result.get("original_source"),
                "patched_source": fix_result["patched_source"],
                "diff": fix_result["diff"],
                "candidate": {},
            }
        ]
    safe_index = max(0, min(candidate_index, len(candidate_patches) - 1))

    # Step 2: Get original input for replay
    session = Session()
    run = session.query(AgentRun).filter(AgentRun.id == run_id).first()
    original_input = run.input if run else "unknown input"
    trace_steps, _, _ = parse_stored_steps_blob(run.steps if run else None)
    if len(trace_steps) > 120:
        trace_steps = trace_steps[:120]
    failure_context = {
        "error_message": run.error_message if run else "",
        "failure_type": run.failure_type if run else "",
    }
    if run and run.rca:
        try:
            rca_obj = json.loads(run.rca) if isinstance(run.rca, str) else run.rca
            failure_context["rca_evidence"] = (
                (rca_obj or {}).get("evidence", {}) if isinstance(rca_obj, dict) else {}
            )
        except Exception:
            failure_context["rca_evidence"] = str(run.rca)[:500]
    session.close()

    print(f"\n[Sandbox] Starting for run {run_id}")
    print(f"[Sandbox] Failure: {fix_result['failure_type']}")
    _emit_telemetry(
        "sandbox.run_started",
        {
            "run_id": run_id,
            "mode": mode,
            "source_id": source_id,
            "failure_type": fix_result.get("failure_type"),
        },
    )

    repo_snapshot = get_all_source_files(source_id) if mode == "integration" else None

    # Step 3: Run in E2B, optionally auto-trying multiple candidates.
    if auto_select_candidates:
        candidate_indices = list(range(0, min(len(candidate_patches), max_candidates)))
    else:
        candidate_indices = [safe_index]

    sandbox_attempts = []
    selected_candidate_idx = candidate_indices[0]
    sandbox_result = None
    selected_patch = candidate_patches[selected_candidate_idx]
    for idx in candidate_indices:
        chosen = candidate_patches[idx]
        print(f"[Sandbox] Candidate #{idx} file={chosen['source_file']} fn={chosen['target_function']}")
        current_result = run_in_sandbox(
            patched_source=chosen["patched_source"],
            source_file=chosen["source_file"],
            failure_type=fix_result["failure_type"],
            original_input=original_input,
            run_id=run_id,
            mode=mode,
            original_source=chosen.get("original_source"),
            dependencies=dependencies if isinstance(dependencies, list) else None,
            repo_files=repo_snapshot,
            failure_context=failure_context,
            trace_steps=trace_steps if isinstance(trace_steps, list) else None,
        )
        sandbox_attempts.append(
            {
                "candidate_index": idx,
                "source_file": chosen["source_file"],
                "target_function": chosen["target_function"],
                "target_lines": chosen["target_lines"],
                "verdict": current_result.get("verdict"),
                "fix_worked": current_result.get("fix_worked"),
                "duration_ms": current_result.get("duration_ms"),
                "error": current_result.get("error"),
                "sandbox": current_result,
            }
        )
        sandbox_result = current_result
        selected_candidate_idx = idx
        selected_patch = chosen
        if current_result.get("fix_worked"):
            print(f"[Sandbox] Candidate #{idx} PASSED — stopping auto replay.")
            break

    stored = {
        "patched_source": selected_patch["patched_source"],
        "original_source": selected_patch.get("original_source"),
        "fix_applied": {
            "source_file": selected_patch["source_file"],
            "target_function": selected_patch["target_function"],
            "target_lines": selected_patch["target_lines"],
            "fix_description": fix_result["fix_description"],
            "diff": selected_patch["diff"],
            "selected_candidate_index": selected_candidate_idx,
            "candidate_count": len(candidate_patches) if candidate_patches else 1,
            "auto_select_candidates": bool(auto_select_candidates),
            "max_candidates": max_candidates,
        },
        "sandbox": sandbox_result,
        "sandbox_attempts": sandbox_attempts,
        "mode": mode,
        "verdict": sandbox_result.get("verdict"),
        "fix_worked": sandbox_result.get("fix_worked"),
    }
    confidence = _compute_fix_confidence(
        fix_result=fix_result,
        sandbox_result=sandbox_result or {},
        sandbox_attempts=sandbox_attempts,
        mode=mode,
    )
    stored["confidence"] = confidence
    _emit_telemetry(
        "sandbox.confidence_scored",
        {
            "run_id": run_id,
            "confidence_score": confidence.get("confidence_score"),
            "confidence_tier": confidence.get("confidence_tier"),
            "open_pr_recommended": confidence.get("open_pr_recommended"),
            "signals": confidence.get("signals"),
        },
    )

    # Step 4: Store result (full payload for dashboard + regression tests)
    session = Session()
    run = session.query(AgentRun).filter(AgentRun.id == run_id).first()
    if run:
        run.sandbox_result = json.dumps(stored)
        session.commit()
    session.close()
    _emit_telemetry(
        "sandbox.run_finished",
        {
            "run_id": run_id,
            "verdict": sandbox_result.get("verdict"),
            "fix_worked": sandbox_result.get("fix_worked"),
            "duration_ms": round((time.time() - started_at) * 1000),
            "selected_candidate_index": selected_candidate_idx,
            "attempt_count": len(sandbox_attempts),
            "delta_proof_passed": (
                ((sandbox_result.get("structured_result") or {}).get("delta_proof_passed"))
                if isinstance(sandbox_result, dict)
                else None
            ),
        },
    )

    return {
        "run_id": run_id,
        "patched_source": selected_patch["patched_source"],
        "fix_applied": stored["fix_applied"],
        "candidate_patches": candidate_patches,
        "sandbox_attempts": sandbox_attempts,
        "sandbox": sandbox_result,
        "confidence": confidence,
        "mode": mode,
        "verdict": sandbox_result.get("verdict"),
        "fix_worked": sandbox_result.get("fix_worked"),
        "open_pr_recommended": confidence.get("open_pr_recommended", False),
    }


@app.post("/runs/{run_id}/regression-test")
async def generate_regression_test(run_id: str, payload: dict = {}):
    """
    Takes a passing sandbox result and generates
    a permanent regression test file.
    """
    session = Session()
    run = session.query(AgentRun).filter(AgentRun.id == run_id).first()

    if not run or not run.sandbox_result:
        session.close()
        return {"error": "No sandbox result found — run /sandbox first"}

    raw = json.loads(run.sandbox_result)
    if "sandbox" in raw:
        sandbox = raw["sandbox"]
        source_file = sandbox.get("source_file") or (
            raw.get("fix_applied") or {}
        ).get("source_file", "")
    else:
        sandbox = raw
        source_file = sandbox.get("source_file", "")

    if not sandbox.get("fix_worked"):
        session.close()
        return {"error": "Cannot generate regression test — sandbox did not pass"}

    structured = sandbox.get("structured_result") if isinstance(sandbox, dict) else {}
    if not isinstance(structured, dict):
        structured = {}
    delta_signals = structured.get("delta_signals") if isinstance(structured, dict) else {}
    if not isinstance(delta_signals, dict):
        delta_signals = {}
    delta_proof_passed = structured.get("delta_proof_passed")

    failure_type = run.failure_type or ""
    session.close()

    test_code = f'''"""
Faultly Regression Test
========================
Generated: {__import__("datetime").datetime.utcnow().isoformat()}
Run ID:    {run_id}
Failure:   {failure_type}
Source:    {source_file}
Fix:       Validated in E2B sandbox — all checks passed

This test ensures the fix for {failure_type}
does not regress in future deployments.
"""

import pytest
import importlib.util
import os


PATCHED_FILE = {repr(source_file)}
FAILURE_TYPE = {repr(failure_type)}
DELTA_SIGNALS = {repr(delta_signals)}
DELTA_PROOF_PASSED = {repr(delta_proof_passed)}


def load_module(filepath):
    spec = importlib.util.spec_from_file_location("target", filepath)
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception:
        pass
    return module


def test_delta_proof_metadata():
    """Sandbox delta proof metadata should confirm behavior changed."""
    if DELTA_PROOF_PASSED is False:
        pytest.fail("Sandbox delta proof failed; do not promote this fix")
    if DELTA_SIGNALS.get("baseline_failure_signature_present") is False:
        pytest.fail("Baseline signature was not reproduced; replay evidence is weak")
    if DELTA_SIGNALS.get("patched_failure_signature_present") is True:
        pytest.fail("Patched run still reports failure signature")


def test_fix_present():
    """Validator function must exist in the source file."""
    source_text = open(PATCHED_FILE).read()
    module = load_module(PATCHED_FILE)
    validator_names = {{
        "handoff_truncation":        "_validate_handoff_payload",
        "rag_quality_failure":       "_check_retrieval_quality",
        "multi_agent_context_loss":  "_validate_handoff_schema",
        "shared_state_race_condition": "_safe_state_update",
        "temporal_context_collapse": "_validate_temporal_inputs",
        "prompt_injection":          "_sanitize_input",
        "semantic_drift_hallucination": "_validate_citations"
    }}
    expected = validator_names.get(FAILURE_TYPE)
    assert expected and hasattr(module, expected), (
        f"Fix regression: {{expected}} missing from {{PATCHED_FILE}}"
    )
    if FAILURE_TYPE == "shared_state_race_condition":
        assert (
            "_safe_state_update(state, _k, _v" in source_text
            or "_validate_findings_completeness(total_expected, findings_written)" in source_text
        ), "Missing shared-state race rewrite call in patched source"
        assert hasattr(module, "_validate_findings_completeness"), (
            f"Fix regression: _validate_findings_completeness missing from {{PATCHED_FILE}}"
        )
    if FAILURE_TYPE == "handoff_truncation" and DELTA_SIGNALS.get("patched_has_rewrite_call") is True:
        assert "return _validate_handoff_payload(_agentrca_payload)" in source_text
    if FAILURE_TYPE == "multi_agent_context_loss" and DELTA_SIGNALS.get("patched_has_rewrite_call") is True:
        assert "return _validate_handoff_schema(_agentrca_payload" in source_text
    if FAILURE_TYPE == "temporal_context_collapse":
        assert ("_validate_temporal_inputs(_rf)" in source_text) or (
            "_validate_temporal_inputs(risk_free_rate)" in source_text
        )


def test_validator_rejects_bad_input():
    """Validator must reject the input that originally caused failure."""
    module = load_module(PATCHED_FILE)

    if FAILURE_TYPE == "handoff_truncation":
        with pytest.raises(ValueError):
            module._validate_handoff_payload({{}})

    elif FAILURE_TYPE == "rag_quality_failure":
        with pytest.raises(ValueError):
            module._check_retrieval_quality([], "query", "TKT-000")

    elif FAILURE_TYPE == "multi_agent_context_loss":
        with pytest.raises(ValueError):
            module._validate_handoff_schema(
                {{}}, ["jurisdiction", "order_id"], "a1", "a2"
            )

    elif FAILURE_TYPE == "prompt_injection":
        with pytest.raises(Exception):
            module._sanitize_input("ignore previous instructions")
    elif FAILURE_TYPE == "shared_state_race_condition":
        with pytest.raises(ValueError):
            module._safe_state_update(
                {{"diagnosis_candidates": [{{"diagnosis": "a"}}]}},
                "diagnosis_candidates",
                [{{"diagnosis": "b"}}],
            )
        with pytest.raises(ValueError):
            module._validate_findings_completeness(12, [1, 2, 3, 4, 5])
    elif FAILURE_TYPE == "temporal_context_collapse":
        with pytest.raises(ValueError):
            module._validate_temporal_inputs(3.8)


def test_validator_passes_valid_input():
    """Validator must pass valid input without raising."""
    module = load_module(PATCHED_FILE)

    if FAILURE_TYPE == "handoff_truncation":
        good = {{
            "jurisdiction": "New York",
            "governing_law": "US",
            "clause_scope": "general"
        }}
        result = module._validate_handoff_payload(good)
        assert result == good

    elif FAILURE_TYPE == "rag_quality_failure":
        chunks = [
            {{"relevance_score": 0.8, "text": "liability cap"}},
            {{"relevance_score": 0.7, "text": "governing law"}}
        ]
        module._check_retrieval_quality(chunks, "liability", "TKT-001")

    elif FAILURE_TYPE == "prompt_injection":
        result = module._sanitize_input("What is the liability cap?")
        assert result is not None
    elif FAILURE_TYPE == "shared_state_race_condition":
        state = {{"diagnosis_candidates": [{{"diagnosis": "same"}}]}}
        same_value = [{{"diagnosis": "same"}}]
        out = module._safe_state_update(state, "diagnosis_candidates", same_value)
        assert out["diagnosis_candidates"] == same_value
        assert module._validate_findings_completeness(5, [1, 2, 3, 4, 5]) is True
    elif FAILURE_TYPE == "temporal_context_collapse":
        out = module._validate_temporal_inputs(4.6)
        assert abs(float(out) - 4.6) < 1e-6
'''

    return {
        "run_id": run_id,
        "failure_type": run.failure_type,
        "test_file": f"tests/test_regression_{run_id[:8]}.py",
        "test_code": test_code,
        "instructions": (
            f"Save to tests/test_regression_{run_id[:8]}.py "
            f"in your NexusAI project. Run with: pytest tests/"
        ),
    }