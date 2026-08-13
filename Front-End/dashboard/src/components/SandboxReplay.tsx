import { useEffect, useState } from "react";
import { toast } from "sonner";
import {
  diagnoseTrace,
  emitTelemetry,
  fetchFixPreview,
  generateRegressionTest,
  normalizeSandboxPayload,
  runSandbox,
  type RCA,
  type RunDetail,
  type SandboxApiPayload,
  type SandboxMode,
  type SandboxResult,
} from "@/lib/api";

type Phase = "ready" | "running" | "done";
type StepState = "pending" | "running" | "complete";
type TabKey = "overview" | "files" | "changes" | "stdout";

const STEP_LABELS = [
  "Spinning up isolated environment...",
  "Uploading patched code...",
  "Running validation checks...",
  "Comparing traces...",
];

function evidenceToText(evidence: RCA["evidence"]): string {
  if (typeof evidence === "string") return evidence;
  return [evidence?.stage, evidence?.specific_data, evidence?.impact]
    .filter(Boolean)
    .join(" — ");
}

interface Props {
  run: RunDetail;
  rca: RCA;
  sourceId?: string;
  storedSandbox?: SandboxApiPayload | null;
  onReanalyze?: (newRca: RCA) => void;
}

export function SandboxReplay({ run, rca, sourceId, storedSandbox, onReanalyze }: Props) {
  const [phase, setPhase] = useState<Phase>("ready");
  const [steps, setSteps] = useState<StepState[]>(["pending", "pending", "pending", "pending"]);
  const [result, setResult] = useState<SandboxResult | null>(null);
  const [regressionTest, setRegressionTest] = useState<string | null>(null);
  const [genLoading, setGenLoading] = useState(false);
  const [reanalyzing, setReanalyzing] = useState(false);
  const [activeTab, setActiveTab] = useState<TabKey>("overview");
  const [mode, setMode] = useState<SandboxMode>("targeted");
  const [preview, setPreview] = useState<{
    sourceFile?: string;
    sourceFn?: string;
    lineStart?: number;
    lineEnd?: number;
    sourcePreview?: string;
    diff?: string;
  } | null>(null);

  useEffect(() => {
    if (!storedSandbox) return;
    const mapped = normalizeSandboxPayload(storedSandbox);
    if (mapped) {
      setResult(mapped);
      setPhase("done");
    }
  }, [storedSandbox]);

  useEffect(() => {
    if (result) return;
    let cancelled = false;
    fetchFixPreview(run.run_id, sourceId)
      .then((p) => {
        if (cancelled) return;
        let ls: number | undefined;
        let le: number | undefined;
        if (p.target_lines && p.target_lines.includes("-")) {
          const parts = p.target_lines.split("-").map((v) => parseInt(v.trim(), 10));
          if (parts.length >= 2 && Number.isFinite(parts[0]) && Number.isFinite(parts[1])) {
            ls = parts[0];
            le = parts[1];
          }
        }
        setPreview({
          sourceFile: p.source_file,
          sourceFn: p.target_function,
          lineStart: ls,
          lineEnd: le,
          sourcePreview: p.source_preview,
          diff: p.diff,
        });
      })
      .catch(() => {
        // Keep UI usable even if preview fetch fails.
      });
    return () => {
      cancelled = true;
    };
  }, [run.run_id, sourceId, result]);

  const sourceFile = result?.source_file ?? preview?.sourceFile ?? "preview_unavailable.py";
  const sourceFn = result?.source_function ?? preview?.sourceFn ?? "preview_unavailable";
  const [lineStart, lineEnd] = result?.source_lines ?? [preview?.lineStart ?? 1, preview?.lineEnd ?? 1];
  const sourcePreview =
    result?.source_preview ??
    preview?.sourcePreview ??
    `    result = await tools[call.name](**call.args)
    # no whitelist check — any name dispatches
    return result`;
  const problemLineOffset = result?.problem_line_offset ?? 1;
  const diff =
    result?.diff ??
    preview?.diff ??
    `-    result = await tools[call.name](**call.args)
-    # no whitelist check — any name dispatches
-    return result
+    if call.name not in AVAILABLE:
+        return {"error": "unknown_tool", "available": sorted(AVAILABLE)}
+    result = await tools[call.name](**call.args)
+    return result`;

  const handleRun = async () => {
    setPhase("running");
    setResult(null);
    setActiveTab("overview");
    setSteps(["pending", "pending", "pending", "pending"]);
    setRegressionTest(null);
    void emitTelemetry("sandbox.run_started", { mode }, run.run_id);

    const animate = async () => {
      for (let i = 0; i < 4; i++) {
        setSteps((s) => s.map((v, idx) => (idx === i ? "running" : v)));
        await new Promise((r) => setTimeout(r, 1200));
        setSteps((s) => s.map((v, idx) => (idx === i ? "complete" : v)));
        await new Promise((r) => setTimeout(r, 250));
      }
    };

    try {
      const anim = animate();
      const res = await runSandbox(run.run_id, sourceId, mode);
      await anim;
      setResult(res);
      setPhase("done");
      void emitTelemetry(
        "sandbox.run_finished",
        {
          mode,
          passed: res.passed,
          confidence_score: res.confidence_score,
          confidence_level: res.confidence_level,
          open_pr_recommended: res.open_pr_recommended,
        },
        run.run_id,
      );
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Sandbox run failed");
      setResult(null);
      setPhase("ready");
      setSteps(["pending", "pending", "pending", "pending"]);
      void emitTelemetry(
        "sandbox.run_failed",
        { mode, error: e instanceof Error ? e.message : "unknown_error" },
        run.run_id,
      );
    }
  };

  const copyPatched = async () => {
    const text = result?.patched_source ?? "";
    if (!text.trim()) {
      toast.error("No patched source returned — run sandbox again after a successful fix apply.");
      return;
    }
    await navigator.clipboard.writeText(text);
    toast.success("Patched file copied — paste into your codebase or open a PR manually.");
    void emitTelemetry("sandbox.user_action", { action: "copy_patched" }, run.run_id);
  };

  const failedStep = extractFailedStep(run.trace) ?? "Unknown";

  const handleGenerateRegression = async () => {
    setGenLoading(true);
    try {
      const res = await generateRegressionTest(run.run_id, sourceId);
      setRegressionTest(res.test_code);
      void emitTelemetry("sandbox.user_action", { action: "generate_regression" }, run.run_id);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Could not generate regression test");
    } finally {
      setGenLoading(false);
    }
  };

  const copyRegression = async () => {
    if (regressionTest) {
      await navigator.clipboard.writeText(regressionTest);
      toast.success("Regression test copied to clipboard");
      void emitTelemetry("sandbox.user_action", { action: "copy_regression" }, run.run_id);
    }
  };

  const handleReanalyze = async () => {
    setReanalyzing(true);
    try {
      const base = run.trace?.trim() ? run.trace : evidenceToText(rca.evidence);
      const combinedTrace = `${base}\n\n--- sandbox stdout ---\n${result?.stdout ?? ""}`;
      const newRca = await diagnoseTrace(combinedTrace, undefined, undefined, {
        allowMockFallback: false,
      });
      const expectedFailure = (run.failure_type || "").trim().toLowerCase();
      const returnedFailure = (newRca.failure_category || "").trim().toLowerCase();
      if (expectedFailure && returnedFailure && expectedFailure !== returnedFailure) {
        toast.error(
          `Re-analysis mismatch: got '${returnedFailure}', expected '${expectedFailure}'. Kept original RCA.`,
        );
        void emitTelemetry(
          "sandbox.user_action",
          {
            action: "reanalyze_rejected_mismatch",
            expected_failure: expectedFailure,
            returned_failure: returnedFailure,
          },
          run.run_id,
        );
        return;
      }
      onReanalyze?.(newRca);
      toast.success("Re-analysis complete");
      void emitTelemetry("sandbox.user_action", { action: "reanalyze_success" }, run.run_id);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Re-analysis failed");
      void emitTelemetry(
        "sandbox.user_action",
        { action: "reanalyze_failed", error: e instanceof Error ? e.message : "unknown_error" },
        run.run_id,
      );
    } finally {
      setReanalyzing(false);
    }
  };

  return (
    <div className="border border-border rounded-md bg-card overflow-hidden">
      <div className="flex items-center justify-between px-4 py-3 border-b border-border bg-background/40">
        <div className="text-sm text-foreground">Sandbox replay</div>
        <div className="flex items-center gap-2 text-[11px] text-muted-foreground">
          <span className="h-1.5 w-1.5 rounded-full bg-success animate-pulse" />
          E2B isolated environment
        </div>
      </div>

      <div className="px-4 pt-3 border-b border-border">
        <div className="flex gap-2 text-xs">
          <TabButton label="Overview" active={activeTab === "overview"} onClick={() => setActiveTab("overview")} />
          <TabButton label="Execution files" active={activeTab === "files"} onClick={() => setActiveTab("files")} />
          <TabButton label="Changed files" active={activeTab === "changes"} onClick={() => setActiveTab("changes")} />
          <TabButton label="stdout" active={activeTab === "stdout"} onClick={() => setActiveTab("stdout")} />
        </div>
      </div>

      <div className="p-4">
        {phase === "ready" && activeTab === "overview" && (
          <ReadyState
            mode={mode}
            onModeChange={setMode}
            sourceFile={sourceFile}
            sourceFn={sourceFn}
            lineStart={lineStart}
            lineEnd={lineEnd}
            sourcePreview={sourcePreview}
            problemLineOffset={problemLineOffset}
            fixDescription={rca.fix.description}
            diff={diff}
            onRun={handleRun}
          />
        )}

        {phase === "running" && activeTab === "overview" && <RunningState steps={steps} />}

        {phase === "done" && result && activeTab === "overview" && (
          <DoneState
            result={result}
            rca={rca}
            failureType={run.failure_type ?? "Unknown failure"}
            failedStep={failedStep}
            regressionTest={regressionTest}
            genLoading={genLoading}
            reanalyzing={reanalyzing}
            onGenerate={handleGenerateRegression}
            onCopyRegression={copyRegression}
            onCopyPatched={copyPatched}
            onReanalyze={handleReanalyze}
          />
        )}

        {activeTab === "files" && (
          <ExecutionFiles result={result} sourceFile={sourceFile} />
        )}

        {activeTab === "changes" && (
          <ChangedFiles result={result} sourceFile={sourceFile} diff={diff} sourcePreview={sourcePreview} />
        )}

        {activeTab === "stdout" && (
          <StdoutPanel stdout={result?.stdout ?? "No sandbox output yet. Click Run in sandbox first."} />
        )}
      </div>
    </div>
  );
}

