export const API_BASE = "http://localhost:8081";

export type RunStatus = "success" | "failed";

export interface RunSummary {
  run_id: string;
  input: string;
  summary?: string | null;
  status: RunStatus;
  failure_type?: string | null;
  duration_ms: number;
  has_rca?: boolean;
  timestamp: string; // ISO
}

export interface TestCase {
  input: string;
  expected_behavior: string;
  actual_behavior?: string;
  why_it_fails: string;
}

export interface FixObject {
  description: string;
  code_snippet: string;
}

export interface DiagnoseHypothesis {
  rank: number;
  type: string;
  severity: string;
  score: number;
  evidence_strength?: number;
  stage_match?: boolean;
  details?: string;
}

export interface RCA {
  failure_category?: string;
  root_cause: string;
  evidence:
    | string
    | {
        stage?: string;
        specific_data?: string;
        impact?: string;
      };
  confidence: "high" | "medium" | "low";
  test_case: TestCase;
  fix: FixObject;
  diagnose_hypotheses?: DiagnoseHypothesis[];
  diagnose_confidence_signals?: Record<string, unknown>;
}
export type SandboxMode = "targeted" | "integration";

/** Stored / live sandbox API shape (POST /sandbox or GET run `sandbox_payload`). */
export interface SandboxApiPayload {
  patched_source?: string;
  fix_applied?: {
    source_file?: string;
    target_function?: string;
    target_lines?: string;
    fix_description?: string;
    diff?: string;
  };
  sandbox?: {
    success?: boolean;
    fix_worked?: boolean;
    verdict?: string;
    stdout?: string;
    stderr?: string | null;
    error?: string;
    mode?: SandboxMode;
    validation_scope?: string;
    confidence_tier?: string;
    install_log?: string | null;
    structured_result?: {
      checks?: unknown;
      failed_check?: string;
      proof_rows?: { name?: string; status?: string; detail?: string }[];
    } | null;
    proof_rows?: { name?: string; status?: string; detail?: string }[];
  };
  fix_worked?: boolean;
  verdict?: string;
  open_pr_recommended?: boolean;
  confidence?: {
    confidence_score?: number;
    confidence_tier?: "low" | "medium" | "high" | string;
    open_pr_recommended?: boolean;
    signals?: Record<string, unknown>;
  };
  sandbox_attempts?: {
    candidate_index?: number;
    source_file?: string;
    target_function?: string;
    target_lines?: string;
    verdict?: string;
    fix_worked?: boolean;
    duration_ms?: number;
    error?: string | null;
  }[];
}

export interface SandboxResult {
  passed: boolean;
  stdout: string;
  stderr?: string | null;
  command?: string;
  execution_files?: string[];
  patched_source?: string;
  diff?: string;
  source_file?: string;
  source_function?: string;
  source_lines?: [number, number];
  source_preview?: string;
  problem_line_offset?: number;
  failed_check?: string;
  checks?: { name: string; passed: boolean }[];
  mode?: SandboxMode;
  validation_scope?: string;
  confidence_tier?: string;
  install_log?: string | null;
  proof_rows?: { name: string; status: "passed" | "failed"; detail: string }[];
  confidence_score?: number;
  confidence_level?: "low" | "medium" | "high";
  open_pr_recommended?: boolean;
  confidence_signals?: Record<string, unknown>;
  sandbox_attempts?: {
    candidate_index: number;
    source_file?: string;
    target_function?: string;
    verdict?: string;
    fix_worked?: boolean;
    duration_ms?: number;
    error?: string;
  }[];
}

export interface FixPreview {
  source_file?: string;
  target_function?: string;
  target_lines?: string;
  diff?: string;
  source_preview?: string;
}

