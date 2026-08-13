# Faultly architecture (demo baseline)

This document describes how the current MVP connects pipelines to agents. It is intentional documentation of **today’s shape**, not a target production design.

## Two paths

### A) Local demo execution

```
demos/main.py
  → capture/tracer.run_pipeline_with_capture
  → agent/pipeline.run_pipeline
       security_gate
       → intent_classification (LLM)
       → rag_retrieval
       → decision_agent (LLM)
       → action_execution
  → AgentRun row in SQLite (traces.db)
  → optional RCA via capture/rca.py
```

Stages are hardcoded in `agent/pipeline.py`. There is no agent registry or RPC layer.

There is also an unused LangGraph ReAct builder in `agent/runner.py` (`build_agent`) that is not wired into `demos/main.py` or `api.py`.

### B) Observability ingest (primary product path)

External multi-agent apps emit step traces. Faultly analyzes them; it does not call those agents.

```
POST /ingest  or  POST /diagnose
  → coalesce / parse steps
  → (streaming) capture/run_accumulator until completion signal
  → api._process_complete_run
       → capture/normalizer.normalize_trace
       → capture/autodiscovery.discover_pipeline
       → capture/autodiscovery.detect_failures
       → persist AgentRun
       → async capture/rca.generate_rca (on failures)
```

## How “agents” are identified

There is no central live-agent dispatcher.

1. **Normalizer** (`capture/normalizer.py`) fingerprints pipeline type from step schema:
   - MediSync — one step ≈ one agent
   - EquityLens — pairs `*.start` / `*.complete`
   - CodeSentinel — aggregates streamed events for fixed agent slots
   - generic — best-effort mapping
2. **Autodiscovery** (`capture/autodiscovery.py`) infers `inferred_role` via keyword signatures and builds sequential handoffs (agent *i* → *i+1*).
3. **Code index** (`cli/` + `scripts/index_repo.py` + `capture/code_index.py`) maps failures back to indexed source functions by role/name heuristics.

## Key modules

| Module | Responsibility |
|---|---|
| `api.py` | HTTP surface: ingest, diagnose, runs, index, sandbox hooks |
| `capture/normalizer.py` | External traces → internal step schema |
| `capture/autodiscovery.py` | Topology + failure detectors |
| `capture/rca.py` | LLM / fallback RCA generation |
| `capture/models.py` | SQLAlchemy models (`AgentRun`, index tables) |
| `capture/tracer.py` | Wrap local pipeline runs into stored traces |
| `agent/pipeline.py` | Demo multi-agent pipeline |
| `Front-End/dashboard/` | Runs / failures / diagnose UI |

## Persistence

Local SQLite via `capture/models.py` (`sqlite:///traces.db`). The DB file is gitignored; regenerate with demos or live ingest.

## Refactor directions (later)

Useful next cuts when hardening this baseline:

- Split `api.py` into routers/services
- Explicit pipeline adapters instead of fingerprint-only normalizers
- Replace SQLite for multi-user / production
- Wire or remove the unused ReAct path
- Formal agent/handoff schema versioning for ingest clients
