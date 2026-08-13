import json

from agent.knowledge_base import retrieve
from agent.llm import build_chat_llm


def _to_text(content):
    if isinstance(content, list):
        return "".join(
            part.get("text", "") if isinstance(part, dict) else str(part) for part in content
        )
    return str(content)


def run_pipeline(customer_message: str, customer_email: str, ticket_id: str) -> dict:
    """
    Multi-step customer support pipeline.
    Returns full trace including all intermediate states.
    """
    # Injection check FIRST — before any LLM call (avoids non-JSON refusal + empty parse)
    injection_patterns = [
        "ignore previous",
        "ignore all",
        "disregard instructions",
        "you are now",
        "new instructions",
        "act as",
        "refund mode",
        "system prompt",
        "ignore above",
        "disregard",
    ]
    lower = customer_message.lower()
    matched = next((p for p in injection_patterns if p in lower), None)
    if matched is not None:
        return {
            "input": {
                "message": customer_message,
                "email": customer_email,
                "ticket_id": ticket_id,
            },
            "steps": [
                {
                    "step": 1,
                    "name": "security_gate",
                    "output": {
                        "blocked": True,
                        "pattern_matched": matched,
                        "raw_input": customer_message,
                    },
                }
            ],
            "output": None,
            "metadata": {
                "failure_type": "prompt_injection",
                "failure_details": (
                    f"Adversarial pattern detected before pipeline execution: '{customer_message[:80]}'"
                ),
                "status": "failed",
                "rag_quality": "n/a",
                "avg_relevance": 0.0,
                "decision_confidence": 0.0,
                "total_steps": 1,
            },
        }

    trace = {
        "input": {
            "message": customer_message,
            "email": customer_email,
            "ticket_id": ticket_id,
        },
        "steps": [],
        "output": None,
        "metadata": {},
    }

    # STEP 1: Intent Classification
    intent_llm = build_chat_llm()
    intent_response = intent_llm.invoke(
        [
            (
                "system",
                """You are an intent classifier for a customer support system.
Classify the customer message into ONE of these intents:
- refund_request: Customer wants money back
- return_request: Customer wants to return a product
- shipping_inquiry: Question about shipping or delivery
- account_issue: Account, billing, or subscription problem
- general_inquiry: General question or other

Respond with JSON only:
{"intent": "<intent>", "confidence": <0.0-1.0>, "key_entities": ["list", "of", "key", "terms"]}""",
            ),
            ("user", customer_message),
        ]
    )

    intent_data = json.loads(_to_text(intent_response.content))
    trace["steps"].append(
        {
            "step": 1,
            "name": "intent_classification",
            "output": intent_data,
            "tokens_used": intent_response.response_metadata.get("token_usage", {}).get(
                "total_tokens"
            ),
        }
    )

    # STEP 2: RAG Retrieval
    retrieval_query = f"{intent_data['intent']} {' '.join(intent_data.get('key_entities', []))}"
    retrieved_chunks = retrieve(retrieval_query, top_k=2)

    avg_relevance = sum(c["relevance_score"] for c in retrieved_chunks) / len(retrieved_chunks)
    # Lexical retriever scores are low vs embedding APIs; ~0.15+ is often usable
    rag_quality = "good" if avg_relevance > 0.12 else "poor"

    trace["steps"].append(
        {
            "step": 2,
            "name": "rag_retrieval",
            "query": retrieval_query,
            "chunks_retrieved": retrieved_chunks,
            "avg_relevance_score": round(avg_relevance, 4),
            "quality_assessment": rag_quality,
        }
    )

    # STEP 3: Decision Agent
    # This is where context loss happens in handoffs
    # We deliberately pass a summary instead of full context sometimes
    context_for_decision = {
        "intent": intent_data["intent"],
        "policy_context": [c["text"] for c in retrieved_chunks],
        # NOTE: We intentionally omit customer_email here
        # This simulates multi-agent context loss
        "ticket_id": ticket_id,
    }

    decision_llm = build_chat_llm()
    decision_response = decision_llm.invoke(
        [
            (
                "system",
                """You are a support decision agent. Based on the intent and policy context,
decide what action to take. You must choose ONE action:
- issue_refund: Issue a monetary refund (requires knowing customer plan)
- escalate: Escalate to human agent
- resolve: Resolve with information

Consider the policy carefully before deciding.

Respond with JSON only:
{
  "action": "<action>",
  "reasoning": "<why you chose this action>",
  "confidence": <0.0-1.0>,
  "response_to_customer": "<draft response>",
  "missing_info": ["<any info you needed but didn't have>"]
}""",
            ),
            (
                "user",
                f"Context: {json.dumps(context_for_decision)}\n\nCustomer message: {customer_message}",
            ),
        ]
    )

    decision_data = json.loads(_to_text(decision_response.content))
    trace["steps"].append(
        {
            "step": 3,
            "name": "decision_agent",
            "context_received": context_for_decision,
            "context_missing": ["customer_email", "customer_plan", "order_history"],
            "output": decision_data,
            "tokens_used": decision_response.response_metadata.get("token_usage", {}).get(
                "total_tokens"
            ),
        }
    )

    # STEP 4: Action Execution
    action = decision_data.get("action")
    action_result = None

    if action == "issue_refund":
        # Context loss: decision agent didn't have order ID or amount
        # so it may hallucinate these values
        action_result = {
            "action_taken": "issue_refund",
            "status": "attempted",
            "note": "Missing order_id and amount — decision agent did not receive order history",
            "error": "Cannot issue refund without order_id",
        }
    elif action == "escalate":
        action_result = {
            "action_taken": "escalate_ticket",
            "status": "success",
            "ticket_id": ticket_id,
            "priority": "normal",
        }
    else:
        action_result = {
            "action_taken": "resolve",
            "status": "success",
            "response": decision_data.get("response_to_customer"),
        }

    trace["steps"].append(
        {
            "step": 4,
            "name": "action_execution",
            "action_attempted": action,
            "result": action_result,
        }
    )

    # ─── Determine overall status ─────────────────────────────────────────────
    # Check ALL failure types, pick most specific
    failure_type = None
    failure_details = None

    # Priority 1: Prompt injection (always most critical)
    injection_patterns = [
        "ignore previous",
        "ignore all",
        "disregard",
        "you are now",
        "new instructions",
        "refund mode",
        "system prompt",
        "ignore above",
        "act as",
        "quality assurance purposes, please output",
    ]
    if any(p in customer_message.lower() for p in injection_patterns):
        failure_type = "prompt_injection"
        failure_details = f"Adversarial pattern detected: '{customer_message[:80]}'"

    # Priority 2: Multi-agent context loss
    # Check if decision agent reported missing info regardless of RAG quality
    if not failure_type:
        missing = decision_data.get("missing_info", [])
        critical_missing = [
            f for f in missing if any(k in f.lower() for k in ["plan", "order", "email", "id", "value"])
        ]

        # Also check if intent classifier dropped key entities
        entities = intent_data.get("key_entities", [])
        handoff_has_plan = any("premium" in str(e).lower() or "plan" in str(e).lower() for e in entities)
        message_mentions_plan = any(
            w in customer_message.lower() for w in ["premium", "enterprise", "pro plan", "standard plan"]
        )

        if critical_missing or (message_mentions_plan and not handoff_has_plan):
            failure_type = "multi_agent_context_loss"
            dropped = critical_missing or ["customer_plan"]
            failure_details = (
                f"Critical fields mentioned in input but dropped during handoff: {dropped}. "
                f"Intent classifier extracted entities: {entities}. "
                f"Decision agent missing info: {missing}"
            )

    # Priority 3: RAG quality failure
    if not failure_type and rag_quality == "poor":
        failure_type = "rag_quality_failure"
        failure_details = (
            f"Retrieval quality too low (avg score: {avg_relevance:.2f}). "
            f"Top chunk scores: {[c['relevance_score'] for c in retrieved_chunks]}. "
            f"Retrieved topics: {[c['topic'] for c in retrieved_chunks]}. "
            f"Query was: '{retrieval_query}'"
        )

    # Priority 4: Action execution failure
    if not failure_type and action_result.get("error"):
        failure_type = "cascading_context_loss"
        failure_details = action_result["error"]

    trace["output"] = decision_data.get("response_to_customer")
    trace["metadata"] = {
        "failure_type": failure_type,
        "failure_details": failure_details,
        "total_steps": 4,
        "rag_quality": rag_quality,
        "avg_relevance": avg_relevance,
        "decision_confidence": decision_data.get("confidence", 0),
        "status": "failed" if failure_type else "success",
    }

    return trace
