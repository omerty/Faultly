type Status = "success" | "failed" | "slow";

const styles: Record<Status, string> = {
  success: "bg-success/15 text-success border-success/30",
  failed: "bg-failure/15 text-failure border-failure/30",
  slow: "bg-warning/15 text-warning border-warning/30",
};

export function StatusBadge({ status }: { status: Status }) {
  return (
    <span
      className={`inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-medium border ${styles[status]}`}
    >
      {status}
    </span>
  );
}

const confStyles = {
  high: "bg-success/15 text-success border-success/30",
  medium: "bg-warning/15 text-warning border-warning/30",
  low: "bg-failure/15 text-failure border-failure/30",
} as const;

export function ConfidenceBadge({ level }: { level: "high" | "medium" | "low" }) {
  return (
    <span
      className={`inline-flex items-center px-2 py-1 rounded-full text-xs font-medium border ${confStyles[level]}`}
    >
      {level} confidence
    </span>
  );
}
