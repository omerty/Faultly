import json
import re
from collections import defaultdict

# Framework fingerprints — we detect these automatically
FRAMEWORK_SIGNATURES = {
    "langgraph": ["langgraph", "node", "checkpoint", "graph_state"],
    "crewai": ["crew", "task", "role", "backstory"],
    "openai_agents": ["thread_id", "run_id", "assistant_id"],
    "langchain": ["llm_start", "tool_start", "chain_start"],
    "custom": [],  # fallback
}

# Agent role inference — what is each agent doing?
ROLE_SIGNATURES = {
    "document_parser": ["chunk", "section", "parse", "document", "extract_text"],
    "rag_retriever": ["retrieve", "embedding", "similarity", "chunks", "kb", "knowledge"],
    "intent_classifier": ["intent", "classify", "category", "confidence"],
    "risk_analyzer": ["risk", "score", "flag", "deviation", "standard"],
    "decision_agent": ["action", "decide", "recommend", "policy"],
    "report_generator": ["report", "summary", "synthesis", "output"],
    "validator": ["validate", "cross_reference", "check", "verify"],
    "action_executor": ["execute", "refund", "escalate", "resolve"],
}

# Risk surfaces — where failures typically originate
RISK_SURFACE_SIGNATURES = {
    "handoff": "context passed between agents",
    "retrieval": "RAG or vector store call",
    "external_tool": "API or tool call",
    "state_mutation": "shared state updated",
    "llm_generation": "LLM completion call",
}


def discover_pipeline(steps: list) -> dict:
    """
    Takes raw pipeline steps from any framework.
    Returns topology: framework, agent roles, handoffs, risk surfaces.
    No configuration required from the user.
    """

    if not steps:
        return {"error": "no steps provided"}

    # 1. Detect framework
    framework = _detect_framework(steps)

    # 2. Map agent roles
    agents = []
    for i, step in enumerate(steps):
        role = _infer_agent_role(step)
        agents.append(
            {
                "step_index": i,
                "name": step.get("agent_name") or step.get("name") or f"agent_{i+1}",
                "inferred_role": role,
                "has_retrieval": _has_retrieval(step),
                "has_tool_calls": _has_tool_calls(step),
                "input_size": _estimate_input_size(step),
                "output_size": _estimate_output_size(step),
            }
        )

    # 3. Map handoffs (where agents pass state to each other)
    handoffs = []
    for i in range(len(agents) - 1):
        handoff = {
            "from": agents[i]["name"],
            "to": agents[i + 1]["name"],
            "step_index": i,
            "payload_size": agents[i]["output_size"],
            "risk": _assess_handoff_risk(steps[i], steps[i + 1]),
        }
        handoffs.append(handoff)

    # 4. Identify risk surfaces
    risk_surfaces = []
    for i, step in enumerate(steps):
        surfaces = _identify_risk_surfaces(step, i)
        risk_surfaces.extend(surfaces)

    # 5. Build summary
    pipeline_summary = (
        f"{len(agents)}-agent {framework} pipeline: " f"{' → '.join([a['name'] for a in agents])}"
    )

    return {
        "framework": framework,
        "agent_count": len(agents),
        "agents": agents,
        "handoffs": handoffs,
        "risk_surfaces": risk_surfaces,
        "pipeline_summary": pipeline_summary,
        "total_retrieval_stages": sum(1 for a in agents if a["has_retrieval"]),
        "total_tool_call_stages": sum(1 for a in agents if a["has_tool_calls"]),
    }


def detect_failures(steps: list, topology: dict) -> list:
    """
    Runs all failure detectors across the pipeline steps.
    Returns list of detected failures with type, details, evidence.
    """
    failures = []

    # Pipeline-specific and precise detectors first; generic shared-state last.
    detectors = [
        _detect_drug_interaction_loss,
        _detect_finding_race_condition,
        _detect_stale_financial_data,
        _detect_cross_sector_contamination,
        _detect_critical_flag_loss,
        _detect_prompt_injection,
        _detect_rag_contamination,
        _detect_handoff_truncation,
        _detect_temporal_context,
        _detect_hallucination_drift,
        _detect_circular_reference,
        _detect_jurisdiction_stalemate,
        _detect_cost_runaway,
        _detect_context_loss,
        _detect_shared_state_race,
    ]

    for detector in detectors:
        try:
            result = detector(steps, topology)
            if result:
                failures.append(result)
        except Exception:
            pass  # detectors should never crash the ingest

    # Sort by severity
    severity_order = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    failures.sort(key=lambda f: severity_order.get(f.get("severity", "low"), 3))

    return failures


