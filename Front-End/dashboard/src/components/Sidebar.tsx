import { Link, useRouterState } from "@tanstack/react-router";
import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { fetchRuns, displayStatus } from "@/lib/api";

const navItems = [
  { label: "Runs", to: "/" as const, enabled: true },
  { label: "Failures", to: "/failures" as const, enabled: true },
  { label: "Test Cases", to: "/test-cases" as const, enabled: true },
  { label: "Diagnose", to: "/diagnose" as const, enabled: true },
];

export function Sidebar() {
  const pathname = useRouterState({ select: (s) => s.location.pathname });
  const [theme, setTheme] = useState<"dark" | "light">("dark");
  const { data: runs } = useQuery({
    queryKey: ["runs"],
    queryFn: fetchRuns,
    retry: false,
    refetchInterval: 10000,
  });

  const last24 = (runs ?? []).filter(
    (r) => Date.now() - new Date(r.timestamp).getTime() < 24 * 3600 * 1000,
  );
  const success = last24.filter((r) => displayStatus(r) === "success").length;
  const failed = last24.filter((r) => displayStatus(r) === "failed").length;
  const slow = last24.filter((r) => displayStatus(r) === "slow").length;

  useEffect(() => {
    const root = document.documentElement;
    const next = root.classList.contains("light") ? "light" : "dark";
    setTheme(next);
  }, []);

  const toggleTheme = () => {
    const next = theme === "dark" ? "light" : "dark";
    const root = document.documentElement;
    root.classList.remove("dark", "light");
    root.classList.add(next);
    localStorage.setItem("faultly_theme", next);
    setTheme(next);
  };

  return (
    <aside className="w-[200px] shrink-0 h-screen sticky top-0 bg-sidebar border-r border-sidebar-border flex flex-col text-sm">
      <div className="px-4 pt-5 pb-6">
        <Link to="/" className="flex items-center gap-2.5">
          <img
            src="/faultly-logo.png"
            alt=""
            className="h-8 w-8 shrink-0 rounded-md object-contain"
            width={32}
            height={32}
            aria-hidden
          />
          <span className="font-semibold text-base tracking-tight text-foreground">Faultly</span>
        </Link>
      </div>

      <nav className="px-2 flex flex-col gap-0.5">
        {navItems.map((item) => {
          const active = pathname === item.to;
          if (!item.enabled) {
            return (
              <span
                key={item.label}
                className="px-2 py-1.5 rounded text-muted-foreground/50 cursor-not-allowed select-none"
              >
                {item.label}
              </span>
            );
          }
          return (
            <Link
              key={item.label}
              to={item.to as "/"}
              className={`px-2 py-1.5 rounded transition-colors ${
                active
                  ? "bg-accent text-foreground"
                  : "text-muted-foreground hover:text-foreground hover:bg-accent/50"
              }`}
            >
              {item.label}
            </Link>
          );
        })}
      </nav>

      <div className="mt-8 px-4">
        <div className="text-[10px] uppercase tracking-wider text-muted-foreground/70 mb-2">
          Last 24h
        </div>
        <div className="space-y-1.5 text-xs">
          <StatRow color="bg-success" label="success" value={success} />
          <StatRow color="bg-failure" label="failed" value={failed} />
          <StatRow color="bg-warning" label="slow" value={slow} />
        </div>
      </div>

      <div className="mt-auto px-4 pb-4">
        <button
          type="button"
          onClick={toggleTheme}
          className="w-full mb-2 border border-border rounded px-2 py-1.5 text-[11px] text-muted-foreground hover:text-foreground hover:bg-accent transition-colors"
        >
          Theme: {theme === "dark" ? "Dark" : "Light"} (toggle)
        </button>
        <div className="border border-border rounded px-2 py-2">
          <div className="text-[10px] font-semibold tracking-widest text-failure">
            SR007
          </div>
          <div className="text-[10px] text-muted-foreground/70 mt-0.5 leading-tight">
            Applying to a16z Speedrun
          </div>
        </div>
      </div>
    </aside>
  );
}

function StatRow({ color, label, value }: { color: string; label: string; value: number }) {
  return (
    <div className="flex items-center gap-2">
      <span className={`h-1.5 w-1.5 rounded-full ${color}`} />
      <span className="text-muted-foreground flex-1">{label}</span>
      <span className="text-foreground tabular-nums">{value}</span>
    </div>
  );
}
