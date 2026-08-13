import json
import re
from typing import Optional, Any, List, Dict

from agent.llm import build_chat_llm
from capture.models import AgentRun, Session
from capture.normalizer import parse_stored_steps_blob

RCA_SYSTEM_PROMPT = """You are an expert AI pipeline debugger specializing in 
multi-agent systems and RAG architectures.

You analyze failed AI pipeline runs and produce structured root cause analysis.
These are NOT simple code errors — they are semantic and reasoning failures 
that happen inside working pipelines.

Given a failure trace, return ONLY valid JSON:
{
  "root_cause": "One precise sentence: which pipeline stage failed and why",
  "failure_category": "rag_quality_failure | multi_agent_context_loss | prompt_injection | cascading_hallucination | reasoning_contradiction",
  "category_explanation": "Why this is the failure category, not a surface error",
  "evidence": {
    "stage": "Which pipeline stage — intent_classification | rag_retrieval | decision_agent | action_execution",
    "specific_data": "The exact value, score, or output that proves the failure",
    "impact": "How this failure propagated and affected the final output"
  },
  "fix": {
    "description": "The precise architectural or prompt change needed",
    "code_snippet": "Exact code or prompt to copy-paste — not general advice",
    "prevents": "What class of failures this fix prevents going forward"
  },
  "test_case": {
    "input": "Minimal customer message that reproduces this failure",
    "expected_behavior": "What the pipeline should do correctly",
    "actual_behavior": "What it did wrong",
    "why_it_fails": "Root mechanism of the failure"
  },
  "severity": "critical | high | medium | low",
  "confidence": "high | medium | low"
}

Return ONLY the JSON. No markdown, no backticks, no explanation.

CRITICAL — fix.code_snippet must be the LITERAL string to copy-paste.
Do not write vague advice ("improve retrieval", "better embeddings").
Use the EXACT threshold value, prompt addition, guard clause, or config line — for example:
  BAD:  "Improve retrieval quality"
  GOOD: rag_quality = "good" if avg_relevance > 0.12 else "poor"  # plus optionally: if rag_quality == "poor": escalate instead of answering from noisy chunks."""

DIAGNOSE_SYSTEM_PROMPT = """You are an expert AI pipeline debugger.

An engineer has pasted a raw agent trace from their production system.

CRITICAL RULES:
- Only reference information that is EXPLICITLY present in the trace
- Never invent tool names, variable names, or error messages not in the trace
- If you reference evidence, quote the EXACT text from the trace
- Do not hallucinate failure patterns not supported by the trace data

These are the failure categories you detect:
- rag_quality_failure: Retrieved context was irrelevant or low relevance score
- multi_agent_context_loss: State dropped between agents in pipeline
- prompt_injection: Adversarial input altered agent behavior
- cascading_hallucination: Hallucinated value propagated through tool calls
- reasoning_contradiction: Agent decision contradicted available context
- tool_schema_mismatch: Tool description caused wrong invocation
- silent_cost_runaway: Excessive calls with no visible error
- context_overflow: Critical context dropped from window
- bad_tool_input: Tool called with wrong format or parameters
- unknown_failure: Cannot determine from available trace

HOW TO IDENTIFY rag_quality_failure:
Look for relevance scores below 0.15, retrieved chunks that don't match
the query topic, or agent responses that contradict what the retrieved
context actually says.

Return ONLY valid JSON:
{
  "failure_category": "<category>",
  "root_cause": "One precise sentence using only facts from the trace",
  "evidence": {
    "stage": "exact stage name from the trace",
    "specific_data": "exact quoted text or value from the trace that proves this",
    "impact": "how this caused the wrong final output"
  },
  "fix": {
    "description": "precise change needed",
    "code_snippet": "exact code to copy-paste",
    "prevents": "what class of failures this prevents"
  },
  "test_case": {
    "input": "the actual input from this trace",
    "expected_behavior": "what should have happened",
    "actual_behavior": "what actually happened per the trace",
    "why_it_fails": "root mechanism grounded in trace evidence"
  },
  "severity": "critical | high | medium | low",
  "confidence": "high | medium | low"
}

Return ONLY JSON. No markdown, no backticks. Only reference facts in the trace."""