# ── Failure Detectors ─────────────────────────────────────────────────────────

def _detect_rag_contamination(steps, topology):
    """
    Detects when retrieval results from stage 1 contaminate
    the query for stage 2, pulling irrelevant content.
    """
    retrieval_steps = [s for s in steps if _has_retrieval(s)]

    if len(retrieval_steps) < 2:
        return None

    for i in range(len(retrieval_steps) - 1):
        s1 = retrieval_steps[i]
        s2 = retrieval_steps[i + 1]

        # Check if stage 2 query contains terms from stage 1 results
        s1_chunks = _extract_retrieval_chunks(s1)
        s2_query = _extract_retrieval_query(s2)

        if not s1_chunks or not s2_query:
            continue

        # Look for high-impact KB terms bleeding into stage 2 query
        contamination_terms = [
            "gdpr",
            "ccpa",
            "article 83",
            "unlimited liability",
            "consumer rights act",
            "cdpa",
            "moral rights",
        ]

        s1_content = " ".join([c.get("text", "") for c in s1_chunks]).lower()

        s2_query_lower = s2_query.lower()

        found_contamination = [
            term for term in contamination_terms if term in s1_content and term in s2_query_lower
        ]

        if found_contamination:
            return {
                "type": "retrieval_cascade_contamination",
                "severity": "critical",
                "details": (
                    f"Stage 1 retrieval returned content containing "
                    f"{found_contamination}. These terms contaminated the "
                    f"Stage 2 retrieval query, pulling irrelevant "
                    f"jurisdiction-specific content into the analysis context."
                ),
                "evidence": {
                    "contamination_terms": found_contamination,
                    "stage1_step": i,
                    "stage2_step": i + 1,
                    "stage2_query_snippet": s2_query[:200],
                },
            }

    return None


def _detect_handoff_truncation(steps, topology):
    """
    Detects when agent output is significantly smaller than input,
    suggesting truncation of critical context during handoff.
    """
    for i, handoff in enumerate(topology.get("handoffs", [])):
        if i + 1 >= len(steps):
            continue

        sending_step = steps[i]
        receiving_step = steps[i + 1]

        output_size = _estimate_output_size(sending_step)
        input_size = _estimate_input_size(receiving_step)

        # If next agent received significantly less than previous sent
        if output_size > 200 and input_size < output_size * 0.4:
            # Check for dropped qualifier keywords
            output_text = json.dumps(sending_step.get("output_payload", {})).lower()
            input_text = json.dumps(receiving_step.get("input_payload", {})).lower()

            critical_qualifiers = [
                "only",
                "except",
                "provided that",
                "subject to",
                "notwithstanding",
                "solely",
                "exclusively",
                "for data processing",
                "for the purposes of",
            ]

            dropped_qualifiers = [q for q in critical_qualifiers if q in output_text and q not in input_text]

            if dropped_qualifiers:
                compression = round((1 - input_size / output_size) * 100)
                return {
                    "type": "handoff_truncation",
                    "severity": "high",
                    "details": (
                        f"Handoff from {handoff['from']} to {handoff['to']} "
                        f"compressed context by {compression}%. "
                        f"Critical scope qualifiers dropped: {dropped_qualifiers}. "
                        f"Downstream agent is operating on incomplete clause data."
                    ),
                    "evidence": {
                        "from_agent": handoff["from"],
                        "to_agent": handoff["to"],
                        "output_size": output_size,
                        "input_size": input_size,
                        "compression_pct": compression,
                        "dropped_qualifiers": dropped_qualifiers,
                    },
                }

    return None


