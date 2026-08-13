import { useEffect, useState } from "react";
import { createFileRoute, Link } from "@tanstack/react-router";
import { useQuery } from "@tanstack/react-query";
import { ConfidenceBadge } from "@/components/StatusBadge";
import { RcaView } from "@/components/RcaView";
import { SandboxReplay } from "@/components/SandboxReplay";
import { fetchRun, formatDuration, formatRunInputName, formatRunSummary, type RCA } from "@/lib/api";

export const Route = createFileRoute("/runs/$runId")({
  head: () => ({ meta: [{ title: "Faultly" }] }),
  component: RunDetailPage,
});

function truncate(s: string, n: number) {
  return s.length > n ? s.slice(0, n - 1) + "…" : s;
}

function RunDetailPage() {
  const { runId } = Route.useParams();
  const { data, isLoading, isError } = useQuery({
    queryKey: ["run", runId],
    queryFn: () => fetchRun(runId),
  });

  const [rcaOverride, setRcaOverride] = useState<RCA | null>(null);
  const [sandboxOpen, setSandboxOpen] = useState(false);
  useEffect(() => {
    setRcaOverride(null);
    setSandboxOpen(false);
  }, [runId]);

  if (isLoading) {
    return <div className="px-8 py-6 text-sm text-muted-foreground">Loading…</div>;
  }
  if (isError || !data) {
    return (
      <div className="px-8 py-6">
        <div className="text-sm text-failure">Could not load run.</div>
        <Link to="/" className="text-xs text-muted-foreground hover:text-foreground mt-2 inline-block">
          ← back to runs
        </Link>
      </div>
    );
  }

  const rca = rcaOverride ?? data.rca ?? null;
  const displayInput = formatRunInputName(data.input);
  const displaySummary = formatRunSummary(data.summary, data.failure_type);

  return (
    <div className="px-8 py-6 max-w-[1400px]">
      {/* Top bar */}
      <div className="flex items-start justify-between mb-2">
        <div>
          <h1 className="text-xl font-medium tracking-tight">
            {displaySummary}
          </h1>
          <p className="text-xs text-muted-foreground mt-1">
            {truncate(displayInput, 100)} · {data.failure_type || "Unknown failure"}
          </p>
        </div>
        {rca ? <ConfidenceBadge level={rca.confidence} /> : null}
      </div>

      <Link to="/" className="text-xs text-muted-foreground hover:text-foreground inline-block mb-6">
        ← back to runs
      </Link>

      {/* Input + chips */}
      <div className="mb-6 border border-border rounded-md bg-card p-4">
        <div className="text-base text-foreground/95 mb-1 leading-snug">{displayInput}</div>
        <div className="text-[11px] text-muted-foreground/80 mb-3 font-mono break-all">{data.input}</div>
        <div className="flex gap-2">
          <Chip icon="⚑">{data.failure_type || "—"}</Chip>
          <Chip icon="◷">{formatDuration(data.duration_ms)}</Chip>
        </div>
      </div>

      {rca ? (
        <>
          <RcaView rca={rca} showCopy onReplay={() => {}} />
          <div className="mt-4">
            <button
              type="button"
              onClick={() => setSandboxOpen(true)}
              className="border border-border rounded-md px-4 py-2 text-sm bg-card hover:bg-accent transition-colors"
            >
              Open sandbox replay
            </button>
          </div>

          {sandboxOpen ? (
            <div className="fixed inset-0 z-50 bg-black/50 backdrop-blur-[1px] p-6">
              <div className="h-full w-full max-w-[1400px] mx-auto bg-background border border-border rounded-lg overflow-hidden shadow-2xl">
                <div className="flex items-center justify-between px-4 py-3 border-b border-border bg-card">
                  <div>
                    <div className="text-sm text-foreground">Sandbox workspace</div>
                    <div className="text-xs text-muted-foreground">
                      Inspect files, diffs, validation output, and run on demand.
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={() => setSandboxOpen(false)}
                    className="text-xs border border-border rounded px-2 py-1 hover:bg-accent"
                  >
                    Close
                  </button>
                </div>
                <div className="p-4 h-[calc(100%-64px)] overflow-y-auto">
                  <SandboxReplay
                    key={data.run_id}
                    run={data}
                    rca={rca}
                    storedSandbox={data.sandbox_payload ?? null}
                    onReanalyze={(next) => setRcaOverride(next)}
                  />
                </div>
              </div>
            </div>
          ) : null}
        </>
      ) : (
        <div className="border border-border rounded-md bg-card p-6 text-sm text-muted-foreground">
          No RCA available for this run.
        </div>
      )}
    </div>
  );
}

function Chip({ icon, children }: { icon: string; children: React.ReactNode }) {
  return (
    <span className="inline-flex items-center gap-1.5 text-[11px] px-2 py-1 rounded border border-border bg-background/40 text-muted-foreground">
      <span>{icon}</span>
      {children}
    </span>
  );
}