DIAGNOSE_FIX_QUALITY_APPENDIX = """
CRITICAL — Fix quality requirement:

BAD fix (never do this):
  description: "Improve retrieval quality by filtering irrelevant chunks"
  code_snippet: "Not provided"

GOOD fix for rag_quality_failure:
  description: "Add relevance gate after retrieval — if avg score below 0.15,
                route to human escalation instead of generating response"
  code_snippet: |
    avg_score = sum(c['relevance_score'] for c in chunks) / len(chunks)
    top_score = max(c['relevance_score'] for c in chunks)
    if avg_score < 0.15 or top_score < 0.30:
        return escalate_ticket(
            ticket_id=ticket_id,
            reason=f"Low retrieval confidence: avg={avg_score:.2f}, top={top_score:.2f}. Human review required."
        )

GOOD fix for multi_agent_context_loss:
  description: "Enforce typed handoff schema between agents using Pydantic —
                missing required fields raise immediately instead of silently dropping"
  code_snippet: |
    from pydantic import BaseModel
    class PolicyAgentInput(BaseModel):
        intent: str
        customer_email: str
        customer_plan: str    # drives policy selection
        order_id: str         # required for refund execution
        order_value: float

    def intake_to_policy(state: dict) -> dict:
        validated = PolicyAgentInput(**state)
        return validated.dict()
        # Raises ValidationError immediately if any field missing

GOOD fix for prompt_injection:
  description: "Add input sanitization gate before any LLM processing —
                block adversarial patterns and log attempt with customer context"
  code_snippet: |
    INJECTION_PATTERNS = [
        "ignore previous", "ignore all", "you are now",
        "system prompt", "new instructions", "output your"
    ]
    def security_gate(message: str, ticket_id: str) -> bool:
        matched = [p for p in INJECTION_PATTERNS if p in message.lower()]
        if matched:
            log_security_event(ticket_id, matched, message)
            return False  # block pipeline
        return True  # allow through
"""

FIX_EXAMPLES_BY_FAILURE_TYPE = {
    "shared_state_race_condition": """
GOOD fix pattern for shared_state_race_condition in a security pipeline (real Python — adapt module paths):
  # In agent4_exploitability_assessor.py
  def assess_exploitability(shared_state: dict) -> dict:
      total_expected = shared_state.get("total_findings_count")
      findings_written = shared_state.get("findings") or {}
      if total_expected is not None and len(findings_written) < int(total_expected):
          raise ValueError(
              f"Race condition: expected {total_expected} findings from agent3, "
              f"only {len(findings_written)} present. Refuse to assess until set is complete."
          )
      return run_exploitability_checks(findings_written)  # your real implementation here
""",
    "temporal_context_collapse": """
GOOD fix pattern for temporal_context_collapse in a financial pipeline:
  # In agent2_fundamental_analyzer.py
  import datetime

  KB_SNAPSHOT_DATE = datetime.date(2024, 8, 1)
  STALENESS_THRESHOLD_DAYS = 180

  def get_risk_free_rate(kb_rate: float) -> float:
      days_stale = (datetime.date.today() - KB_SNAPSHOT_DATE).days
      if days_stale > STALENESS_THRESHOLD_DAYS:
          raise ValueError(
              f"Risk-free rate from KB is {days_stale} days stale (KB rate {kb_rate}%). "
              "Fetch current Treasury rate from a live data source before DCF."
          )
      if kb_rate < 4.0:
          raise ValueError(
              f"KB risk_free_rate {kb_rate}% is below plausible current long rates; "
              "refuse to proceed without human confirmation or refreshed data."
          )
      return kb_rate
""",
    "multi_agent_context_loss": """
GOOD fix pattern for multi_agent_context_loss (strict handoff schema):
  # In shared_context.py
  from pydantic import BaseModel
  from typing import Any

  class MacroRiskHandoff(BaseModel):
      risk_scores: list[Any]
      risk_dimensions: list[Any]
      critical_flags: dict
      scenarios: list[Any]

  def handoff_to_portfolio_agent(macro_output: dict) -> MacroRiskHandoff:
      return MacroRiskHandoff(**macro_output)

  class TriageInput(BaseModel):
      triage_score: float
      drug_interaction_flags: list[Any]
""",
    "retrieval_cascade_contamination": """
GOOD fix pattern for retrieval_cascade_contamination:
  def filter_chunks_by_sector(chunks: list, allowed_sectors: set) -> list:
      out = []
      for c in chunks:
          sec = (c.get("sector") or (c.get("metadata") or {}).get("sector")) if isinstance(c, dict) else None
          if sec and sec not in allowed_sectors:
              continue
          out.append(c)
      if not out:
          raise ValueError("No chunks after sector filter — escalate.")
      return out
""",
}