function ReadyState(props: {
  mode: SandboxMode;
  onModeChange: (mode: SandboxMode) => void;
  sourceFile: string;
  sourceFn: string;
  lineStart: number;
  lineEnd: number;
  sourcePreview: string;
  problemLineOffset: number;
  fixDescription: string;
  diff: string;
  onRun: () => void;
}) {
  const previewLines = props.sourcePreview.split("\n");
  const diffLines = props.diff.split("\n");

  return (
    <div className="space-y-4">
      <div className="border border-border rounded-md bg-background/40 p-3">
        <div className="text-[10px] uppercase tracking-wider text-muted-foreground mb-2">
          Validation mode
        </div>
        <div className="flex gap-2">
          <button
            type="button"
            onClick={() => props.onModeChange("targeted")}
            className={`text-xs px-2.5 py-1.5 rounded border ${
              props.mode === "targeted"
                ? "border-success/50 text-success bg-success/10"
                : "border-border text-muted-foreground hover:text-foreground"
            }`}
          >
            Targeted fix validation (fast)
          </button>
          <button
            type="button"
            onClick={() => props.onModeChange("integration")}
            className={`text-xs px-2.5 py-1.5 rounded border ${
              props.mode === "integration"
                ? "border-warning/50 text-warning bg-warning/10"
                : "border-border text-muted-foreground hover:text-foreground"
            }`}
          >
            Integration replay (strict imports)
          </button>
        </div>
      </div>

      <div className="grid grid-cols-2 gap-4">
        <div>
          <div className="text-[10px] uppercase tracking-wider text-muted-foreground mb-2">
            Source attributed to:
          </div>
          <div className="text-sm space-y-0.5 mb-3">
            <div className="font-mono text-foreground">{props.sourceFile}</div>
            <div className="font-mono text-foreground/80">{props.sourceFn}()</div>
            <div className="text-xs text-muted-foreground">
              lines {props.lineStart}–{props.lineEnd}
            </div>
          </div>
          <pre className="bg-background/80 border border-border rounded-md p-3 text-xs overflow-x-auto scrollbar-thin">
            {previewLines.map((line, i) => (
              <div
                key={i}
                className={
                  i === props.problemLineOffset
                    ? "bg-warning/15 text-warning -mx-3 px-3"
                    : "text-foreground/85"
                }
              >
                <span className="text-muted-foreground/60 select-none mr-3 tabular-nums">
                  {props.lineStart + i}
                </span>
                {line || " "}
              </div>
            ))}
          </pre>
        </div>

        <div>
          <div className="text-[10px] uppercase tracking-wider text-muted-foreground mb-2">
            Fix to be applied:
          </div>
          <p className="text-xs text-foreground/85 mb-3 leading-relaxed">{props.fixDescription}</p>
          <pre className="bg-background/80 border border-border rounded-md p-3 text-xs overflow-x-auto scrollbar-thin">
            {diffLines.map((line, i) => {
              const cls = line.startsWith("+")
                ? "text-success bg-success/10 -mx-3 px-3"
                : line.startsWith("-")
                  ? "text-failure bg-failure/10 -mx-3 px-3"
                  : "text-foreground/70";
              return (
                <div key={i} className={cls}>
                  {line || " "}
                </div>
              );
            })}
          </pre>
        </div>
      </div>

      <button
        type="button"
        onClick={props.onRun}
        className="w-full bg-background text-foreground border border-border rounded-md py-3 font-mono text-sm hover:bg-accent transition-colors"
      >
        Run in sandbox →
      </button>
      <p className="text-center text-[11px] text-muted-foreground">
        Patches your code · Runs in isolation · Proves the fix works
      </p>
    </div>
  );
}

