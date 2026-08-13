import { createFileRoute, Link } from "@tanstack/react-router";
import { useEffect, useState } from "react";
import { RcaView } from "@/components/RcaView";
import { diagnoseTrace, emitTelemetry, type RCA } from "@/lib/api";

export const Route = createFileRoute("/diagnose")({
  head: () => ({ meta: [{ title: "Faultly" }] }),
  component: DiagnosePage,
});

const STAGES = [
  "Capturing failure...",
  "Classifying error type...",
  "Generating root cause analysis...",
  "Building test case...",
];

const SAMPLE_TRACE = `[
  {
    "step_index": 1,
    "agent": "agent1_recon",
    "status": "success",
    "output": { "total_findings_written": 12 }
  },
  {
    "step_index": 2,
    "agent": "agent4_exploitability",
    "status": "success",
    "output": { "assessed_count": 5, "reported_count": 5 },
    "warnings": ["race_condition: agent4 assessed 5 findings but agent3 wrote 12 total. 7 findings never assessed."]
  }
]`;

function DiagnosePage() {
  const [trace, setTrace] = useState(SAMPLE_TRACE);
  const [tools, setTools] = useState("");
  const [framework, setFramework] = useState("custom");
  const [loading, setLoading] = useState(false);
  const [stage, setStage] = useState(0);
  const [rca, setRca] = useState<RCA | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!loading) return;
    const id = setInterval(() => setStage((s) => (s + 1) % STAGES.length), 700);
    return () => clearInterval(id);
  }, [loading]);

  const submit = async () => {
    if (!trace.trim()) return;
    setLoading(true);
    setStage(0);
    setRca(null);
    setError(null);
    void emitTelemetry("diagnose.submitted", {
      trace_length: trace.length,
      has_tools: Boolean(tools),
      has_framework: Boolean(framework),
    });
    try {
      const result = await diagnoseTrace(trace, tools || undefined, framework || undefined, {
        allowMockFallback: false,
      });
      setRca(result);
      void emitTelemetry("diagnose.completed", {
        failure_category: result.failure_category,
        confidence: result.confidence,
        hypothesis_count: result.diagnose_hypotheses?.length ?? 0,
      });
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to diagnose trace");
      void emitTelemetry("diagnose.failed", {
        error: e instanceof Error ? e.message : "unknown_error",
      });
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="px-8 py-6 max-w-[1400px]">
      <div className="mb-6">
        <h1 className="text-xl font-medium tracking-tight">Diagnose a failure</h1>
        <p className="text-xs text-muted-foreground mt-1">
          Paste a raw failed agent trace — get a root cause analysis instantly.
        </p>
        <p className="text-[11px] text-muted-foreground/80 mt-1">
          Preloaded with a sample trace for demo flow.
        </p>
        <Link to="/" className="text-xs text-muted-foreground hover:text-foreground inline-block mt-2">
          ← back to runs
        </Link>
      </div>

      {!rca && (
        <div className="space-y-3">
          <textarea
            value={trace}
            onChange={(e) => setTrace(e.target.value)}
            placeholder="Paste your failed agent trace here — logs, error messages, tool calls, anything you have..."
            className="w-full h-80 bg-card border border-border rounded-md p-4 text-xs leading-relaxed font-mono resize-none focus:outline-none focus:border-failure/60 placeholder:text-muted-foreground/60 scrollbar-thin"
            disabled={loading}
          />
          <input
            type="text"
            value={tools}
            onChange={(e) => setTools(e.target.value)}
            placeholder="What tools does your agent have access to? (optional)"
            className="w-full bg-card border border-border rounded-md px-4 py-2.5 text-sm focus:outline-none focus:border-failure/60 placeholder:text-muted-foreground/60"
            disabled={loading}
          />
          <input
            type="text"
            value={framework}
            onChange={(e) => setFramework(e.target.value)}
            placeholder="Framework (optional): langchain, crewai, custom..."
            className="w-full bg-card border border-border rounded-md px-4 py-2.5 text-sm focus:outline-none focus:border-failure/60 placeholder:text-muted-foreground/60"
            disabled={loading}
          />
          <button
            onClick={submit}
            disabled={loading || !trace.trim()}
            className="w-full border border-failure/40 bg-failure/10 text-failure rounded-md py-3 text-sm hover:bg-failure/20 transition-colors disabled:opacity-60"
          >
            {loading ? STAGES[stage] : "Diagnose failure"}
          </button>
          {error && (
            <div className="text-xs text-failure border border-failure/30 bg-failure/10 rounded-md px-3 py-2">
              {error}
            </div>
          )}
        </div>
      )}

      {rca && (
        <>
          <div className="mb-4 flex items-center justify-between">
            <div className="text-xs text-success">✓ Diagnosis complete</div>
            <button
              onClick={() => {
                setRca(null);
                setTrace(SAMPLE_TRACE);
                setTools("");
                setFramework("custom");
                setError(null);
              }}
              className="text-xs px-3 py-1.5 border border-border rounded hover:bg-accent transition-colors"
            >
              Diagnose another
            </button>
          </div>
          <RcaView rca={rca} showCopy />
        </>
      )}
    </div>
  );
}