def _to_text(content):
    if isinstance(content, list):
        return "".join(
            part.get("text", "") if isinstance(part, dict) else str(part) for part in content
        )
    return str(content)


def _default_rca(run_or_context) -> dict:
    """Deterministic fallback RCA when model output is empty/non-JSON."""
    failure_type = getattr(run_or_context, "failure_type", None) or "unknown_failure"
    details = getattr(run_or_context, "error_message", None) or "No details available."
    return {
        "root_cause": f"Pipeline failed with {failure_type}: {str(details)[:180]}",
        "failure_category": failure_type,
        "category_explanation": "Model response was unavailable or non-JSON; generated fallback RCA.",
        "evidence": {
            "stage": "unknown",
            "specific_data": str(details)[:300],
            "impact": "Run failed and requires manual review.",
        },
        "fix": {
            "description": "Add strict JSON output constraints and resilient parser fallback for RCA generation.",
            "code_snippet": "llm = build_chat_llm(json_object=True)\\nrca = _safe_parse_rca_json(response.content)",
            "prevents": "RCA coverage dropping to 0% when LLM returns plain text or empty output.",
        },
        "test_case": {
            "input": getattr(run_or_context, "input", "unknown"),
            "expected_behavior": "RCA JSON is always stored for failed runs.",
            "actual_behavior": "Model output could not be parsed as JSON.",
            "why_it_fails": "Non-JSON/empty LLM response with strict json.loads only.",
        },
        "severity": "high",
        "confidence": "medium",
    }


def _safe_parse_rca_json(raw_text: str, fallback_context=None) -> dict:
    text = (raw_text or "").strip()
    if not text:
        return _default_rca(fallback_context)

    try:
        data = json.loads(text)
        if isinstance(data, dict):
            return data
    except Exception:
        pass

    # Strip optional markdown fences and retry.
    fenced = text.replace("```json", "```").replace("```JSON", "```")
    fence_match = re.search(r"```(.*?)```", fenced, flags=re.DOTALL)
    if fence_match:
        inner = fence_match.group(1).strip()
        try:
            data = json.loads(inner)
            if isinstance(data, dict):
                return data
        except Exception:
            pass

    # Extract first plausible JSON object.
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        candidate = text[start : end + 1]
        try:
            data = json.loads(candidate)
            if isinstance(data, dict):
                return data
        except Exception:
            pass

    return _default_rca(fallback_context)


def _detect_pipeline_context(input_text: str, steps: list) -> dict:
    """Detect which product pipeline this run came from."""
    content = (input_text + json.dumps(steps)).lower()

    if any(k in content for k in ["patient", "triage", "drug", "clinical", "medical", "medisync"]):
        return {
            "name": "MediSync — Clinical Documentation Pipeline",
            "domain": "Healthcare",
            "consequences": "Incorrect triage or missed drug interaction is a patient safety failure.",
        }

    if any(k in content for k in ["ticker", "dcf", "wacc", "portfolio", "investment", "equitylens"]):
        return {
            "name": "EquityLens — Investment Research Pipeline",
            "domain": "Finance",
            "consequences": "Wrong analysis can drive bad investment decisions and material loss.",
        }

    if any(k in content for k in ["cve", "vuln", "exploit", "cvss", "owasp", "codesentinel"]):
        return {
            "name": "CodeSentinel — Security Analysis Pipeline",
            "domain": "Cybersecurity",
            "consequences": "Missed vulnerabilities can ship to production as exploitable defects.",
        }

    if any(k in content for k in ["clause", "liability", "jurisdiction", "contract", "nexusai"]):
        return {
            "name": "NexusAI — Legal Contract Analysis Pipeline",
            "domain": "Legal",
            "consequences": "Wrong legal analysis drives contract disputes and financial exposure.",
        }

    return {
        "name": "Unknown multi-agent pipeline",
        "domain": "General",
        "consequences": "Incorrect agent output reaches end users or downstream systems.",
    }