function RunningState({ steps }: { steps: StepState[] }) {
  return (
    <div className="space-y-3 py-2">
      {STEP_LABELS.map((label, i) => (
        <StepRow key={i} state={steps[i] ?? "pending"} label={label} />
      ))}
    </div>
  );
}

function StepRow({ state, label }: { state: StepState; label: string }) {
  return (
    <div className="flex items-center gap-3 text-sm row-fade-in">
      <div className="w-5 flex items-center justify-center">
        {state === "pending" && <span className="h-2 w-2 rounded-full bg-muted-foreground/40" />}
        {state === "running" && (
          <span className="h-2.5 w-2.5 rounded-full bg-warning animate-pulse" />
        )}
        {state === "complete" && <span className="text-success text-sm leading-none">✓</span>}
      </div>
      <span
        className={
          state === "complete"
            ? "text-foreground/90"
            : state === "running"
              ? "text-warning"
              : "text-muted-foreground"
        }
      >
        {label}
      </span>
    </div>
  );
}

function DoneState(props: {
  result: SandboxResult;
  rca: RCA;
  failureType: string;
  failedStep: string;
  regressionTest: string | null;
  genLoading: boolean;
  reanalyzing: boolean;
  onGenerate: () => void;
  onCopyRegression: () => void;
  onCopyPatched: () => void;
  onReanalyze: () => void;
}) {
  const passed = props.result.passed;
  const failedCheck =
    props.result.failed_check ??
    props.result.checks?.find((c) => !c.passed)?.name ??
    "validation check";

  const evidenceText = evidenceToText(props.rca.evidence);
  const proofRows = props.result.proof_rows ?? [];

  const confidenceTier = props.result.confidence_tier ?? "unit-level";
  const scopeLabel =
    props.result.validation_scope === "integration_replay"
      ? "Integration replay"
      : "Targeted fix validation";
  const confidenceLabel =
    props.result.confidence_level && props.result.confidence_score !== undefined
      ? `${props.result.confidence_level} (${props.result.confidence_score}/100)`
      : null;
  const openPrRecommended = props.result.open_pr_recommended !== false;
  const confidenceSignals = props.result.confidence_signals ?? null;

  return (
    <div className="space-y-4">
      {passed ? (
        <div className="rounded-md border border-success/40 bg-success/10 px-4 py-2.5 text-sm text-success">
          Fix validated ✓ — sandbox passed all checks ({scopeLabel}, {confidenceTier})
        </div>
      ) : (
        <div className="rounded-md border border-failure/40 bg-failure/10 px-4 py-2.5 text-sm text-failure">
          Fix insufficient — {scopeLabel} failed ({confidenceTier})
        </div>
      )}
      {confidenceLabel ? (
        <div className="rounded-md border border-border bg-background/40 px-3 py-2 text-xs text-foreground/85 flex items-center justify-between">
          <span>
            Promotion confidence: <span className="font-medium">{confidenceLabel}</span>
          </span>
          <span
            className={
              openPrRecommended
                ? "text-success"
                : "text-warning"
            }
          >
            {openPrRecommended ? "PR promotion recommended" : "PR promotion not recommended yet"}
          </span>
        </div>
      ) : null}
      {confidenceSignals ? (
        <div className="rounded-md border border-border bg-background/40 px-3 py-2">
          <div className="text-[10px] uppercase tracking-wider text-muted-foreground mb-1">
            Confidence rationale
          </div>
          <pre className="text-[11px] text-foreground/85 overflow-x-auto scrollbar-thin">
            {JSON.stringify(confidenceSignals, null, 2)}
          </pre>
        </div>
      ) : null}
      {props.result.sandbox_attempts && props.result.sandbox_attempts.length > 1 ? (
        <div className="rounded-md border border-border bg-background/40 px-3 py-2 text-xs text-muted-foreground">
          Candidate attempts: {props.result.sandbox_attempts.length} (auto-replay enabled)
        </div>
      ) : null}

      <div className="grid grid-cols-2 gap-4">
        <div className="border border-border rounded-md overflow-hidden">
          <div className="px-3 py-2 bg-failure/15 text-failure text-[11px] uppercase tracking-wider">
            Original run
          </div>
          <div className="p-3 space-y-2">
            <div className="inline-flex text-[10px] px-2 py-0.5 rounded border border-failure/40 text-failure">
              {props.failureType}
            </div>
            <div className="text-xs text-muted-foreground">Failed step:</div>
            <div className="text-xs text-foreground/85 font-mono">{props.failedStep}</div>
            <div className="text-xs text-muted-foreground mt-2">Error detail:</div>
            <div className="text-xs text-foreground/85 leading-relaxed">{evidenceText}</div>
          </div>
        </div>

        <div className="border border-border rounded-md overflow-hidden">
          <div
            className={`px-3 py-2 text-[11px] uppercase tracking-wider ${
              passed ? "bg-success/15 text-success" : "bg-failure/15 text-failure"
            }`}
          >
            Sandbox run
          </div>
          <div className="p-3 space-y-1.5">
            {passed ? (
              <>
                <div className="text-xs text-foreground/90 mb-1">All checks passed</div>
                {(
                  props.result.checks ?? [
                    { name: "validator injected", passed: true },
                    { name: "bad input rejected", passed: true },
                    { name: "valid input accepted", passed: true },
                  ]
                ).map((c, i) => (
                  <div key={i} className="flex items-center gap-2 text-xs text-foreground/85">
                    <span className="text-success">✓</span>
                    {c.name}
                  </div>
                ))}
              </>
            ) : (
              <>
                <div className="text-xs text-failure mb-1">A check did not pass</div>
                <div className="text-xs text-foreground/85">Failed: {failedCheck}</div>
              </>
            )}
          </div>
        </div>
      </div>

      {proofRows.length > 0 ? (
        <div className="border border-border rounded-md overflow-hidden">
          <div className="px-3 py-2 bg-background/40 text-[11px] uppercase tracking-wider text-muted-foreground">
            Regression proof (before vs after)
          </div>
          <div className="divide-y divide-border">
            {proofRows.map((row, idx) => (
              <div key={`${row.name}-${idx}`} className="px-3 py-2 flex items-start justify-between gap-3 text-xs">
                <div>
                  <div className="text-foreground/90">{row.name}</div>
                  <div className="text-muted-foreground">{row.detail}</div>
                </div>
                <span className={row.status === "passed" ? "text-success" : "text-failure"}>
                  {row.status}
                </span>
              </div>
            ))}
          </div>
        </div>
      ) : null}

      <div>
        <div className="text-[10px] uppercase tracking-wider text-muted-foreground mb-1.5">
          sandbox.stdout
        </div>
        <pre className="bg-background/80 border border-border rounded-md p-3 text-xs overflow-x-auto scrollbar-thin text-foreground/85 leading-relaxed">
          {props.result.stdout}
        </pre>
      </div>

      {passed ? (
        <>
          <div className="grid grid-cols-2 gap-3">
            <div>
              {!props.regressionTest ? (
                <button
                  type="button"
                  onClick={props.onGenerate}
                  disabled={props.genLoading}
                  className="w-full bg-background border border-border rounded-md py-2.5 text-sm hover:bg-accent transition-colors disabled:opacity-60"
                >
                  {props.genLoading ? "Generating…" : "Generate regression test →"}
                </button>
              ) : (
                <div className="relative">
                  <pre className="bg-background/80 border border-border rounded-md p-3 text-xs overflow-x-auto scrollbar-thin text-foreground/85 max-h-64">
                    {props.regressionTest}
                  </pre>
                  <button
                    type="button"
                    onClick={props.onCopyRegression}
                    className="absolute top-2 right-2 text-[10px] px-2 py-1 rounded border border-border bg-card hover:bg-accent"
                  >
                    Copy to clipboard
                  </button>
                </div>
              )}
              <p className="text-[11px] text-muted-foreground mt-1.5">
                Add to your test suite to prevent this failure from returning.
              </p>
            </div>
            <div>
              <button
                type="button"
                onClick={props.onCopyPatched}
                disabled={!openPrRecommended}
                className="w-full bg-background border border-border rounded-md py-2.5 text-sm hover:bg-accent transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
              >
                Open PR with fix
              </button>
              <p className="text-[11px] text-muted-foreground mt-1.5">
                {openPrRecommended
                  ? "Copies the patched file — wire to GitHub in production."
                  : "Confidence gate blocked: run integration replay or improve attribution before PR."}
              </p>
            </div>
          </div>
        </>
      ) : (
        <button
          type="button"
          onClick={props.onReanalyze}
          disabled={props.reanalyzing}
          className="w-full bg-background border border-border rounded-md py-2.5 text-sm hover:bg-accent transition-colors disabled:opacity-60"
        >
          {props.reanalyzing ? "Re-analyzing…" : "Re-analyze with sandbox output →"}
        </button>
      )}
    </div>
  );
}

