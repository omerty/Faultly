"""
Generate realistic sample Faultly run data for demos/local testing.

Includes:
- success + failure runs
- MediSync, EquityLens, CodeSentinel + extra synthetic apps
- RCA payloads for failures
- sandbox_result payloads with confidence + delta-proof fields

Usage:
    python demos/generate_sample_data.py --count 40 --clear
"""

import demos._bootstrap  # noqa: F401

import argparse
import json
import random
import uuid
from datetime import datetime, timedelta
from typing import Optional

from capture.models import AgentRun, Session


SOURCE_PROFILES = {
    "MediSync": {
        "pipeline": "6-agent clinical pipeline",
        "agents": [
            "Agent 1 - Intake Parser",
            "Agent 2 - Medical History Retriever",
            "Agent 3 - Symptom Analyzer",
            "Agent 4 - Triage Scorer",
            "Agent 5 - Clinical Notes Drafter",
            "Agent 6 - Department Router",
        ],
    },
    "EquityLens": {
        "pipeline": "5-agent investment pipeline",
        "agents": [
            "agent_1_financial_retriever",
            "agent_2_fundamental_analyzer",
            "agent_3_macro_risk_assessor",
            "agent_4_portfolio_stress_tester",
            "agent_5_memo_generator",
        ],
    },
    "CodeSentinel": {
        "pipeline": "6-agent security pipeline",
        "agents": [
            "agent1_recon",
            "agent2_surface_mapper",
            "agent3_vuln_detector",
            "agent4_exploitability",
            "agent5_fix_planner",
            "agent6_reporter",
        ],
    },
    "NexusAI": {
        "pipeline": "6-agent custom pipeline",
        "agents": ["agent1", "agent2", "agent3", "agent4", "agent5", "agent6"],
    },
    "LegalFlow": {
        "pipeline": "4-agent contract pipeline",
        "agents": [
            "agent_1_clause_extractor",
            "agent_2_risk_classifier",
            "agent_3_jurisdiction_checker",
            "agent_4_summary_writer",
        ],
    },
    "RetailOps": {
        "pipeline": "5-agent ops pipeline",
        "agents": [
            "agent_1_forecast_reader",
            "agent_2_inventory_planner",
            "agent_3_supplier_router",
            "agent_4_margin_guard",
            "agent_5_daily_report",
        ],
    },
}


FAILURE_LIBRARY = [
    {
        "type": "shared_state_race_condition",
        "summary": "Race Condition",
        "detail": "agent4 assessed 5 findings but agent3 wrote 12 total. 7 findings never assessed.",
        "fix_desc": "Add write-once guard and findings completeness validation before downstream assessment.",
        "code_snippet": (
            "def _validate_findings_completeness(total_expected, findings_written):\n"
            "    if total_expected is not None and len(findings_written or []) < int(total_expected):\n"
            "        raise ValueError('incomplete findings set')\n"
            "    return True"
        ),
    },
    {
        "type": "temporal_context_collapse",
        "summary": "Stale Context",
        "detail": "DCF uses risk_free_rate=3.8% from stale snapshot while current benchmark is ~4.6%.",
        "fix_desc": "Validate temporal inputs and reject stale risk-free rates before valuation handoff.",
        "code_snippet": (
            "def _validate_temporal_inputs(risk_free_rate):\n"
            "    if float(risk_free_rate) < 4.0:\n"
            "        raise ValueError('stale risk_free_rate')\n"
            "    return risk_free_rate"
        ),
    },
    {
        "type": "multi_agent_context_loss",
        "summary": "Context Loss",
        "detail": "handoff payload dropped required fields jurisdiction and order_id between agents.",
        "fix_desc": "Enforce required handoff schema before returning payload from upstream agent.",
        "code_snippet": (
            "def _validate_handoff_schema(payload, required):\n"
            "    missing = [k for k in required if k not in payload]\n"
            "    if missing:\n"
            "        raise ValueError(f'missing fields: {missing}')\n"
            "    return payload"
        ),
    },
    {
        "type": "handoff_truncation",
        "summary": "Handoff Loss",
        "detail": "downstream agent received truncated payload; clause_scope and governing_law were removed.",
        "fix_desc": "Add payload shape validation at handoff return to prevent truncation regression.",
        "code_snippet": (
            "def _validate_handoff_payload(payload):\n"
            "    required = ['jurisdiction', 'governing_law', 'clause_scope']\n"
            "    for k in required:\n"
            "        if k not in payload:\n"
            "            raise ValueError(f'missing {k}')\n"
            "    return payload"
        ),
    },
]


