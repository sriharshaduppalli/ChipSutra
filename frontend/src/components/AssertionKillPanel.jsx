const STATUS_STYLE = {
  killer: "text-emerald-300 border-emerald-500/50",
  no_kill: "text-amber-300 border-amber-500/50",
  vacuous: "text-amber-300 border-amber-500/50",
  fails_on_clean: "text-red-300 border-red-500/50",
};

const STATUS_TEXT = {
  killer: "catches faults",
  no_kill: "caught nothing",
  vacuous: "vacuous",
  fails_on_clean: "fails on clean RTL",
};

const pct = (r) => (r == null ? "n/a" : `${Math.round(r * 100)}%`);

export default function AssertionKillPanel({ result }) {
  if (!result || result.status !== "scored") {
    if (!result) return null;
    return (
      <div className="border border-[#1E293B] bg-[#0B0E14] p-3 font-mono text-xs text-slate-400" data-testid="assertion-kill-panel">
        Assertion kill score: {result.reason || result.status}
      </div>
    );
  }
  const improved = result.before_kill_ratio != null && result.before_kill_ratio !== result.kill_ratio;
  return (
    <div className="space-y-2" data-testid="assertion-kill-panel">
      <div className="font-mono text-xs uppercase tracking-widest text-slate-400">
        Assertion Kill Matrix
      </div>
      <div className="border border-[#1E293B] bg-[#0B0E14] p-3 space-y-3">
        <div className="flex flex-wrap items-center gap-2 font-mono text-xs text-slate-200">
          <span className="text-base font-semibold" data-testid="assertion-kill-ratio">
            {result.killed}/{result.total} faults caught ({pct(result.kill_ratio)})
          </span>
          {improved && (
            <span className="pin-badge text-[10px] text-emerald-300 border-emerald-500/50">
              was {result.before_killed}/{result.before_total} before mutation-guided synthesis
            </span>
          )}
          <span className="pin-badge text-[10px] text-slate-400 border-slate-700">evidence, not a proof</span>
        </div>

        <div className="grid grid-cols-1 gap-1">
          {(result.assertions || []).map((a) => (
            <div key={a.key} className="flex flex-wrap items-center gap-1.5 font-mono text-[11px]">
              <span className="text-slate-100">{a.key}</span>
              <span className={`pin-badge text-[10px] ${STATUS_STYLE[a.status] || "text-slate-300 border-slate-600"}`}>
                {STATUS_TEXT[a.status] || a.status}
              </span>
              {a.redundant && (
                <span className="pin-badge text-[10px] text-slate-400 border-slate-700">redundant</span>
              )}
              {a.kills?.length > 0 && <span className="text-slate-400">kills {a.kills.join(", ")}</span>}
            </div>
          ))}
        </div>

        {result.survivors?.length > 0 && (
          <div className="font-mono text-[11px] text-amber-300">
            Not caught by any assertion: {result.survivors.join(", ")}
          </div>
        )}

        {result.accepted?.length > 0 && (
          <div className="space-y-1">
            <div className="font-mono text-[11px] text-slate-300">
              Added by ChipSutra-VLSI (held on clean RTL, killed the target fault):
            </div>
            {result.accepted.map((a) => (
              <pre
                key={a.keys.join(",")}
                className="font-mono text-[10px] text-slate-300 whitespace-pre-wrap border border-[#1E293B] p-2"
              >
                {a.sva}
              </pre>
            ))}
          </div>
        )}

        <div className="font-mono text-[10px] text-slate-500">{result.note}</div>
      </div>
    </div>
  );
}