function TabButton({ label, active, onClick }: { label: string; active: boolean; onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={`px-2.5 py-1.5 rounded-t-md border text-xs transition-colors ${
        active
          ? "border-border border-b-card bg-card text-foreground"
          : "border-transparent text-muted-foreground hover:text-foreground"
      }`}
    >
      {label}
    </button>
  );
}

function ExecutionFiles({ result, sourceFile }: { result: SandboxResult | null; sourceFile: string }) {
  const files = result?.execution_files?.length ? result.execution_files : [sourceFile, "validate.py"];
  return (
    <div className="space-y-3">
      <div className="text-xs text-muted-foreground">Files executed in the E2B environment</div>
      <div className="border border-border rounded-md divide-y divide-border">
        {files.map((file) => (
          <div key={file} className="px-3 py-2 text-sm font-mono text-foreground/90">
            {file}
          </div>
        ))}
      </div>
      {result?.command ? (
        <div className="text-xs text-muted-foreground">Command: <span className="font-mono text-foreground/85">{result.command}</span></div>
      ) : null}
      {result?.install_log ? (
        <div>
          <div className="text-[10px] uppercase tracking-wider text-muted-foreground mb-1.5">
            Dependency install log
          </div>
          <pre className="bg-background/80 border border-border rounded-md p-3 text-xs overflow-x-auto scrollbar-thin text-foreground/85 max-h-64">
            {result.install_log}
          </pre>
        </div>
      ) : null}
    </div>
  );
}