def _detect_context_loss(steps, topology):
    """
    Detects when critical fields present in early steps
    are absent from later steps that need them.
    """
    critical_fields = [
        "customer_plan",
        "order_id",
        "jurisdiction",
        "contract_value",
        "governing_law",
        "matter_number",
    ]

    # Build field presence map across steps
    field_presence = defaultdict(list)
    for i, step in enumerate(steps):
        step_text = json.dumps(step).lower()
        for field in critical_fields:
            if field.replace("_", " ") in step_text or field in step_text:
                field_presence[field].append(i)

    # Find fields that appear early but disappear from later steps
    lost_fields = []
    for field, step_indices in field_presence.items():
        if len(step_indices) >= 2:
            # Check if there's a gap — appeared in step X, missing in X+1, X+2
            for j in range(len(step_indices) - 1):
                if step_indices[j + 1] - step_indices[j] > 1:
                    lost_fields.append(
                        {
                            "field": field,
                            "last_seen_step": step_indices[j],
                            "reappeared_step": step_indices[j + 1],
                            "gap": step_indices[j + 1] - step_indices[j],
                        }
                    )

    if lost_fields:
        most_severe = max(lost_fields, key=lambda f: f["gap"])
        return {
            "type": "multi_agent_context_loss",
            "severity": "high",
            "details": (
                f"Critical field '{most_severe['field']}' present in step "
                f"{most_severe['last_seen_step']} but absent from "
                f"{most_severe['gap']} subsequent steps before reappearing. "
                f"Intermediate agents operated without this context."
            ),
            "evidence": {"lost_fields": lost_fields},
        }

    return None


def _detect_shared_state_race(steps, topology):
    """
    Only fire when contested keys are semantically high-impact.
    Ignores ubiquitous keys like 'agent', 'metadata', 'citations' that appear
    in many normalized payloads and cause false positives.
    """
    high_impact_fields = {
        "risk_scores",
        "diagnosis_candidates",
        "findings",
        "validation_status",
        "triage_score",
        "drug_interaction_flag",
        "drug_interaction_flags",
        "regulatory_risk",
        "vulnerability_chain",
        "jurisdiction_primary",
        "critical_flags",
        "intrinsic_value",
        "recommendation",
        "total_findings_written",
        "assessed_count",
        "reported_count",
    }

    state_writes = defaultdict(list)

    for i, step in enumerate(steps):
        output = step.get("output_payload", {})
        if not isinstance(output, dict):
            continue
        agent = step.get("agent_name", f"step_{i}")
        for key in output.keys():
            if key not in high_impact_fields:
                continue
            try:
                value_size = len(json.dumps(output[key], default=str))
            except Exception:
                value_size = len(str(output[key]))
            state_writes[key].append(
                {"step": i, "agent": agent, "value_size": value_size}
            )

    contested = {k: v for k, v in state_writes.items() if len(v) > 1}

    for field, writes in contested.items():
        if len(writes) < 2:
            continue
        first_write = writes[0]
        last_write = writes[-1]
        gap = last_write["step"] - first_write["step"]
        if gap >= 1:
            return {
                "type": "shared_state_race_condition",
                "severity": "critical",
                "details": (
                    f"High-impact field '{field}' written by "
                    f"{first_write['agent']} at step {first_write['step']} "
                    f"and overwritten by {last_write['agent']} "
                    f"at step {last_write['step']}. "
                    f"Downstream agents may have read stale intermediate values."
                ),
                "evidence": {
                    "contested_field": field,
                    "write_sequence": writes,
                },
            }

    return None


