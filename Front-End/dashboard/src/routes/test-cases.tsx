import { createFileRoute, Link } from "@tanstack/react-router";
import { useQueries, useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { toast } from "sonner";
import { ConfidenceBadge } from "@/components/StatusBadge";
import { fetchRun, fetchRuns, relativeTime, type RunDetail } from "@/lib/api";

export const Route = createFileRoute("/test-cases")({
  head: () => ({ meta: [{ title: "Faultly" }] }),
  component: TestCasesPage,
});

function TestCasesPage() {
  const { data: runs, isLoading } = useQuery({
    queryKey: ["runs"],
    queryFn: fetchRuns,
  });

  const failedWithRca = useMemo(
    () => (runs ?? []).filter((r) => r.status === "failed" && r.has_rca),
    [runs],
  );

  const detailQueries = useQueries({
    queries: failedWithRca.map((r) => ({
      queryKey: ["run", r.run_id],
      queryFn: () => fetchRun(r.run_id),
    })),
  });

  const cases = useMemo(() => {
    return detailQueries
      .map((q) => q.data)
      .filter((d): d is RunDetail => Boolean(d?.rca?.test_case));
  }, [detailQueries]);

  const allLoaded = detailQueries.every((q) => !q.isLoading);

  return (
    <div className="px-8 py-6 max-w-[1400px]">
      <div className="flex items-start justify-between mb-6">
        <div>
          <h1 className="text-xl font-medium tracking-tight">Test cases</h1>
          <p className="text-xs text-muted-foreground mt-1">
            {cases.length} reproducible test{cases.length === 1 ? "" : "s"}{" "}
            generated from failures
          </p>
        </div>
        <Link
          to="/diagnose"
          className="text-xs px-3 py-1.5 border border-border rounded hover:bg-accent transition-colors"
        >
          Diagnose a failure
        </Link>
      </div>

      {(isLoading || !allLoaded) && cases.length === 0 && (
        <div className="text-xs text-muted-foreground">Loading test cases…</div>
      )}

      {allLoaded && cases.length === 0 && (
        <div className="border border-border rounded-md bg-card p-12 text-center">
          <div className="inline-block border border-border rounded p-3 mb-3 font-mono text-failure">
            ▌_
          </div>
          <div className="text-sm text-muted-foreground">
            No test cases yet. Generate one by diagnosing a failure.
          </div>
        </div>
      )}

      <div className="space-y-3">
        {cases.map((run, i) => (
          <TestCaseCard key={run.run_id} run={run} index={i} />
        ))}
      </div>
    </div>
  );
}

function TestCaseCard({ run, index }: { run: RunDetail; index: number }) {
  const [open, setOpen] = useState(false);
  const tc = run.rca!.test_case;

  const pytest = useMemo(() => generatePytest(run), [run]);

  const copy = async () => {
    await navigator.clipboard.writeText(pytest);
    toast.success("Test copied to clipboard");
  };

  return (
    <div
      className="row-fade-in border border-border rounded-md bg-card overflow-hidden"
      style={{ animationDelay: `${index * 30}ms` }}
    >
      <button
        onClick={() => setOpen((v) => !v)}
        className="w-full flex items-center justify-between px-4 py-3 hover:bg-accent/40 transition-colors text-left"
      >
        <div className="flex items-center gap-3 min-w-0">
          <span className="text-muted-foreground text-xs">{open ? "▾" : "▸"}</span>
          <span className="text-sm text-foreground truncate">
            {run.failure_type || "test"}
          </span>
          <span className="text-xs text-muted-foreground truncate hidden md:inline">
            — {tc.input}
          </span>
        </div>
        <div className="flex items-center gap-3 shrink-0">
          <ConfidenceBadge level={run.rca!.confidence} />
          <span className="text-[10px] text-muted-foreground">
            {relativeTime(run.timestamp)}
          </span>
        </div>
      </button>

      {open && (
        <div className="border-t border-border p-4 space-y-3">
          <Field label="Input" value={tc.input} />
          <Field label="Expected behavior" value={tc.expected_behavior} />
          <Field label="Why it fails" value={tc.why_it_fails} />

          <div>
            <div className="flex items-center justify-between mb-1.5">
              <div className="text-[10px] uppercase tracking-wider text-muted-foreground">
                pytest
              </div>
              <button
                onClick={copy}
                className="text-[10px] px-2 py-1 rounded border border-border hover:bg-accent transition-colors"
              >
                Copy test
              </button>
            </div>
            <pre className="bg-background/80 border border-border rounded-md p-3 text-xs overflow-x-auto scrollbar-thin">
              <code className="text-foreground/90">{pytest}</code>
            </pre>
          </div>

          <Link
            to="/runs/$runId"
            params={{ runId: run.run_id }}
            className="inline-block text-xs text-muted-foreground hover:text-foreground"
          >
            View full RCA →
          </Link>
        </div>
      )}
    </div>
  );
}

function Field({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <div className="text-[10px] uppercase tracking-wider text-muted-foreground">
        {label}
      </div>
      <div className="text-sm text-foreground/90 leading-snug mt-0.5">{value}</div>
    </div>
  );
}

function generatePytest(run: RunDetail): string {
  const tc = run.rca!.test_case;
  const safeName =
    (run.failure_type || "agent_failure")
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "_")
      .replace(/^_|_$/g, "") || "agent_failure";
  const escaped = tc.input.replace(/"/g, '\\"');
  return `import pytest
from agent import run_agent

# Auto-generated by Faultly from run ${run.run_id}
# Why it fails: ${tc.why_it_fails}

def test_${safeName}():
    """${tc.expected_behavior}"""
    result = run_agent("${escaped}")
    assert result.status == "success", (
        f"Expected agent to handle this gracefully, got: {result.error}"
    )
`;
}
