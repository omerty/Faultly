# Faultly

Faultly is an observability and root-cause analysis (RCA) layer for multi-agent pipelines.

This repository is a **working demo / MVP**. It can ingest agent traces, reconstruct pipeline topology, detect failure patterns, generate RCA, and show results in a dashboard. Treat it as a baseline to refine — not as production-hardened architecture.

## What’s in here

| Path | Role |
|---|---|
| `api.py` | FastAPI ingest / diagnose / runs API |
| `capture/` | Normalize traces, discover agents, detect failures, RCA, sandbox |
| `agent/` | Local demo multi-step pipeline (LLM stages) |
| `cli/` | Codebase indexer for failure → source attribution |
| `Front-End/dashboard/` | Faultly UI |
| `demos/` | Local demo runners + sample data helpers |
| `scripts/` | Utility scripts (e.g. repo indexing) |
| `docs/ARCHITECTURE.md` | How ingest connects to agents / RCA |

## Status

- Demo pipeline and ingest path work end-to-end for local demos.
- Pipeline-type handling (MediSync / EquityLens / CodeSentinel / generic) is fingerprint-based.
- Expect rough edges: large `api.py`, SQLite `traces.db`, hardcoded demo stages.
- Deeper refactors should happen on branches against this baseline.

## Quick start

### 1. Backend

```bash
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # fill in provider keys as needed
uvicorn api:app --reload --port 8081
```

### 2. Dashboard

```bash
cd Front-End/dashboard
npm install
npm run dev
```

UI expects the API at `http://localhost:8081`.

### 3. Capture a local demo run

```bash
python demos/main.py
```

Or seed synthetic runs for the UI:

```bash
python demos/generate_sample_data.py --count 40 --clear
```

### 4. Index a source repo (optional)

```bash
python scripts/index_repo.py \
  --source-id codesentinel \
  --repo /path/to/your/agent/repo \
  --api-base http://localhost:8081
```

CLI package entrypoint (after `pip install -e .`):

```bash
agentrca --help
```

## Environment

Copy `.env.example` → `.env`. Common knobs:

- `MODEL_PROVIDER` — e.g. `ollama`, `groq`, `openai`, `vllm`
- Provider-specific model/base URL/API key vars
- `E2B_API_KEY` — sandbox validation (optional)

Do **not** commit `.env`, `venv/`, `traces.db`, or nested `vllm/` checkouts.

## Design intent (short)

Faultly does **not** remotely invoke your product agents. External pipelines POST traces; Faultly normalizes steps, infers agent roles/handoffs, detects failures, and generates RCA. The in-repo `agent/pipeline.py` path is a local demo that actually runs LLM stages so you can capture failures without an external system.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).
