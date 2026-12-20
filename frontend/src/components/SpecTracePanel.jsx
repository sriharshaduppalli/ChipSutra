const STATUS_STYLE = {
  tested_pass: "text-emerald-300 border-emerald-500/50",
  tested_fail: "text-red-300 border-red-500/50",
  tested_not_run: "text-amber-300 border-amber-500/50",
  assertion_only: "text-amber-300 border-amber-500/50",
  untraced: "text-red-300 border-red-500/50",
};

const STATUS_TEXT = {
  tested_pass: "tested, passing",
  tested_fail: "tested, failing",
  tested_not_run: "test did not run",
  assertion_only: "assertion only",
  untraced: "no test",
};

export default function SpecTracePanel({ result }) {
  if (!result) return null;
  const items = result.trace?.items || [];
  const checks = result.checks || [];
  if (!items.length && !checks.length) return null;
  return (
    <div className="space-y-2" data-testid="spec-trace-panel">
      <div className="font-mono text-xs uppercase tracking-widest text-slate-400">Spec Traceability</div>
      <div className="border border-[#1E293B] bg-[#0B0E14] p-3 space-y-3">
        {items.length > 0 && (
          <div className="grid grid-cols-1 gap-1">
            {items.map((it) => (
              <div key={it.id} className="flex flex-wrap items-center gap-1.5 font-mono text-[11px]">
                <span className="text-slate-400">{it.id}</span>
                <span className="text-slate-100">{it.text}</span>
                <span className={`pin-badge text-[10px] ${STATUS_STYLE[it.status] || "text-slate-300 border-slate-600"}`}>
                  {STATUS_TEXT[it.status] || it.status}
                </span>
                {it.tests?.length > 0 && <span className="text-slate-400">tests {it.tests.join(", ")}</span>}
                {it.properties?.length > 0 && <span className="text-slate-500">sva {it.properties.join(", ")}</span>}
              </div>
            ))}
          </div>
        )}
        {checks.map((c) => (
          <div
            key={c.check}
            className={`font-mono text-[11px] ${c.status === "mismatch" ? "text-red-300" : "text-emerald-300"}`}
          >
            {c.check}: {c.status} — {c.detail}
          </div>
        ))}
        <div className="font-mono text-[10px] text-slate-500">
          Simulation trace, not a proof. Power, area and clock gating need synthesis and power tools.
        </div>
      </div>
    </div>
  );
}