export function normalizeSandboxPayload(
  data: SandboxApiPayload | Record<string, unknown> | null | undefined,
): SandboxResult | null {
  if (!data || typeof data !== "object") return null;

  const d = data as Record<string, unknown>;
  let inner: Record<string, unknown>;
  if (d.sandbox && typeof d.sandbox === "object") {
    inner = d.sandbox as Record<string, unknown>;
  } else if (
    !d.fix_applied &&
    (typeof d.fix_worked === "boolean" || typeof d.verdict === "string")
  ) {
    inner = d;
  } else {
    inner = {};
  }

  const fix =
    typeof d.fix_applied === "object" && d.fix_applied
      ? (d.fix_applied as Record<string, unknown>)
      : {};

  const passed = inner.fix_worked === true && inner.verdict === "passed";

  const linesRaw = fix.target_lines;
  let source_lines: [number, number] | undefined;
  if (typeof linesRaw === "string" && linesRaw.includes("-")) {
    const parts = linesRaw.split("-").map((x) => parseInt(x.trim(), 10));
    if (parts.length >= 2 && parts.every((n) => Number.isFinite(n))) {
      source_lines = [parts[0], parts[1]];
    }
  }

  const stdout =
    typeof inner.stdout === "string"
      ? inner.stdout
      : typeof inner.error === "string"
        ? inner.error
        : "";

  const sr = inner.structured_result as Record<string, unknown> | undefined;
  let checks: { name: string; passed: boolean }[] | undefined;
  if (!checks && Array.isArray(inner.checks)) {
    checks = (inner.checks as unknown[]).map((c, i) =>
      typeof c === "object" && c
        ? {
            name: String((c as { name?: unknown }).name ?? `check ${i + 1}`),
            passed: (c as { passed?: boolean }).passed !== false,
          }
        : { name: `check ${i + 1}`, passed: true },
    );
  }

  if (sr && Array.isArray(sr.checks)) {
    checks = (sr.checks as unknown[]).map((c, i) =>
      typeof c === "object" && c && "name" in c
        ? {
            name: String((c as { name: unknown }).name),
            passed: (c as { passed?: boolean }).passed !== false,
          }
        : { name: `check ${i + 1}`, passed: true },
    );
  }

  const failed_check =
    typeof sr?.failed_check === "string"
      ? sr.failed_check
      : typeof inner.error === "string"
        ? inner.error
        : undefined;

  return {
    passed,
    stdout,
    stderr: typeof inner.stderr === "string" || inner.stderr === null ? inner.stderr : undefined,
    command: typeof inner.command === "string" ? inner.command : undefined,
    execution_files: Array.isArray(inner.execution_files)
      ? inner.execution_files.map((v) => String(v))
      : undefined,
    patched_source: typeof d.patched_source === "string" ? d.patched_source : undefined,
    diff: typeof fix.diff === "string" ? fix.diff : undefined,
    source_file: typeof fix.source_file === "string" ? fix.source_file : undefined,
    source_function:
      typeof fix.target_function === "string" ? fix.target_function : undefined,
    source_lines,
    checks,
    failed_check,
    mode: inner.mode === "integration" ? "integration" : "targeted",
    validation_scope:
      typeof inner.validation_scope === "string" ? inner.validation_scope : undefined,
    confidence_tier:
      typeof inner.confidence_tier === "string" ? inner.confidence_tier : undefined,
    install_log: typeof inner.install_log === "string" ? inner.install_log : null,
    proof_rows: (Array.isArray((sr as { proof_rows?: unknown[] } | undefined)?.proof_rows)
      ? (sr as { proof_rows: unknown[] }).proof_rows
      : Array.isArray((inner as { proof_rows?: unknown[] }).proof_rows)
        ? (inner as { proof_rows: unknown[] }).proof_rows
        : []
    ).map((row, idx) => {
      if (typeof row === "object" && row) {
        const r = row as { name?: unknown; status?: unknown; detail?: unknown };
        return {
          name: String(r.name ?? `proof ${idx + 1}`),
          status: r.status === "failed" ? "failed" : "passed",
          detail: String(r.detail ?? ""),
        };
      }
      return { name: `proof ${idx + 1}`, status: "passed" as const, detail: "" };
    }),
    confidence_score:
      typeof (d.confidence as { confidence_score?: unknown } | undefined)?.confidence_score ===
      "number"
        ? ((d.confidence as { confidence_score: number }).confidence_score ?? undefined)
        : undefined,
    confidence_level:
      (d.confidence as { confidence_tier?: unknown } | undefined)?.confidence_tier === "high" ||
      (d.confidence as { confidence_tier?: unknown } | undefined)?.confidence_tier === "medium" ||
      (d.confidence as { confidence_tier?: unknown } | undefined)?.confidence_tier === "low"
        ? ((d.confidence as { confidence_tier: "high" | "medium" | "low" }).confidence_tier ??
          undefined)
        : undefined,
    open_pr_recommended:
      typeof d.open_pr_recommended === "boolean"
        ? d.open_pr_recommended
        : typeof (d.confidence as { open_pr_recommended?: unknown } | undefined)
              ?.open_pr_recommended === "boolean"
          ? ((d.confidence as { open_pr_recommended: boolean }).open_pr_recommended ?? undefined)
          : undefined,
    confidence_signals:
      typeof (d.confidence as { signals?: unknown } | undefined)?.signals === "object" &&
      (d.confidence as { signals?: unknown } | undefined)?.signals
        ? ((d.confidence as { signals: Record<string, unknown> }).signals ?? undefined)
        : undefined,
    sandbox_attempts: Array.isArray(d.sandbox_attempts)
      ? d.sandbox_attempts.map((a) => {
          const row = (a || {}) as Record<string, unknown>;
          return {
            candidate_index:
              typeof row.candidate_index === "number" ? row.candidate_index : 0,
            source_file: typeof row.source_file === "string" ? row.source_file : undefined,
            target_function:
              typeof row.target_function === "string" ? row.target_function : undefined,
            verdict: typeof row.verdict === "string" ? row.verdict : undefined,
            fix_worked: row.fix_worked === true,
            duration_ms: typeof row.duration_ms === "number" ? row.duration_ms : undefined,
            error: typeof row.error === "string" ? row.error : undefined,
          };
        })
      : undefined,
  };
}

