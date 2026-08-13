"""
Offline evaluator for Faultly diagnose quality.

It scores stored failed runs in traces.db by comparing:
  - run.failure_type (deterministic detector category)
  - rca.failure_category (model/fallback reported category)

Usage:
  python demos/evaluate_diagnose_quality.py
  python demos/evaluate_diagnose_quality.py --limit 200
"""

import demos._bootstrap  # noqa: F401

import argparse
import json
from collections import defaultdict

from capture.models import AgentRun, Session


def evaluate(limit: int) -> None:
    session = Session()
    try:
        q = (
            session.query(AgentRun)
            .filter(AgentRun.status == "failed", AgentRun.rca.is_not(None))
            .order_by(AgentRun.started_at.desc())
        )
        if limit > 0:
            q = q.limit(limit)
        runs = q.all()
    finally:
        session.close()

    if not runs:
        print("No failed runs with RCA found.")
        return

    total = 0
    matched = 0
    by_type = defaultdict(lambda: {"total": 0, "match": 0})
    conf_counts = defaultdict(int)
    hyp_counts = []

    for r in runs:
        total += 1
        try:
            rca = json.loads(r.rca) if isinstance(r.rca, str) else (r.rca or {})
        except Exception:
            rca = {}

        detector_type = str(r.failure_type or "").strip().lower()
        model_type = str(rca.get("failure_category") or "").strip().lower()
        conf = str(rca.get("confidence") or "unknown").strip().lower()
        conf_counts[conf] += 1
        hyp = rca.get("diagnose_hypotheses")
        if isinstance(hyp, list):
            hyp_counts.append(len(hyp))

        by_type[detector_type]["total"] += 1
        if detector_type and model_type and detector_type == model_type:
            matched += 1
            by_type[detector_type]["match"] += 1

    overall = (matched / total) * 100 if total else 0
    avg_hyp = (sum(hyp_counts) / len(hyp_counts)) if hyp_counts else 0.0

    print("Faultly Diagnose Quality Report")
    print("=" * 40)
    print(f"Runs evaluated: {total}")
    print(f"Category match: {matched}/{total} ({overall:.1f}%)")
    print(f"Avg hypothesis count: {avg_hyp:.2f}")
    print("Confidence distribution:")
    for k in sorted(conf_counts.keys()):
        print(f"  - {k}: {conf_counts[k]}")

    print("\nPer failure type:")
    for ftype, stats in sorted(by_type.items(), key=lambda kv: kv[1]["total"], reverse=True):
        t = stats["total"]
        m = stats["match"]
        pct = (m / t) * 100 if t else 0
        print(f"  - {ftype or 'unknown'}: {m}/{t} ({pct:.1f}%)")


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate diagnose category quality from stored runs.")
    parser.add_argument("--limit", type=int, default=500, help="Max runs to evaluate (0 = all).")
    args = parser.parse_args()
    evaluate(args.limit)


if __name__ == "__main__":
    main()
