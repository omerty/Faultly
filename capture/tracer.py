from capture.models import Session, AgentRun
from datetime import datetime
import time
from typing import Optional
import json


FAILURE_TAXONOMY = {
    "ValueError": "bad_tool_input",
    "KeyError": "missing_context",
    "TimeoutError": "runaway_loop",
    "NotFoundError": "hallucinated_entity",
}


def classify_failure_from_message(msg: Optional[str]) -> str:
    """Infer failure_type from persisted or live error text (for backfill + RCA)."""
    if not msg:
        return "unknown_error"
    m = msg.lower()

    if (
        "tool_use_failed" in m
        or "not in request.tools" in m
        or "tool call validation failed" in m
        or "attempted to call tool" in m
    ):
        return "hallucinated_tool"

    if "invalid order id format" in m or "expected ord-" in m:
        return "bad_tool_input"

    if (
        "401" in m
        or "invalid_api_key" in m
        or "incorrect api key" in m
        or ("authentication" in m and "failed" in m)
    ):
        return "auth_error"

    if (
        "connection error" in m
        or "connection refused" in m
        or "failed to establish" in m
        or "name or service not known" in m
        or "nodename nor servname" in m
        or "connecttimeout" in m
        or "readtimeout" in m
    ):
        return "network_error"

    if "429" in m or "too many requests" in m or "rate limit" in m:
        return "rate_limit"

    if "timeout" in m:
        return "runaway_loop"

    return "unknown_error"


def classify_failure(error: Exception) -> str:
    """Map exceptions to failure_type. LLM/API errors rarely match Python builtins."""
    name = type(error).__name__
    if name in FAILURE_TAXONOMY:
        return FAILURE_TAXONOMY[name]

    return classify_failure_from_message(str(error))

def to_json_safe(value):
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, list):
        return [to_json_safe(item) for item in value]
    if isinstance(value, tuple):
        return [to_json_safe(item) for item in value]
    if isinstance(value, dict):
        return {str(key): to_json_safe(item) for key, item in value.items()}

    # Handle pydantic-based / LangChain objects when available.
    if hasattr(value, "model_dump"):
        try:
            return to_json_safe(value.model_dump())
        except Exception:
            pass
    if hasattr(value, "dict"):
        try:
            return to_json_safe(value.dict())
        except Exception:
            pass

    return str(value)


# When the graph exits without throwing, these messages explain harness-only failures
# (e.g. LangGraph turns tool ValueErrors into tool messages, so the run still "succeeds").
SEMANTIC_FAILURE_MESSAGES = {
    "bad_tool_input": (
        "Test harness: order id must use ORD- prefix; user gave digits only. "
        "The agent run finished without an uncaught exception (tool error may have been handled in-loop)."
    ),
    "ambiguous_order_reference": (
        "Test harness: verbal order reference (e.g. 'seventy two') is ambiguous without explicit ORD-########. "
        "The agent run finished without an uncaught exception; model may have guessed ORD-72 etc."
    ),
}


def run_with_capture(
    agent,
    input_text: str,
    *,
    mark_success_as_failure: Optional[str] = None,
):
    session = Session()
    steps = []
    start = time.time()

    run = AgentRun(input=input_text, status="running", steps=[])
    session.add(run)
    session.commit()

    try:
        for step in agent.stream({"messages": [("user", input_text)]}):
            steps.append(step)
            print(f"step : {list(step.keys())}")

        run.status = "success"
        run.steps = to_json_safe(steps)

    except Exception as e:
        run.status = "failed"
        run.failure_type = classify_failure(e)
        run.error_message = str(e)
        run.steps = to_json_safe(steps)
        print(f"\n FAILURE: {run.failure_type} - {run.error_message}")

    finally:
        if mark_success_as_failure and run.status == "success":
            run.status = "failed"
            run.failure_type = mark_success_as_failure
            run.error_message = SEMANTIC_FAILURE_MESSAGES.get(
                mark_success_as_failure,
                f"Test harness marked this run as {mark_success_as_failure} although no exception was raised.",
            )
            print(f"\n SEMANTIC FAILURE: {run.failure_type} - {run.error_message}")

        run.duration_ms = (time.time() - start) * 1000
        session.commit()
        session.close()

    return run


def run_pipeline_with_capture(
    pipeline_fn,
    customer_message: str,
    customer_email: str,
    ticket_id: str,
):
    session = Session()
    start = time.time()

    run = AgentRun(
        input=f"[{ticket_id}] {customer_message}",
        status="running",
        steps=[],
    )
    session.add(run)
    session.commit()

    try:
        trace = pipeline_fn(customer_message, customer_email, ticket_id)
        metadata = trace["metadata"]

        run.status = metadata["status"]
        run.failure_type = metadata.get("failure_type")
        run.error_message = metadata.get("failure_details")
        run.steps = json.dumps(trace["steps"])

        if run.status == "failed":
            print(f"\n  PIPELINE FAILURE: {run.failure_type}")
            print(f"  Details: {run.error_message}")

    except Exception as e:
        run.status = "failed"
        run.failure_type = "pipeline_crash"
        run.error_message = str(e)
        print(f"\n  CRASH: {e}")

    finally:
        run.duration_ms = (time.time() - start) * 1000
        session.commit()
        session.close()

    return run