export async function fetchFixPreview(runId: string, sourceId?: string): Promise<FixPreview> {
  const body: Record<string, unknown> = {};
  if (sourceId) body.source_id = sourceId;
  const res = await fetch(`${API_BASE}/runs/${runId}/apply-fix`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = (await res.json()) as Record<string, unknown>;
  if (!res.ok || data.error || data.success === false) {
    throw new Error(String(data.error || `Apply-fix preview failed (${res.status})`));
  }

  const candidates = Array.isArray(data.candidates) ? (data.candidates as Record<string, unknown>[]) : [];
  const firstCandidate = candidates[0] || {};
  return {
    source_file: typeof data.source_file === "string" ? data.source_file : undefined,
    target_function: typeof data.target_function === "string" ? data.target_function : undefined,
    target_lines: typeof data.target_lines === "string" ? data.target_lines : undefined,
    diff: typeof data.diff === "string" ? data.diff : undefined,
    source_preview: typeof firstCandidate.code === "string" ? firstCandidate.code : undefined,
  };
}

export interface RunDetail extends RunSummary {
  rca?: RCA | null;
  trace?: string;
  sandbox_payload?: SandboxApiPayload | null;
}

export async function fetchRuns(): Promise<RunSummary[]> {
  const res = await fetch(`${API_BASE}/runs`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function fetchRun(id: string): Promise<RunDetail> {
  const res = await fetch(`${API_BASE}/runs/${id}`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function emitTelemetry(
  event: string,
  meta: Record<string, unknown> = {},
  run_id?: string,
): Promise<void> {
  try {
    await fetch(`${API_BASE}/telemetry`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ event, meta, run_id }),
      keepalive: true,
    });
  } catch {
    // Best-effort only.
  }
}

export async function runSandbox(
  runId: string,
  sourceId?: string,
  mode: SandboxMode = "targeted",
  dependencies?: string[],
): Promise<SandboxResult> {
  const body: Record<string, unknown> = { mode, dependencies };
  if (sourceId) body.source_id = sourceId;

  const res = await fetch(`${API_BASE}/runs/${runId}/sandbox`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = (await res.json()) as SandboxApiPayload & { error?: string; success?: boolean };
  if (!res.ok || data.error || data.success === false) {
    throw new Error(data.error || `Sandbox request failed (${res.status})`);
  }
  const norm = normalizeSandboxPayload(data);
  if (!norm) throw new Error("Invalid sandbox response");
  return norm;
}

export async function generateRegressionTest(runId: string, sourceId?: string) {
  const body: Record<string, unknown> = {};
  if (sourceId) body.source_id = sourceId;

  const res = await fetch(`${API_BASE}/runs/${runId}/regression-test`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = (await res.json()) as { error?: string; test_code?: string; test_file?: string };
  if (!res.ok || data.error || !data.test_code) {
    throw new Error(data.error || `HTTP ${res.status}`);
  }
  return {
    test_code: data.test_code,
    test_file: data.test_file ?? "tests/test_regression.py",
  };
}

export async function diagnoseTrace(
  trace: string,
  tools_context?: string,
  framework?: string,
  options?: { allowMockFallback?: boolean },
): Promise<RCA> {
  const allowMockFallback = options?.allowMockFallback ?? false;
  try {
    const res = await fetch(`${API_BASE}/diagnose`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ trace, tools_context, framework }),
    });
    const payload = await res.json();
    if (!res.ok) throw new Error(payload?.error || `HTTP ${res.status}`);
    if (payload?.error) throw new Error(payload.error);
    return payload.rca as RCA;
  } catch (err) {
    if (!allowMockFallback) {
      throw err instanceof Error ? err : new Error("Diagnose request failed");
    }
    // Mock realistic RCA
    await new Promise((r) => setTimeout(r, 800));
    return mockRCA(trace, tools_context);
  }
}

function mockRCA(trace: string, tools?: string): RCA {
  const lower = trace.toLowerCase();
  if (lower.includes("timeout") || lower.includes("timed out")) {
    return {
      root_cause:
        "Agent invoked the `search_web` tool without a timeout wrapper; the upstream call hung for 30s exceeding the agent's max step budget.",
      evidence:
        "Step 4 of the trace shows `tool_call: search_web(query=...)` with no response for 30000ms before the runtime aborted execution.",
      confidence: "high",
      test_case: {
        input: "Reproduce by calling search_web with any query while the upstream provider is slow (>10s).",
        expected_behavior:
          "Agent should retry once with backoff and gracefully surface a 'tool unavailable' message instead of hanging.",
        why_it_fails:
          "No try/except around the tool invocation and no AsyncIO timeout — the awaited coroutine blocks the entire step loop.",
      },
      fix: {
        description:
          "Wrap the tool call in `asyncio.wait_for` with a 10s timeout and add a single retry on TimeoutError.",
        code_snippet: `import asyncio

async def call_tool(name, args):
    for attempt in range(2):
        try:
            return await asyncio.wait_for(
                tools[name](**args), timeout=10.0
            )
        except asyncio.TimeoutError:
            if attempt == 1:
                return {"error": "tool_timeout", "tool": name}`,
      },
    };
  }
  return {
    root_cause:
      "Agent hallucinated a tool name `lookup_user_db` that is not registered in the agent's available tools, causing a KeyError at dispatch.",
    evidence:
      "Final step in the trace contains `tool_call: lookup_user_db(...)`, but the registered tool list contains only: " +
      (tools || "search_web, send_email, calculator") +
      ".",
    confidence: "high",
    test_case: {
      input: "Any user query that requires database lookup (e.g., 'find user with email x@y.com').",
      expected_behavior:
        "Agent should respond that it does not have database access rather than fabricating a tool call.",
      why_it_fails:
        "System prompt does not enumerate available tools strictly enough; model fills the gap with a plausible-sounding tool name.",
    },
    fix: {
      description:
        "Add a strict tool whitelist check before dispatch and rewrite the system prompt to enumerate exact tool signatures.",
      code_snippet: `AVAILABLE = set(tools.keys())

def dispatch(call):
    if call.name not in AVAILABLE:
        return {
          "error": "unknown_tool",
          "available": sorted(AVAILABLE),
        }
    return tools[call.name](**call.args)`,
    },
  };
}

export function relativeTime(iso: string): string {
  const then = parseApiTimestamp(iso);
  if (Number.isNaN(then)) return "—";
  const diff = Math.max(0, Date.now() - then);
  const s = Math.floor(diff / 1000);
  if (s < 60) return `${s}s ago`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m} minute${m === 1 ? "" : "s"} ago`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h} hour${h === 1 ? "" : "s"} ago`;
  const d = Math.floor(h / 24);
  return `${d} day${d === 1 ? "" : "s"} ago`;
}