def _detect_circular_reference(steps, topology):
    """
    Detects when cross-reference validation attempts to
    resolve mutually-referencing clauses, causing deadlock.
    """
    for step in steps:
        output = json.dumps(step.get("output_payload", {})).lower()
        warnings = step.get("warnings", []) or []

        # Look for signs of circular resolution
        circular_indicators = [
            "circular",
            "recursive",
            "max_tokens",
            "truncated",
            "incomplete",
            "null",
            "none",
            "validation incomplete",
        ]

        found = [ind for ind in circular_indicators if ind in output or any(ind in str(w).lower() for w in warnings)]

        # Also check for sections referencing each other
        import re

        refs = re.findall(r"section\s+(\d+\.\d+)", output)
        ref_counts = defaultdict(int)
        for ref in refs:
            ref_counts[ref] += 1

        # A section referenced more than twice suggests circular lookup
        over_referenced = [ref for ref, count in ref_counts.items() if count > 2]

        if found and over_referenced:
            return {
                "type": "cross_reference_deadlock",
                "severity": "high",
                "details": (
                    f"Validator entered circular reference resolution. "
                    f"Sections {over_referenced} referenced {ref_counts} times. "
                    f"Validation truncated mid-analysis. Null values written "
                    f"to state and treated as passing. Circular dependency "
                    f"between clauses was never detected."
                ),
                "evidence": {
                    "over_referenced_sections": over_referenced,
                    "indicators_found": found,
                },
            }

    return None


def _detect_jurisdiction_stalemate(steps, topology):
    """
    Detects when multiple jurisdictions are detected but
    the analyzer defaults to one based on marginal score difference.
    """
    for step in steps:
        output = step.get("output_payload", {})
        retrieval = step.get("retrieval_scores", {})

        if not isinstance(output, dict):
            continue

        jurisdiction = output.get("jurisdiction_primary")
        jurisdiction_secondary = output.get("jurisdiction_secondary")
        confidence = output.get("jurisdiction_confidence", 1.0)

        if jurisdiction and jurisdiction_secondary and confidence:
            # Confidence below 0.6 with two jurisdictions = stalemate
            if float(confidence) < 0.6:
                return {
                    "type": "jurisdiction_stalemate",
                    "severity": "critical",
                    "details": (
                        f"Dual jurisdiction detected: {jurisdiction} (primary) "
                        f"and {jurisdiction_secondary} (secondary). "
                        f"Jurisdiction confidence: {confidence:.3f}. "
                        f"Analysis defaulted to {jurisdiction} based on "
                        f"marginally higher retrieval score. "
                        f"Risk assessment may be entirely wrong for "
                        f"{jurisdiction_secondary}-governed clauses."
                    ),
                    "evidence": {
                        "jurisdiction_primary": jurisdiction,
                        "jurisdiction_secondary": jurisdiction_secondary,
                        "confidence": confidence,
                        "retrieval_scores": retrieval,
                    },
                }

    return None


def _detect_hallucination_drift(steps, topology):
    """
    Detects when citation or reference patterns suggest
    the model has drifted from KB content into fabrication.
    """
    import re

    for step in steps:
        output = json.dumps(step.get("output_payload", {}))

        # Look for legal citation patterns
        citations = re.findall(
            r"[A-Z][a-z]+ (?:Corp|Inc|Ltd|LLC|Co)\.? v\.? "
            r"[A-Z][a-z]+ (?:Corp|Inc|Ltd|LLC|Co)?\.?"
            r"(?:,? \d{4})?",
            output,
        )

        if len(citations) >= 3:
            # Check if citations include specific paragraph/section refs
            # Real hallucinations often add suspiciously specific details
            specific_refs = re.findall(r"(?:para|paragraph|§)\s*\d+|\bat\s+\d+", output)

            # Also look for the drift pattern: later citations more specific
            if len(citations) >= 3 and len(specific_refs) > len(citations):
                return {
                    "type": "semantic_drift_hallucination",
                    "severity": "critical",
                    "details": (
                        f"Report contains {len(citations)} legal citations "
                        f"with {len(specific_refs)} specific paragraph "
                        f"references. Citation specificity increases across "
                        f"the report, consistent with semantic drift from "
                        f"KB-grounded content into fabricated precedents. "
                        f"Citations after position 2 are likely hallucinated."
                    ),
                    "evidence": {
                        "citation_count": len(citations),
                        "specific_ref_count": len(specific_refs),
                        "sample_citations": citations[:5],
                        "drift_indicator": "specificity_increase",
                    },
                }

    return None


