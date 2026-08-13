"""
Accumulate streamed pipeline steps (CodeSentinel / EquityLens) until a finalization signal.
"""

from __future__ import annotations

import time
from collections import defaultdict
from typing import Any

_accumulator: dict[str, dict[str, Any]] = defaultdict(
    lambda: {"steps": [], "source": "unknown", "last_updated": 0.0}
)


def accumulate_steps(source: str, run_id: str, steps: list) -> bool:
    """
    Append steps for this external run_id.
    Returns True if a completion signal was seen in this batch (finalize run).
    """
    if not run_id:
        return False

    bucket = _accumulator[run_id]
    bucket["source"] = source or bucket.get("source") or "unknown"
    bucket["last_updated"] = time.time()
    if steps:
        bucket["steps"].extend(steps)

    for step in steps:
        if not isinstance(step, dict):
            continue
        name = str(step.get("name", "")).lower()
        message = str(step.get("message", "")).lower()
        details = step.get("details")
        details_ok = (
            isinstance(details, dict) and details.get("status") == "success"
        )

        is_final = (
            "pipeline completed" in message
            or "pipeline.complete" in name
            or (name == "pipeline" and "completed" in message)
            or details_ok
        )
        if is_final:
            return True

    return False


def get_accumulated_steps(run_id: str) -> list:
    return list(_accumulator.get(run_id, {}).get("steps", []))


def clear_run(run_id: str) -> None:
    if run_id in _accumulator:
        del _accumulator[run_id]


def get_stale_runs(max_age_seconds: float = 30.0) -> list[str]:
    now = time.time()
    stale = []
    for run_id, data in _accumulator.items():
        if now - float(data.get("last_updated", 0)) > max_age_seconds:
            stale.append(run_id)
    return stale