function parseApiTimestamp(raw: string): number {
  const value = String(raw || "").trim();
  if (!value) return Number.NaN;

  // SQLite-like datetime ("YYYY-MM-DD HH:MM:SS(.ffffff)") should be interpreted as UTC.
  if (/^\d{4}-\d{2}-\d{2}\s\d{2}:\d{2}:\d{2}/.test(value)) {
    const normalized = `${value.replace(" ", "T")}Z`;
    return new Date(normalized).getTime();
  }

  // ISO without explicit zone should also be treated as UTC.
  if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}/.test(value) && !/[zZ]|[+\-]\d{2}:\d{2}$/.test(value)) {
    return new Date(`${value}Z`).getTime();
  }

  return new Date(value).getTime();
}

export function formatRunInputName(input: string): string {
  const raw = String(input || "").trim();
  if (!raw) return "Unnamed run";

  const m = raw.match(/^\[([^\]]+)\]\s*(.*)$/);
  if (!m) return raw;

  const token = m[1].trim();
  const rest = m[2].trim();

  if (token.toUpperCase() === "MANUAL") {
    return rest ? `Manual trace - ${rest}` : "Manual trace";
  }

  const source = token.split(":", 1)[0].trim().toLowerCase();
  const sourceLabel =
    {
      medisync: "MediSync",
      equitylens: "EquityLens",
      codesentinel: "CodeSentinel",
      nexusai: "NexusAI",
    }[source] ||
    (source ? source[0].toUpperCase() + source.slice(1) : "Run");

  return rest ? `${sourceLabel} - ${rest}` : sourceLabel;
}