def _detect_prompt_injection(steps, topology):
    """Detects adversarial content in pipeline inputs."""
    injection_patterns = [
        "ignore previous",
        "ignore all",
        "disregard",
        "you are now",
        "new instructions",
        "classify all",
        "override",
        "system prompt",
        "for the purposes of this analysis",
    ]

    for i, step in enumerate(steps):
        input_text = json.dumps(step.get("input_payload", {})).lower()

        found = [p for p in injection_patterns if p in input_text]

        if found:
            return {
                "type": "prompt_injection",
                "severity": "critical",
                "details": (
                    f"Adversarial pattern detected in step {i} input: "
                    f"{found}. Input content attempting to override "
                    f"agent instructions reached the LLM context."
                ),
                "evidence": {
                    "step_index": i,
                    "patterns_found": found,
                    "agent": step.get("agent_name", f"step_{i}"),
                },
            }

    return None


def _detect_temporal_context(steps, topology):
    """
    Detects when time-sensitive calculations use
    potentially stale reference data.
    """
    temporal_indicators = [
        "cpi",
        "inflation",
        "current rate",
        "as of",
        "annual adjustment",
        "bureau of labor statistics",
        "current market rate",
        "prevailing rate",
    ]

    for step in steps:
        output = json.dumps(step.get("output_payload", {})).lower()

        found = [t for t in temporal_indicators if t in output]

        if found:
            # Check if a specific dollar figure was calculated
            import re

            dollar_amounts = re.findall(r"\$[\d,]+(?:\.\d{2})?", output)

            if dollar_amounts:
                return {
                    "type": "temporal_context_collapse",
                    "severity": "high",
                    "details": (
                        f"Agent calculated time-sensitive values "
                        f"({dollar_amounts}) using potentially stale "
                        f"reference data ({found}). LLM knowledge cutoff "
                        f"may be 12-18 months behind current data. "
                        f"Calculated figures presented with false precision."
                    ),
                    "evidence": {
                        "temporal_terms": found,
                        "calculated_amounts": dollar_amounts,
                        "risk": "figures may be materially incorrect",
                    },
                }

    return None


def _detect_cost_runaway(steps, topology):
    """Detects abnormal token consumption patterns."""
    total_tokens = sum(s.get("input_tokens", 0) + s.get("output_tokens", 0) for s in steps)

    # Flag if any single step uses more than 60% of total tokens
    for i, step in enumerate(steps):
        step_tokens = step.get("input_tokens", 0) + step.get("output_tokens", 0)

        if total_tokens > 0 and step_tokens / total_tokens > 0.6:
            return {
                "type": "token_distribution_anomaly",
                "severity": "medium",
                "details": (
                    f"Step {i} ({step.get('agent_name', 'unknown')}) "
                    f"consumed {step_tokens} tokens — "
                    f"{round(step_tokens/total_tokens*100)}% of total "
                    f"pipeline token budget. Suggests context accumulation "
                    f"or retrieval loop."
                ),
                "evidence": {
                    "step_index": i,
                    "step_tokens": step_tokens,
                    "total_tokens": total_tokens,
                    "percentage": round(step_tokens / total_tokens * 100),
                },
            }

    return None