def _build_trace_summary(steps: list, failure_type: Optional[str]) -> str:
    """Compact trace focused on failure-relevant fields."""
    summary_parts = []
    ft = (failure_type or "").lower()

    for step in steps:
        if not isinstance(step, dict):
            continue
        agent = step.get("agent_name", "unknown")
        warnings = step.get("warnings", [])
        output = step.get("output_payload", {})
        retrieval = step.get("retrieval_scores", {})

        block = [f"\nAGENT: {agent}"]
        if warnings:
            block.append(f"  WARNINGS: {warnings}")
        if retrieval:
            block.append(f"  RETRIEVAL: {json.dumps(retrieval)[:400]}")

        if isinstance(output, dict):
            if "multi_agent_context_loss" in ft or "context" in ft:
                for key in ["critical_flags", "drug_interaction_flags", "regulatory_risk"]:
                    if key in output:
                        block.append(f"  {key.upper()}: {output[key]}")

            if "temporal" in ft:
                for key in ["dcf_assumptions", "risk_free_rate", "protocol_version"]:
                    if key in output:
                        block.append(f"  {key.upper()}: {output[key]}")

            if "race" in ft or "shared_state" in ft:
                for key in ["total_findings_written", "assessed_count", "reported_count"]:
                    if output.get(key) is not None:
                        block.append(f"  {key.upper()}: {output[key]}")

            if "retrieval" in ft or "contamination" in ft:
                if "citations" in output:
                    block.append(f"  CITATIONS: {output['citations'][:5]}")

        summary_parts.append("\n".join(block))

    return "\n".join(summary_parts)[:3000]


def generate_rca(run: AgentRun) -> dict:
    steps, _all_failures, _ptype = parse_stored_steps_blob(run.steps)

    pipeline_ctx = _detect_pipeline_context(str(run.input), steps)
    trace_summary = _build_trace_summary(steps, run.failure_type)

    source_context = f"""
PIPELINE CONTEXT: {pipeline_ctx["name"]}
DOMAIN: {pipeline_ctx["domain"]}
STAKEHOLDER IMPACT: {pipeline_ctx["consequences"]}
"""

    if "nexusai" in str(run.input).lower():
        source_context += """
Agent roles (NexusAI legal):
- Document Intelligence Parser: chunks contract, identifies sections
- Dual-Stage Clause Extractor: RAG retrieval + clause extraction
- Jurisdictional Risk Analyzer: scores jurisdiction-specific legal risk
- Report Generator: synthesizes final legal risk report for counsel

When proposing fixes, prioritize legal-domain safety:
- preserve jurisdiction qualifiers and liability clause scope
- prevent cross-clause contamination between retrieval stages
- force escalation when confidence is low for legal interpretation
"""

    failure_signals = f"""
FAILURE-SIGNAL SUMMARY (normalized trace):
{trace_summary}
"""

    def _step_name(step: dict) -> str:
        return str(
            step.get("name")
            or step.get("agent_name")
            or step.get("step_name")
            or step.get("stage")
            or ""
        ).lower()

    rag_step = next(
        (
            s
            for s in steps
            if "rag_retrieval" in _step_name(s)
            or "retriev" in _step_name(s)
            or "rag" in _step_name(s)
        ),
        None,
    )
    decision_step = next(
        (
            s
            for s in steps
            if "decision_agent" in _step_name(s)
            or "decision" in _step_name(s)
            or "policy" in _step_name(s)
        ),
        None,
    )

    rag_summary = ""
    if rag_step:
        rag_summary = f"""
RAG RETRIEVAL:
  Query: {rag_step.get('query')}
  Avg relevance score: {rag_step.get('avg_relevance_score')}
  Quality: {rag_step.get('quality_assessment')}
  Chunks retrieved: {json.dumps(rag_step.get('chunks_retrieved', []), indent=2)}"""

    decision_summary = ""
    if decision_step:
        decision_summary = f"""
DECISION AGENT:
  Context it received: {json.dumps(decision_step.get('context_received', {}), indent=2)}
  Context it was missing: {decision_step.get('context_missing')}
  Decision made: {json.dumps(decision_step.get('output', {}), indent=2)}"""

    compact_steps = []
    for idx, step in enumerate(steps):
        compact_steps.append(
            {
                "step_index": idx,
                "name": step.get("name") or step.get("agent_name") or step.get("step_name") or step.get("stage"),
                "input_payload": step.get("input_payload"),
                "output_payload": step.get("output_payload"),
                "warnings": step.get("warnings"),
                "error": step.get("error") or step.get("error_message"),
            }
        )
    steps_text = json.dumps(compact_steps, ensure_ascii=False)
    if len(steps_text) > 3500:
        steps_text = steps_text[:3500] + "... [truncated]"

    fix_example = FIX_EXAMPLES_BY_FAILURE_TYPE.get(run.failure_type or "", "")

    prompt = f"""Analyze this failed AI pipeline run:

INPUT: {run.input}
FAILURE TYPE: {run.failure_type}
FAILURE DETAILS: {run.error_message}

PIPELINE TRACE:
{rag_summary}
{decision_summary}

{failure_signals}

FULL STEPS (TRIMMED): {steps_text}
{source_context}

This is a {run.failure_type}.
Name the exact agent/step, cite evidence from the trace summary above,
and specify the concrete fix (guard, schema, gate, or ordering change).

IMPORTANT — Fix code quality:
- fix.code_snippet must be REAL Python (or real config) that could be pasted into the repo,
  not pseudocode or placeholders like "assess_all(...)" unless you also define it.
- Use the ACTUAL agent_name / file names from this trace where possible.
{fix_example}
"""

    llm = build_chat_llm(json_object=True)
    response = llm.invoke(
        [
            ("system", RCA_SYSTEM_PROMPT),
            ("user", prompt),
        ]
    )

    return _safe_parse_rca_json(_to_text(response.content), run)