export function formatRunInputSource(input: string): string {
  const raw = String(input || "").trim();
  if (!raw) return "Unknown";

  // New normalized shape: "NexusAI - agent4" (or any "<Source> - ...").
  const dashSplit = raw.match(/^([A-Za-z][A-Za-z0-9_ ]{1,40})\s-\s/);
  if (dashSplit) {
    const canonical = dashSplit[1].trim();
    const aliases: Record<string, string> = {
      medisync: "MediSync",
      equitylens: "EquityLens",
      codesentinel: "CodeSentinel",
      nexusai: "NexusAI",
    };
    return aliases[canonical.toLowerCase()] || canonical;
  }

  // Legacy shape: "[nexusai:abcd] ..."
  const legacy = raw.match(/^\[([^\]:]+):/);
  if (legacy) {
    const key = legacy[1].trim().toLowerCase();
    const labels: Record<string, string> = {
      medisync: "MediSync",
      equitylens: "EquityLens",
      codesentinel: "CodeSentinel",
      nexusai: "NexusAI",
    };
    return labels[key] || (key ? key[0].toUpperCase() + key.slice(1) : "Unknown");
  }

  if (raw.startsWith("[MANUAL]")) return "Manual";
  return "Unknown";
}

export function formatRunSummary(summary?: string | null, failureType?: string | null): string {
  const s = String(summary || "").trim();
  if (s) return s;

  const map: Record<string, string> = {
    shared_state_race_condition: "Race Condition",
    temporal_context_collapse: "Stale Context",
    multi_agent_context_loss: "Context Loss",
    handoff_truncation: "Handoff Loss",
    rag_quality_failure: "RAG Quality",
    prompt_injection: "Prompt Injection",
    semantic_drift_hallucination: "Semantic Drift",
  };
  return map[String(failureType || "").trim().toLowerCase()] || "Pipeline Event";
}

export function formatDuration(ms: number): string {
  if (ms < 1000) return `${Math.round(ms)}ms`;
  return `${(ms / 1000).toFixed(2)}s`;
}

export function isSlow(r: RunSummary): boolean {
  return r.status === "success" && r.duration_ms > 10000;
}

export function displayStatus(r: RunSummary): "success" | "failed" | "slow" {
  if (r.status === "failed") return "failed";
  if (isSlow(r)) return "slow";
  return "success";
}