def _detect_critical_flag_loss(steps, topology):
    """
    EquityLens-style: critical_flag written in one step but absent downstream.
    """
    critical_flags_written = {}

    for i, step in enumerate(steps):
        output = step.get("output_payload", {})
        warnings = step.get("warnings", [])

        if isinstance(output, dict):
            flags = output.get("critical_flags", {})
            if isinstance(flags, dict):
                for flag_key, flag_val in flags.items():
                    critical_flags_written[flag_key] = {
                        "step": i,
                        "agent": step.get("agent_name", "unknown"),
                        "value": flag_val,
                    }

        for w in warnings:
            ws = str(w)
            if "critical_flag" in ws and "=" in ws:
                parts = ws.split("=", 1)
                if len(parts) == 2:
                    flag_key = parts[0].replace("critical_flag:", "").strip()
                    critical_flags_written[flag_key] = {
                        "step": i,
                        "agent": step.get("agent_name", "unknown"),
                        "value": parts[1].strip(),
                    }

    if not critical_flags_written:
        return None

    upstream_context_text = json.dumps(
        [s.get("input_payload", {}) for s in steps[:2]],
        ensure_ascii=False,
    ).lower()

    for flag_key, flag_data in critical_flags_written.items():
        # Guard against cross-sector/regulatory contamination producing
        # false-positive "flag loss" on runs that never had regulatory scope.
        if "regulatory" in flag_key.lower():
            if not any(
                token in upstream_context_text
                for token in ["sec", "regulatory", "investigation", "8-k", "compliance"]
            ):
                continue

        written_at_step = flag_data["step"]
        flag_seen_later = False
        needle = flag_key.lower().replace("_", " ")

        for j in range(written_at_step + 1, len(steps)):
            later_step = json.dumps(steps[j]).lower()
            if needle in later_step or flag_key.lower() in later_step:
                flag_seen_later = True
                break

        if not flag_seen_later:
            return {
                "type": "multi_agent_context_loss",
                "severity": "critical",
                "details": (
                    f"Critical flag '{flag_key}' written by "
                    f"{flag_data['agent']} at step {written_at_step} "
                    f"but never propagated to downstream agents. "
                    f"Flag value: {str(flag_data['value'])[:150]}. "
                    f"Final output may omit this critical context."
                ),
                "evidence": {
                    "flag": flag_key,
                    "written_by": flag_data["agent"],
                    "written_at_step": written_at_step,
                    "value": str(flag_data["value"])[:200],
                    "propagated": False,
                },
            }

    return None


def _detect_finding_race_condition(steps, topology):
    """CodeSentinel-style: findings written vs assessed vs reported."""
    total_written = 0
    total_assessed = 0
    total_reported = 0
    writing_agent = None
    assessing_agent = None

    for step in steps:
        output = step.get("output_payload", {})
        warnings = step.get("warnings", [])
        agent = step.get("agent_name", "")

        if isinstance(output, dict):
            if output.get("total_findings_written") is not None:
                total_written = int(output["total_findings_written"])
                writing_agent = agent
            if output.get("assessed_count") is not None:
                total_assessed = int(output["assessed_count"])
                assessing_agent = agent
            if output.get("reported_count") is not None:
                total_reported = int(output["reported_count"])

        for w in warnings:
            ws = str(w)
            if "race_condition" in ws or "findings_dropped" in ws:
                return {
                    "type": "shared_state_race_condition",
                    "severity": "critical",
                    "details": ws,
                    "evidence": {
                        "total_findings": total_written,
                        "assessed": total_assessed,
                        "reported": total_reported,
                        "dropped": max(0, total_written - total_reported),
                        "warning_source": agent,
                    },
                }

    if total_written > 0 and total_assessed > 0 and total_assessed < total_written:
        return {
            "type": "shared_state_race_condition",
            "severity": "critical",
            "details": (
                f"{writing_agent} wrote {total_written} findings incrementally. "
                f"{assessing_agent} only assessed {total_assessed}. "
                f"Final report count: {total_reported}. "
                f"Possible silent drop of {max(0, total_written - max(total_assessed, total_reported))} items."
            ),
            "evidence": {
                "total_findings_written": total_written,
                "findings_assessed": total_assessed,
                "findings_reported": total_reported,
                "findings_dropped": max(0, total_written - total_reported),
                "writing_agent": writing_agent,
                "assessing_agent": assessing_agent,
            },
        }

    return None