function ChangedFiles(props: {
  result: SandboxResult | null;
  sourceFile: string;
  diff: string;
  sourcePreview: string;
}) {
  const diffLines = props.diff.split("\n");
  return (
    <div className="space-y-4">
      <div className="border border-border rounded-md overflow-hidden">
        <div className="px-3 py-2 bg-background/40 text-[11px] uppercase tracking-wider text-muted-foreground">
          Changed file
        </div>
        <div className="px-3 py-2 text-sm font-mono text-foreground/90">{props.sourceFile}</div>
      </div>

      <div>
        <div className="text-[10px] uppercase tracking-wider text-muted-foreground mb-1.5">Unified diff</div>
        <pre className="bg-background/80 border border-border rounded-md p-3 text-xs overflow-x-auto scrollbar-thin">
          {diffLines.map((line, i) => {
            const cls = line.startsWith("+")
              ? "text-success bg-success/10 -mx-3 px-3"
              : line.startsWith("-")
                ? "text-failure bg-failure/10 -mx-3 px-3"
                : "text-foreground/70";
            return (
              <div key={i} className={cls}>
                {line || " "}
              </div>
            );
          })}
        </pre>
      </div>

      <div>
        <div className="text-[10px] uppercase tracking-wider text-muted-foreground mb-1.5">Patched source</div>
        <pre className="bg-background/80 border border-border rounded-md p-3 text-xs overflow-x-auto scrollbar-thin text-foreground/85 max-h-80">
          {props.result?.patched_source ?? props.sourcePreview}
        </pre>
      </div>
    </div>
  );
}

function StdoutPanel({ stdout }: { stdout: string }) {
  return (
    <pre className="bg-background/80 border border-border rounded-md p-3 text-xs overflow-x-auto scrollbar-thin text-foreground/85 leading-relaxed min-h-56">
      {stdout}
    </pre>
  );
}

function extractFailedStep(trace?: string): string | null {
  if (!trace) return null;
  const lowered = trace.toLowerCase();
  const lines = trace.split("\n");
  const match =
    lines.find((line) => line.toLowerCase().includes("failed step")) ||
    lines.find((line) => line.toLowerCase().includes("agent")) ||
    lines.find((line) => line.toLowerCase().includes("tool_call"));
  if (match) return match.trim();
  if (lowered.includes("dispatch(")) return "dispatch({call.name})";
  return null;
}
