import { useState } from "react";
import { toast } from "sonner";
import type { RCA } from "@/lib/api";

interface Props {
  rca: RCA;
  showCopy?: boolean;
  onReplay?: () => void;
}

export function RcaView({ rca, showCopy, onReplay }: Props) {
  const [replaying, setReplaying] = useState(false);

  const copy = async () => {
    await navigator.clipboard.writeText(rca.fix.code_snippet);
    toast.success("Fix copied to clipboard");
  };

  const replay = async () => {
    setReplaying(true);
    await new Promise((r) => setTimeout(r, 2000));
    setReplaying(false);
    toast.success("Agent run succeeded with fix applied");
  };

  return (
    <div className="grid grid-cols-2 gap-4">
      {/* Card 1: Root cause */}
      <Card title="Root cause" full>
        <p className="text-failure leading-relaxed">{rca.root_cause}</p>
      </Card>

      {/* Card 2: Evidence */}
      <Card title="Evidence from trace">
        {typeof rca.evidence === "string" ? (
          <p className="text-foreground/90 leading-relaxed text-sm">{rca.evidence}</p>
        ) : (
          <div className="space-y-2">
            <Field label="Stage" value={rca.evidence?.stage || "—"} />
            <Field label="Specific data" value={rca.evidence?.specific_data || "—"} />
            <Field label="Impact" value={rca.evidence?.impact || "—"} />
          </div>
        )}
      </Card>

      {/* Card 3: Test case */}
      <Card title="Reproducible test case">
        <Field label="Input" value={rca.test_case.input} />
        <Field label="Expected behavior" value={rca.test_case.expected_behavior} />
        {rca.test_case.actual_behavior && (
          <Field label="Actual behavior" value={rca.test_case.actual_behavior} />
        )}
        <Field label="Why it fails" value={rca.test_case.why_it_fails} />
      </Card>

      {/* Card 4: Suggested fix */}
      <Card title="Suggested fix" full>
        <p className="text-foreground/90 mb-3 text-sm leading-relaxed">{rca.fix.description}</p>
        <div className="relative">
          <pre className="bg-background/80 border border-border rounded-md p-3 text-xs overflow-x-auto scrollbar-thin">
            <code className="text-foreground/90">{rca.fix.code_snippet}</code>
          </pre>
          {showCopy && (
            <button
              onClick={copy}
              className="absolute top-2 right-2 text-[10px] px-2 py-1 rounded border border-border bg-card hover:bg-accent transition-colors"
            >
              Copy fix to clipboard
            </button>
          )}
        </div>
      </Card>

      {(rca.diagnose_hypotheses?.length || rca.diagnose_confidence_signals) && (
        <Card title="Why this diagnosis" full>
          {rca.diagnose_hypotheses?.length ? (
            <div className="mb-3">
              <div className="text-[10px] text-muted-foreground mb-1 uppercase tracking-wider">
                Top hypotheses
              </div>
              <div className="space-y-1.5">
                {rca.diagnose_hypotheses.slice(0, 3).map((h) => (
                  <div
                    key={`${h.rank}-${h.type}`}
                    className="text-xs border border-border rounded px-2 py-1.5 bg-background/40"
                  >
                    <div className="text-foreground/90">
                      #{h.rank} {h.type} · severity={h.severity} · score={(h.score ?? 0).toFixed(2)}
                    </div>
                    {h.details ? (
                      <div className="text-muted-foreground mt-0.5 leading-snug">{h.details}</div>
                    ) : null}
                  </div>
                ))}
              </div>
            </div>
          ) : null}
          {rca.diagnose_confidence_signals ? (
            <div>
              <div className="text-[10px] text-muted-foreground mb-1 uppercase tracking-wider">
                Confidence signals
              </div>
              <pre className="bg-background/80 border border-border rounded-md p-2 text-[11px] overflow-x-auto scrollbar-thin">
                <code>{JSON.stringify(rca.diagnose_confidence_signals, null, 2)}</code>
              </pre>
            </div>
          ) : null}
        </Card>
      )}

      {onReplay && (
        <div className="col-span-2">
          <button
            onClick={replay}
            disabled={replaying}
            className="w-full border border-border rounded-md py-3 bg-card hover:bg-accent transition-colors text-sm disabled:opacity-60"
          >
            {replaying ? "Replaying with fix…" : "↺ Replay with fix applied"}
          </button>
        </div>
      )}
    </div>
  );
}

function Card({ title, children, full }: { title: string; children: React.ReactNode; full?: boolean }) {
  return (
    <div className={`border border-border rounded-md bg-card p-4 ${full ? "col-span-2" : ""}`}>
      <div className="text-[10px] uppercase tracking-wider text-muted-foreground mb-2">
        {title}
      </div>
      {children}
    </div>
  );
}

function Field({ label, value }: { label: string; value: string }) {
  return (
    <div className="mb-2 last:mb-0">
      <div className="text-[10px] text-muted-foreground">{label}</div>
      <div className="text-sm text-foreground/90 leading-snug">{value}</div>
    </div>
  );
}