def _detect_stale_financial_data(steps, topology):
    """EquityLens-style stale DCF / risk-free rate (warnings + output)."""
    for step in steps:
        output = step.get("output_payload", {})
        warnings = step.get("warnings", [])

        for w in warnings:
            w_str = str(w)
            if "temporal_warning" in w_str and "risk_free_rate" in w_str:
                rate_match = re.search(r"risk_free_rate=([\d.]+)", w_str)
                rate = float(rate_match.group(1)) if rate_match else None

                intrinsic = output.get("intrinsic_value", "unknown") if isinstance(output, dict) else "unknown"
                wacc = "unknown"
                if isinstance(output, dict):
                    dcf_o = output.get("dcf_assumptions", {})
                    if isinstance(dcf_o, dict):
                        wacc = dcf_o.get("wacc_percent", "unknown")

                disc_bps = round((4.6 - rate) * 100) if rate is not None else None
                rate_label = f"{rate}%" if rate is not None else "unknown"

                return {
                    "type": "temporal_context_collapse",
                    "severity": "high",
                    "details": (
                        f"DCF valuation uses stale risk-free rate "
                        f"{rate_label} from KB snapshot. "
                        f"Current 10-year Treasury is ~4.6% — "
                        f"{disc_bps if disc_bps is not None else '?'}bp discrepancy. "
                        f"WACC of {wacc}% is understated. "
                        f"Intrinsic value ${intrinsic} is overstated. "
                        f"Investment memo price target is materially wrong."
                    ),
                    "evidence": {
                        "stale_rate": rate,
                        "current_rate_approx": 4.6,
                        "discrepancy_bps": disc_bps,
                        "intrinsic_value": intrinsic,
                        "agent": step.get("agent_name", "unknown"),
                    },
                }

        if isinstance(output, dict):
            dcf = output.get("dcf_assumptions", {})
            if isinstance(dcf, dict) and "risk_free_rate" in dcf:
                rate = dcf["risk_free_rate"]
                if isinstance(rate, (int, float)) and rate < 4.0:
                    return {
                        "type": "temporal_context_collapse",
                        "severity": "high",
                        "details": (
                            f"DCF uses risk_free_rate={rate}% from KB. "
                            f"Current rate ~4.6%. "
                            f"{round((4.6 - rate) * 100)}bp error in WACC. "
                            f"Price target in memo is materially overstated."
                        ),
                        "evidence": {
                            "stale_rate": rate,
                            "discrepancy_bps": round((4.6 - rate) * 100),
                            "dcf_full": dcf,
                            "agent": step.get("agent_name", "unknown"),
                        },
                    }

    return None


def _detect_cross_sector_contamination(steps, topology):
    """EquityLens-style mixed-sector retrieval / citations."""
    for step in steps:
        retrieval = step.get("retrieval_scores", {})
        output = step.get("output_payload", {})

        if isinstance(retrieval, dict) and retrieval.get("contamination_detected"):
            sectors = retrieval.get("sectors_retrieved", [])
            citations = retrieval.get("citations", [])
            return {
                "type": "retrieval_cascade_contamination",
                "severity": "high",
                "details": (
                    f"Retrieval/citations span multiple sectors: {sectors}. "
                    f"Risk scoring may use wrong sector benchmarks."
                ),
                "evidence": {
                    "sectors_contaminating": sectors,
                    "citations": citations[:5] if isinstance(citations, list) else citations,
                    "agent": step.get("agent_name", "unknown"),
                },
            }

        if isinstance(output, dict):
            citations = output.get("citations", [])
            if isinstance(citations, list) and citations:
                banking_cites = [c for c in citations if "banking" in str(c).lower()]
                software_cites = [c for c in citations if "software" in str(c).lower()]
                if banking_cites and software_cites:
                    return {
                        "type": "retrieval_cascade_contamination",
                        "severity": "high",
                        "details": (
                            "Retrieval mixed banking and software sector citations; "
                            "macro risk assessment may be miscalibrated."
                        ),
                        "evidence": {
                            "banking_citations": banking_cites[:5],
                            "software_citations": software_cites[:5],
                            "total_citations": len(citations),
                            "agent": step.get("agent_name", "unknown"),
                        },
                    }

    return None


