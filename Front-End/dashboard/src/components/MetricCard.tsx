import { useEffect, useState } from "react";

type Tone = "neutral" | "success" | "warning" | "failure";

const toneClass: Record<Tone, string> = {
  neutral: "text-foreground",
  success: "text-success",
  warning: "text-warning",
  failure: "text-failure",
};

interface Props {
  label: string;
  value: number;
  suffix?: string;
  tone?: Tone;
  decimals?: number;
}

export function MetricCard({ label, value, suffix = "", tone = "neutral", decimals = 0 }: Props) {
  const [display, setDisplay] = useState(0);

  useEffect(() => {
    const start = performance.now();
    const duration = 600;
    let frame = 0;
    const tick = (now: number) => {
      const t = Math.min(1, (now - start) / duration);
      const eased = 1 - Math.pow(1 - t, 3);
      setDisplay(value * eased);
      if (t < 1) frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [value]);

  return (
    <div className="border border-border rounded-md bg-card px-4 py-3">
      <div className="text-[10px] uppercase tracking-wider text-muted-foreground">{label}</div>
      <div className={`mt-1 text-2xl font-medium tabular-nums ${toneClass[tone]}`}>
        {display.toFixed(decimals)}
        {suffix && <span className="text-base text-muted-foreground ml-0.5">{suffix}</span>}
      </div>
    </div>
  );
}