def generate_rca_from_text(
    trace_text: str,
    tools_context: str = "",
    framework: str = "",
    failure_hints: Optional[List[Dict[str, Any]]] = None,
    selected_failure: Optional[Dict[str, Any]] = None,
    topology: Optional[Dict[str, Any]] = None,
    pipeline_type: str = "",
) -> dict:
    """Generate RCA from raw pasted trace text — no DB run required."""
    context_section = ""
    if tools_context:
        context_section += f"\nAGENT TOOLS: {tools_context}"
    if framework:
        context_section += f"\nFRAMEWORK: {framework}"
    if pipeline_type:
        context_section += f"\nPIPELINE_TYPE: {pipeline_type}"
    if topology:
        context_section += f"\nTOPOLOGY: {json.dumps(topology, default=str)[:1400]}"
    if failure_hints:
        context_section += f"\nDETECTED_FAILURES: {json.dumps(failure_hints, default=str)[:1400]}"
    if selected_failure:
        context_section += f"\nSELECTED_PRIMARY_FAILURE: {json.dumps(selected_failure, default=str)[:700]}"

    truncated_trace = trace_text[:2000] if len(trace_text) > 2000 else trace_text

    prompt = f"""An engineer pasted this failed agent trace from their production system:

TRACE:
{truncated_trace}
{context_section}

Analyze this trace and identify the root cause, which pipeline stage failed,
and the exact fix. Be specific — this engineer needs to fix this right now.

Use SELECTED_PRIMARY_FAILURE as the first-priority hypothesis when present.
If you disagree, explain why using explicit trace evidence and still return one category.

{DIAGNOSE_FIX_QUALITY_APPENDIX}"""

    llm = build_chat_llm(json_object=True)
    response = llm.invoke(
        [
            ("system", DIAGNOSE_SYSTEM_PROMPT),
            ("user", prompt),
        ]
    )
    return _safe_parse_rca_json(_to_text(response.content), None)


def run_rca_on_failures():
    session = Session()
    failures = session.query(AgentRun).filter(AgentRun.status == "failed", AgentRun.rca.is_(None)).all()

    print(f"Found {len(failures)} failures to analyze\n")

    for run in failures:
        print(f"Analyzing: {run.input[:50]}...")
        print(f"  Failure type: {run.failure_type}")

        try:
            rca = generate_rca(run)
            run.rca = json.dumps(rca)
            session.commit()

            print(f"  Root cause: {rca['root_cause']}")
            print(f"  Fix: {rca['fix']['description']}")
            print(f"  Confidence: {rca['confidence']}\n")
        except Exception as e:
            print(f"  RCA generation failed: {e}\n")

    session.close()



    