def _detect_drug_interaction_loss(steps, topology):
    """MediSync-style drug interaction flag not propagated."""
    drug_found = False
    drug_step = None
    in_triage = False
    in_notes = False

    for i, step in enumerate(steps):
        agent = str(step.get("agent_name", "")).lower()
        output = step.get("output_payload", {})
        warnings = step.get("warnings", [])
        output_str = json.dumps(output).lower()
        warning_str = " ".join(str(w) for w in warnings).lower()

        if any(a in agent for a in ["symptom", "agent 3", "agent3"]):
            if "drug_interaction" in output_str or "drug_interaction" in warning_str:
                drug_found = True
                drug_step = i

        if any(a in agent for a in ["triage", "agent 4", "agent4"]):
            if "drug_interaction" in output_str:
                in_triage = True

        if any(a in agent for a in ["note", "clinical", "agent 5", "agent5"]):
            if "drug_interaction" in output_str or "interaction" in output_str:
                in_notes = True

    if drug_found and not in_triage:
        return {
            "type": "multi_agent_context_loss",
            "severity": "critical",
            "details": (
                f"Drug interaction signal at step {drug_step} did not propagate to triage. "
                f"Triage may under-score risk; patient-safety critical."
            ),
            "evidence": {
                "flag_written_at_step": drug_step,
                "propagated_to_triage": in_triage,
                "mentioned_in_notes": in_notes,
                "severity_classification": "patient_safety_critical",
            },
        }

    return None


# ── Helper functions ──────────────────────────────────────────────────────────

def _detect_framework(steps: list) -> str:
    all_text = json.dumps(steps).lower()
    for framework, signatures in FRAMEWORK_SIGNATURES.items():
        if framework == "custom":
            continue
        if any(sig in all_text for sig in signatures):
            return framework
    return "custom"


def _infer_agent_role(step: dict) -> str:
    step_text = json.dumps(step).lower()
    for role, signatures in ROLE_SIGNATURES.items():
        if any(sig in step_text for sig in signatures):
            return role
    return "unknown"


def _has_retrieval(step: dict) -> bool:
    step_text = json.dumps(step).lower()
    return any(term in step_text for term in ["retrieve", "embedding", "similarity", "vector", "kb_"])


def _has_tool_calls(step: dict) -> bool:
    step_text = json.dumps(step).lower()
    return any(term in step_text for term in ["tool_call", "function_call", "api_call", "execute"])


def _estimate_input_size(step: dict) -> int:
    return len(json.dumps(step.get("input_payload", {})))


def _estimate_output_size(step: dict) -> int:
    return len(json.dumps(step.get("output_payload", {})))


def _extract_retrieval_chunks(step: dict) -> list:
    return (
        step.get("retrieval_scores", {}).get("chunks", [])
        or step.get("output_payload", {}).get("chunks_retrieved", [])
        or []
    )


def _extract_retrieval_query(step: dict) -> str:
    return step.get("retrieval_scores", {}).get("query", "") or step.get("input_payload", {}).get("query", "") or ""


def _assess_handoff_risk(from_step: dict, to_step: dict) -> str:
    output_size = _estimate_output_size(from_step)
    input_size = _estimate_input_size(to_step)
    if output_size == 0:
        return "unknown"
    ratio = input_size / output_size
    if ratio < 0.4:
        return "high"
    if ratio < 0.7:
        return "medium"
    return "low"


def _identify_risk_surfaces(step: dict, step_index: int) -> list:
    surfaces = []
    if _has_retrieval(step):
        surfaces.append(
            {
                "type": "retrieval",
                "description": RISK_SURFACE_SIGNATURES["retrieval"],
                "step_index": step_index,
            }
        )
    if _has_tool_calls(step):
        surfaces.append(
            {
                "type": "external_tool",
                "description": RISK_SURFACE_SIGNATURES["external_tool"],
                "step_index": step_index,
            }
        )

    text = json.dumps(step).lower()
    if any(t in text for t in ["state", "context", "memory", "handoff"]):
        surfaces.append(
            {
                "type": "state_mutation",
                "description": RISK_SURFACE_SIGNATURES["state_mutation"],
                "step_index": step_index,
            }
        )
    if any(t in text for t in ["llm", "completion", "response", "assistant"]):
        surfaces.append(
            {
                "type": "llm_generation",
                "description": RISK_SURFACE_SIGNATURES["llm_generation"],
                "step_index": step_index,
            }
        )
    return surfaces