def _make_steps(profile: dict, failure: Optional[dict], rng: random.Random) -> list:
    steps = []
    for idx, agent in enumerate(profile["agents"], start=1):
        step = {
            "step_number": idx,
            "agent_name": agent,
            "status": "success",
            "input_payload": {"ticket_id": f"TKT-{rng.randint(1000, 9999)}"},
            "output_payload": {"ok": True, "step": idx},
            "warnings": [],
            "duration_ms": rng.randint(120, 1400),
        }
        steps.append(step)

    if failure:
        failing_idx = min(4, len(steps)) - 1
        steps[failing_idx]["warnings"] = [f"failure: {failure['type']}"]
        steps[failing_idx]["output_payload"]["failure_signal"] = failure["detail"]
    return steps


def _make_rca(source: str, failure: dict, failing_agent: str) -> dict:
    return {
        "failure_category": failure["type"],
        "root_cause": f"{failing_agent} triggered {failure['type']} in {source}.",
        "evidence": {
            "stage": failing_agent,
            "specific_data": failure["detail"],
            "impact": "Failure propagated to downstream agents and degraded final output quality.",
        },
        "confidence": "high",
        "test_case": {
            "input": f"Replay {source} pipeline with original trace context.",
            "expected_behavior": "Pipeline should reject invalid state and continue with consistent handoff.",
            "actual_behavior": failure["detail"],
            "why_it_fails": "Missing guardrails on state transfer and cross-agent handoff boundaries.",
        },
        "fix": {
            "description": failure["fix_desc"],
            "code_snippet": failure["code_snippet"],
        },
    }


def _make_sandbox_payload(run_id: str, failure: dict, source_file: str) -> dict:
    stdout = (
        "==================================================\n"
        "Faultly Sandbox Validator\n"
        f"Run ID:       {run_id}\n"
        f"Failure type: {failure['type']}\n"
        "----------------------------------------\n"
        "CHECK 1 passed: validator injected\n"
        "CHECK 2 passed: failure signature blocked\n"
        "CHECK 3 passed: valid scenario accepted\n"
        "SANDBOX_PASSED\n"
    )
    structured = {
        "run_id": run_id,
        "failure_type": failure["type"],
        "source_file": source_file,
        "checks": "all passed",
        "fix_validated": True,
        "delta_signals": {
            "baseline_has_rewrite_call": False,
            "patched_has_rewrite_call": True,
            "baseline_failure_signature_present": True,
            "patched_failure_signature_present": False,
        },
        "delta_proof_passed": True,
        "proof_rows": [
            {
                "name": "Baseline run (before patch)",
                "status": "failed",
                "detail": "Baseline failure signature reproduced from trace evidence",
            },
            {
                "name": "Patched run (after patch)",
                "status": "passed",
                "detail": "Patch assertions passed in sandbox; delta proof=passed",
            },
        ],
    }
    return {
        "run_id": run_id,
        "patched_source": "# synthetic patched source",
        "fix_applied": {
            "source_file": source_file,
            "target_function": "synthetic_target",
            "target_lines": "120-170",
            "fix_description": failure["fix_desc"],
            "diff": "--- a/file.py\n+++ b/file.py\n@@ synthetic fix @@",
        },
        "sandbox_attempts": [
            {
                "candidate_index": 0,
                "source_file": source_file,
                "target_function": "synthetic_target",
                "target_lines": "120-170",
                "verdict": "passed",
                "fix_worked": True,
                "duration_ms": 1200,
            }
        ],
        "sandbox": {
            "success": True,
            "fix_worked": True,
            "verdict": "passed",
            "stdout": stdout,
            "stderr": None,
            "duration_ms": 1200,
            "structured_result": structured,
            "checks": [
                {"name": "validator injected", "passed": True},
                {"name": "failure signature blocked", "passed": True},
                {"name": "valid scenario accepted", "passed": True},
            ],
            "mode": "targeted",
            "validation_scope": "targeted_fix_validation",
            "confidence_tier": "unit-level",
            "failure_type": failure["type"],
            "source_file": source_file,
            "repo_files_uploaded": 40,
        },
        "confidence": {
            "confidence_score": 85,
            "confidence_tier": "high",
            "open_pr_recommended": True,
            "signals": {
                "sandbox_passed": True,
                "mode": "targeted",
                "selected_candidate_index": 0,
                "attempt_count": 1,
                "passed_check_count": 3,
                "delta_proof_passed": True,
            },
        },
        "mode": "targeted",
        "verdict": "passed",
        "fix_worked": True,
        "open_pr_recommended": True,
    }


