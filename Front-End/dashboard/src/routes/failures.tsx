import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";
import { StatusBadge } from "@/components/StatusBadge";
import { fetchRuns, formatDuration, formatRunInputSource, formatRunSummary, relativeTime } from "@/lib/api";

export const Route = createFileRoute("/failures")({
  head: () => ({ meta: [{ title: "Faultly" }] }),
  component: FailuresPage,
});

function truncate(s: string, n: number) {
  return s.length > n ? s.slice(0, n - 1) + "…" : s;
}

function FailuresPage() {
  const navigate = useNavigate();
  const { data, isLoading, isError } = useQuery({
    queryKey: ["runs"],
    queryFn: fetchRuns,
  });

  const failures = useMemo(
    () => (data ?? []).filter((r) => r.status === "failed"),
    [data],
  );

  const groups = useMemo(() => {
    const map = new Map<string, typeof failures>();
    for (const f of failures) {
      const key = f.failure_type || "uncategorized";
      const arr = map.get(key) ?? [];
      arr.push(f);
      map.set(key, arr);
    }
    return Array.from(map.entries())
      .map(([type, runs]) => ({
        type,
        runs,
        withRca: runs.filter((r) => r.has_rca).length,
        latest: runs.reduce(
          (a, b) => (new Date(a.timestamp) > new Date(b.timestamp) ? a : b),
        ),
      }))
      .sort((a, b) => b.runs.length - a.runs.length);
  }, [failures]);

  return (
    <div className="px-8 py-6 max-w-[1400px]">
      <div className="flex items-start justify-between mb-6">
        <div>
          <h1 className="text-xl font-medium tracking-tight">Failures</h1>
          <p className="text-xs text-muted-foreground mt-1">
            {failures.length} failure{failures.length === 1 ? "" : "s"} ·{" "}
            {groups.length} type{groups.length === 1 ? "" : "s"}
          </p>
        </div>
        <Link
          to="/diagnose"
          className="text-xs px-3 py-1.5 border border-border rounded hover:bg-accent transition-colors"
        >
          Diagnose a failure
        </Link>
      </div>

      {isLoading && (
        <div className="text-xs text-muted-foreground">Loading failures…</div>
      )}

      {!isLoading && failures.length === 0 && (
        <div className="border border-border rounded-md bg-card p-12 text-center">
          <div className="inline-block border border-border rounded p-3 mb-3 font-mono text-success">
            ✓
          </div>
          <div className="text-sm text-muted-foreground">
            {isError
              ? "Cannot reach backend on port 8000."
              : "No failures captured yet."}
          </div>
        </div>
      )}

      <div className="space-y-6">
        {groups.map((g, gi) => (
          <div
            key={g.type}
            className="row-fade-in border border-border rounded-md bg-card overflow-hidden"
            style={{ animationDelay: `${gi * 40}ms` }}
          >
            <div className="flex items-center justify-between px-4 py-3 border-b border-border">
              <div className="flex items-center gap-3">
                <span className="h-2 w-2 rounded-full bg-failure" />
                <span className="text-sm text-foreground">{g.type}</span>
                <span className="text-[10px] uppercase tracking-wider text-muted-foreground">
                  {g.runs.length} occurrence{g.runs.length === 1 ? "" : "s"}
                </span>
              </div>
              <div className="text-[10px] text-muted-foreground">
                {g.withRca}/{g.runs.length} with RCA · last seen{" "}
                {relativeTime(g.latest.timestamp)}
              </div>
            </div>

            <table className="w-full text-sm">
              <tbody>
                {g.runs.map((r) => (
                  <tr
                    key={r.run_id}
                    onClick={() =>
                      navigate({ to: "/runs/$runId", params: { runId: r.run_id } })
                    }
                    className="border-b border-border last:border-b-0 cursor-pointer hover:bg-accent/40"
                  >
                    <td className="px-4 py-2 text-foreground/90">
                      <div className="text-xs text-muted-foreground uppercase tracking-wide mb-0.5">
                        {formatRunSummary(r.summary, r.failure_type)}
                      </div>
                      <div>{formatRunInputSource(r.input)}</div>
                    </td>
                    <td className="px-4 py-2 w-24">
                      <StatusBadge status="failed" />
                    </td>
                    <td className="px-4 py-2 w-16">
                      {r.has_rca ? (
                        <span className="inline-block h-2 w-2 rounded-full bg-success" />
                      ) : (
                        <span className="text-muted-foreground">—</span>
                      )}
                    </td>
                    <td className="px-4 py-2 w-28 text-right text-muted-foreground tabular-nums">
                      {formatDuration(r.duration_ms)}
                    </td>
                    <td className="px-4 py-2 w-32 text-right text-muted-foreground text-xs">
                      {relativeTime(r.timestamp)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ))}
      </div>
    </div>
  );
}
