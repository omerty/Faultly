import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";
import { CartesianGrid, Line, LineChart, XAxis, YAxis } from "recharts";
import { MetricCard } from "@/components/MetricCard";
import { StatusBadge } from "@/components/StatusBadge";
import {
  ChartContainer,
  ChartLegend,
  ChartLegendContent,
  ChartTooltip,
  ChartTooltipContent,
  type ChartConfig,
} from "@/components/ui/chart";
import {
  fetchRuns,
  displayStatus,
  formatDuration,
  formatRunInputSource,
  formatRunSummary,
  relativeTime,
  type RunSummary,
} from "@/lib/api";

export const Route = createFileRoute("/")({
  head: () => ({
    meta: [{ title: "Faultly" }],
  }),
  component: RunsPage,
});

function truncate(s: string, n: number) {
  return s.length > n ? s.slice(0, n - 1) + "…" : s;
}

function RunsPage() {
  const navigate = useNavigate();
  const { data, isLoading, isError } = useQuery({
    queryKey: ["runs"],
    queryFn: fetchRuns,
  });

  const runs: RunSummary[] = data ?? [];
  const timelineRuns = useMemo(() => [...runs].reverse(), [runs]);

  const metrics = useMemo(() => {
    const total = runs.length;
    const failures = runs.filter((r) => r.status === "failed");
    const failureRate = total ? (failures.length / total) * 100 : 0;
    const withRca = failures.filter((r) => r.has_rca).length;
    const coverage = failures.length ? (withRca / failures.length) * 100 : 0;
    const monitored = new Set(
      runs
        .map((r) => formatRunInputSource(r.input))
        .filter((s) => s && s !== "Unknown" && s !== "Manual"),
    );
    return { total, failureRate, coverage, attention: failures.length, monitoredCount: monitored.size };
  }, [runs]);

  const trendData = useMemo(() => {
    const rollingWindow = 6;
    return timelineRuns.map((r, idx, arr) => {
      const start = Math.max(0, idx - rollingWindow + 1);
      const windowSlice = arr.slice(start, idx + 1);
      const failed = windowSlice.filter((x) => x.status === "failed");
      const withRca = failed.filter((x) => x.has_rca).length;
      const failureRatePct = windowSlice.length ? (failed.length / windowSlice.length) * 100 : 0;
      const rcaCoveragePct = failed.length ? (withRca / failed.length) * 100 : 0;
      return {
        run: idx + 1,
        durationMs: Number(r.duration_ms || 0),
        failureRatePct: Math.round(failureRatePct),
        rcaCoveragePct: Math.round(rcaCoveragePct),
      };
    });
  }, [timelineRuns]);

  const chartConfig = {
    durationMs: {
      label: "Duration (ms)",
      color: "#f97316",
    },
    failureRatePct: {
      label: "Failure rate (%)",
      color: "#ef4444",
    },
    rcaCoveragePct: {
      label: "RCA coverage (%)",
      color: "#06b6d4",
    },
  } satisfies ChartConfig;

  return (
    <div className="px-8 py-6 max-w-[1400px]">
      {/* Top bar */}
      <div className="flex items-start justify-between mb-6">
        <div>
          <h1 className="text-xl font-medium tracking-tight">Faultly Runs</h1>
          <p className="text-xs text-muted-foreground mt-1">
            {runs.length} total · {metrics.attention} need attention
          </p>
        </div>
        <div className="flex gap-2">
          <Link
            to="/diagnose"
            className="text-xs px-3 py-1.5 border border-border rounded hover:bg-accent transition-colors"
          >
            Diagnose a failure
          </Link>
        </div>
      </div>

      {/* Metric cards */}
      <div className="grid grid-cols-4 gap-3 mb-6">
        <MetricCard label="Total runs" value={metrics.total} />
        <MetricCard
          label="Failure rate"
          value={metrics.failureRate}
          suffix="%"
          decimals={0}
          tone={metrics.failureRate > 30 ? "failure" : "neutral"}
        />
        <MetricCard
          label="Pipelines monitored"
          value={metrics.monitoredCount}
          tone="neutral"
        />
        <MetricCard
          label="RCA coverage"
          value={metrics.coverage}
          suffix="%"
          decimals={0}
          tone="success"
        />
      </div>

      <div className="border border-border rounded-md bg-card p-4 mb-6">
        <div className="text-sm text-foreground mb-1">Run trends</div>
        <div className="text-xs text-muted-foreground mb-3">
          Duration, failure rate, and RCA coverage across recent runs
        </div>
        {trendData.length >= 2 ? (
          <ChartContainer config={chartConfig} className="h-[260px] w-full">
            <LineChart data={trendData} margin={{ left: 8, right: 8, top: 8, bottom: 8 }}>
              <CartesianGrid vertical={false} />
              <XAxis dataKey="run" tickLine={false} axisLine={false} tickMargin={8} />
              <YAxis
                yAxisId="left"
                tickLine={false}
                axisLine={false}
                tickMargin={8}
                width={40}
                tickFormatter={(v) => `${Math.round(Number(v) / 1000)}s`}
              />
              <YAxis
                yAxisId="right"
                orientation="right"
                domain={[0, 100]}
                tickLine={false}
                axisLine={false}
                tickMargin={8}
                width={36}
                tickFormatter={(v) => `${Math.round(Number(v))}%`}
              />
              <ChartTooltip
                content={
                  <ChartTooltipContent
                    labelFormatter={(value) => `Run ${String(value)}`}
                    formatter={(value, name) => {
                      const metric = String(name);
                      if (metric === "durationMs") return [`${Math.round(Number(value))} ms`, "Duration"];
                      if (metric === "failureRatePct")
                        return [`${Math.round(Number(value))}%`, "Failure rate"];
                      return [`${Math.round(Number(value))}%`, "RCA coverage"];
                    }}
                  />
                }
              />
              <ChartLegend content={<ChartLegendContent />} />
              <Line
                yAxisId="left"
                type="monotone"
                dataKey="durationMs"
                stroke="var(--color-durationMs)"
                strokeWidth={1.5}
                strokeOpacity={0.35}
                dot={false}
                activeDot={{ r: 3 }}
              />
              <Line
                yAxisId="right"
                type="monotone"
                dataKey="failureRatePct"
                stroke="var(--color-failureRatePct)"
                strokeWidth={2}
                dot={{ r: 2 }}
                activeDot={{ r: 4 }}
              />
              <Line
                yAxisId="right"
                type="monotone"
                dataKey="rcaCoveragePct"
                stroke="var(--color-rcaCoveragePct)"
                strokeWidth={3}
                dot={{ r: 3 }}
                activeDot={{ r: 5 }}
              />
            </LineChart>
          </ChartContainer>
        ) : (
          <div className="h-[260px] rounded border border-border/60 bg-background/30 flex items-center justify-center text-xs text-muted-foreground">
            Add at least 2 runs to render trend lines
          </div>
        )}
      </div>

      {/* Table */}
      <div className="border border-border rounded-md bg-card overflow-hidden">
        <table className="w-full text-sm">
          <thead>
            <tr className="text-[10px] uppercase tracking-wider text-muted-foreground border-b border-border">
              <th className="text-left font-normal px-4 py-2">Input source</th>
              <th className="text-left font-normal px-4 py-2 w-40">Summary</th>
              <th className="text-left font-normal px-4 py-2 w-24">Status</th>
              <th className="text-left font-normal px-4 py-2 w-48">Failure type</th>
              <th className="text-left font-normal px-4 py-2 w-16">RCA</th>
              <th className="text-right font-normal px-4 py-2 w-28">Duration</th>
              <th className="text-right font-normal px-4 py-2 w-32">When</th>
            </tr>
          </thead>
          <tbody>
            {isLoading && (
              <tr>
                <td colSpan={7} className="text-center py-8 text-muted-foreground text-xs">
                  Loading runs…
                </td>
              </tr>
            )}
            {!isLoading && runs.length === 0 && (
              <tr>
                <td colSpan={7}>
                  <div className="flex flex-col items-center justify-center py-16 text-muted-foreground">
                    <div className="border border-border rounded p-3 mb-3 font-mono text-failure">▌_</div>
                    <div className="text-sm">
                      {isError
                        ? "Cannot reach backend on port 8000."
                        : "No agent runs yet. Run demos/main.py to capture your first failure."}
                    </div>
                  </div>
                </td>
              </tr>
            )}
            {runs.map((r, i) => {
              const status = displayStatus(r);
              const clickable = r.status === "failed";
              return (
                <tr
                  key={r.run_id}
                  onClick={() => clickable && navigate({ to: "/runs/$runId", params: { runId: r.run_id } })}
                  className={`row-fade-in border-b border-border last:border-b-0 ${
                    clickable ? "cursor-pointer hover:bg-accent/40" : ""
                  }`}
                  style={{ animationDelay: `${i * 30}ms` }}
                >
                  <td className="px-4 py-2.5 text-foreground/90">
                    {formatRunInputSource(r.input)}
                  </td>
                  <td className="px-4 py-2.5 text-xs text-foreground/85">
                    {formatRunSummary(r.summary, r.failure_type)}
                  </td>
                  <td className="px-4 py-2.5"><StatusBadge status={status} /></td>
                  <td className="px-4 py-2.5 text-xs text-muted-foreground">
                    {r.failure_type || "—"}
                  </td>
                  <td className="px-4 py-2.5">
                    {r.has_rca ? (
                      <span className="inline-block h-2 w-2 rounded-full bg-success" />
                    ) : (
                      <span className="text-muted-foreground">—</span>
                    )}
                  </td>
                  <td className="px-4 py-2.5 text-right text-muted-foreground tabular-nums">
                    {formatDuration(r.duration_ms)}
                  </td>
                  <td className="px-4 py-2.5 text-right text-muted-foreground text-xs">
                    {relativeTime(r.timestamp)}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}