def _failure_input(source: str, failing_agent: str) -> str:
    return f"{source} - {failing_agent}"


def _success_input(source: str, profile: dict) -> str:
    return f"{source} - {profile['pipeline']}"


def seed_sample_runs(count: int, clear_existing: bool, failure_ratio: float, seed: int) -> None:
    rng = random.Random(seed)
    session = Session()
    try:
        if clear_existing:
            deleted = session.query(AgentRun).delete()
            session.commit()
            print(f"Deleted existing runs: {deleted}")

        now = datetime.utcnow()
        sources = list(SOURCE_PROFILES.keys())
        failure_count = 0
        success_count = 0

        for i in range(count):
            source = rng.choice(sources)
            profile = SOURCE_PROFILES[source]
            is_failure = rng.random() < failure_ratio
            started_at = now - timedelta(minutes=(count - i) * 3 + rng.randint(0, 2))
            run_id = str(uuid.uuid4())

            if is_failure:
                failure = rng.choice(FAILURE_LIBRARY)
                failing_agent = rng.choice(profile["agents"])
                steps = _make_steps(profile, failure, rng)
                failure_obj = {
                    "type": failure["type"],
                    "severity": "high",
                    "details": failure["detail"],
                    "evidence": {"agent": failing_agent},
                }
                rca = _make_rca(source, failure, failing_agent)
                sandbox = _make_sandbox_payload(run_id, failure, source_file="app/pipeline.py")
                row = AgentRun(
                    id=run_id,
                    started_at=started_at,
                    input=_failure_input(source, failing_agent),
                    summary=failure["summary"],
                    status="failed",
                    failure_type=failure["type"],
                    error_message=failure["detail"],
                    steps={
                        "steps": steps,
                        "all_failures": [failure_obj],
                        "pipeline_type": source.lower(),
                    },
                    duration_ms=float(sum(s.get("duration_ms", 0) for s in steps)),
                    rca=json.dumps(rca),
                    sandbox_result=json.dumps(sandbox),
                )
                failure_count += 1
            else:
                steps = _make_steps(profile, None, rng)
                row = AgentRun(
                    id=run_id,
                    started_at=started_at,
                    input=_success_input(source, profile),
                    summary="Success",
                    status="success",
                    failure_type=None,
                    error_message=None,
                    steps={
                        "steps": steps,
                        "all_failures": [],
                        "pipeline_type": source.lower(),
                    },
                    duration_ms=float(sum(s.get("duration_ms", 0) for s in steps)),
                    rca=None,
                    sandbox_result=None,
                )
                success_count += 1

            session.add(row)

        session.commit()
        print(
            f"Inserted sample runs: {count} total "
            f"({failure_count} failed, {success_count} success)"
        )
        print("Sources included:", ", ".join(sources))
    finally:
        session.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed Faultly sample run data.")
    parser.add_argument("--count", type=int, default=36, help="Total number of runs to generate.")
    parser.add_argument(
        "--failure-ratio",
        type=float,
        default=0.65,
        help="Fraction of generated runs that should be failures (0.0 - 1.0).",
    )
    parser.add_argument(
        "--clear",
        action="store_true",
        help="Delete existing runs before seeding.",
    )
    parser.add_argument("--seed", type=int, default=42, help="Random seed for deterministic output.")
    args = parser.parse_args()

    failure_ratio = min(max(args.failure_ratio, 0.0), 1.0)
    seed_sample_runs(
        count=max(1, args.count),
        clear_existing=args.clear,
        failure_ratio=failure_ratio,
        seed=args.seed,
    )


if __name__ == "__main__":
    main()
