import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { Loader2, Wand2 } from "lucide-react";
import { toast } from "sonner";

export const DEFAULT_STRATEGY = {
  profile: "standard",
  enable: [],
  disable: [],
  referenceId: "",
  bestOfN: "",
  seeds: "",
};

const STRENGTH_STYLE = {
  complete: "text-emerald-300 border-emerald-500/50",
  oracle_dependent: "text-cyan-300 border-cyan-500/40",
  bounded: "text-amber-300 border-amber-500/40",
  bug_finding: "text-slate-300 border-slate-600",
};

const CHIP_STYLE = {
  on: "border-emerald-500/60 bg-emerald-500/10 text-emerald-300",
  off: "border-red-500/30 text-slate-500 line-through",
  idle: "border-[#1E293B] text-slate-500",
  auto: "border-dashed border-slate-600 text-slate-400",
};

const STRENGTH_LABEL = {
  complete: "complete",
  oracle_dependent: "complete w/ oracle",
  bounded: "bounded",
  bug_finding: "bug-finding",
};

export function strategyRequestFields(strategy) {
  const knobs = {};
  const n = parseInt(strategy.bestOfN, 10);
  if (!Number.isNaN(n)) knobs.best_of_n = n;
  const seeds = String(strategy.seeds || "")
    .split(/[\s,]+/)
    .map((s) => parseInt(s, 10))
    .filter((s) => !Number.isNaN(s));
  if (seeds.length) knobs.seeds = seeds;
  return {
    strategy_profile: strategy.profile || "standard",
    enable_strategies: strategy.enable,
    disable_strategies: strategy.disable,
    reference_file_ids: strategy.referenceId ? [strategy.referenceId] : [],
    knobs,
  };
}

export default function VerifyStrategyPicker({
  project,
  rtlFiles,
  chosenRtlIds,
  specNote,
  useLlm,
  value,
  onChange,
  disabled,
}) {
  const [catalog, setCatalog] = useState(null);
  const [plan, setPlan] = useState(null);
  const [planning, setPlanning] = useState(false);

  useEffect(() => {
    let live = true;
    api
      .get("/verify/strategies")
      .then(({ data }) => live && setCatalog(data))
      .catch(() => live && setCatalog({ strategies: [], profiles: [], tools: {} }));
    return () => {
      live = false;
    };
  }, []);

  const set = (patch) => {
    setPlan(null);
    onChange({ ...value, ...patch });
  };

  const profiles = catalog?.profiles || [];
  const strategies = catalog?.strategies || [];
  const tools = catalog?.tools || {};
  const activeProfile = profiles.find((p) => p.id === value.profile);
  const inProfile = new Set(activeProfile?.strategies || []);
  // "on" | "off" (explicitly disabled) | "idle" | "auto" (the recommender decides).
  const chipState = (sid) => {
    if (value.disable.includes(sid)) return "off";
    if (value.enable.includes(sid) || inProfile.has(sid)) return "on";
    return value.profile === "auto" ? "auto" : "idle";
  };

  const toggle = (sid) => {
    const enable = value.enable.filter((s) => s !== sid);
    const disable = value.disable.filter((s) => s !== sid);
    const st = chipState(sid);
    if (value.profile === "auto") {
      if (st === "auto") enable.push(sid);
      else if (st === "on") disable.push(sid);
    } else if (st === "on") {
      if (inProfile.has(sid)) disable.push(sid);
    } else if (st === "idle") {
      enable.push(sid);
    }
    set({ enable, disable });
  };

  const referenceChoices = rtlFiles.filter((f) => !chosenRtlIds.includes(f.id));

  const recommend = async () => {
    setPlanning(true);
    try {
      const req = strategyRequestFields(value);
      const { data } = await api.post(`/projects/${project.id}/verify/plan`, {
        rtl_file_ids: chosenRtlIds,
        spec: specNote,
        use_llm: useLlm,
        ...req,
      });
      setPlan(data);
      toast.success(`Recommended: ${data.label}`);
    } catch (e) {
      toast.error(e?.response?.data?.detail || "Could not build a verification plan");
    }
    setPlanning(false);
  };

  const adopt = () => {
    if (!plan) return;
    onChange({ ...value, profile: plan.profile, enable: [], disable: [] });
    toast.success(`Profile set to ${plan.label}`);
  };

  return (
    <div className="border border-[#1E293B] bg-[#0F141C] p-3 space-y-2.5" data-testid="verify-strategy-picker">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-mono text-[11px] uppercase tracking-wider text-cyan-300">
          Verification algorithms
        </span>
        <select
          value={value.profile}
          disabled={disabled}
          onChange={(e) => set({ profile: e.target.value, enable: [], disable: [] })}
          className="bg-[#0B0E14] border border-[#1E293B] px-2 py-1 text-xs font-mono"
          data-testid="strategy-profile-select"
        >
          <option value="auto">Auto (recommend from design traits)</option>
          {profiles.map((p) => (
            <option key={p.id} value={p.id}>
              {p.label}
            </option>
          ))}
        </select>
        <select
          value={value.referenceId}
          disabled={disabled}
          onChange={(e) => set({ referenceId: e.target.value })}
          className="bg-[#0B0E14] border border-[#1E293B] px-2 py-1 text-xs font-mono max-w-[14rem]"
          data-testid="strategy-reference-select"
          title="Reference (golden) RTL for equivalence checking"
        >
          <option value="">No reference RTL</option>
          {referenceChoices.map((f) => (
            <option key={f.id} value={f.id}>
              Ref: {f.original_filename}
            </option>
          ))}
        </select>
        <input
          value={value.seeds}
          disabled={disabled}
          onChange={(e) => set({ seeds: e.target.value })}
          placeholder="seeds e.g. 1,7,13"
          className="bg-[#0B0E14] border border-[#1E293B] px-2 py-1 text-xs font-mono w-32"
          data-testid="strategy-seeds-input"
        />
        <select
          value={value.bestOfN}
          disabled={disabled || !useLlm}
          onChange={(e) => set({ bestOfN: e.target.value })}
          className="bg-[#0B0E14] border border-[#1E293B] px-2 py-1 text-xs font-mono"
          data-testid="strategy-best-of-n"
          title="Candidate benches drafted by ChipSutra-VLSI; the simulator picks the winner"
        >
          <option value="">Best-of-N: profile default</option>
          {[0, 1, 2, 3, 4].map((n) => (
            <option key={n} value={String(n)}>
              Best-of-{n}
            </option>
          ))}
        </select>
        <button
          type="button"
          onClick={recommend}
          disabled={disabled || planning || rtlFiles.length === 0}
          className="btn-outline-neon text-[11px] inline-flex items-center gap-1"
          data-testid="btn-recommend-strategy"
        >
          {planning ? <Loader2 size={12} className="animate-spin" /> : <Wand2 size={12} />}
          Recommend for my design
        </button>
      </div>

      {activeProfile && (
        <div className="font-mono text-[10px] text-slate-500">{activeProfile.goal}</div>
      )}

      <div className="flex flex-wrap gap-1.5">
        {strategies.map((s) => {
          const st = s.always_on ? "on" : chipState(s.id);
          return (
            <button
              key={s.id}
              type="button"
              disabled={disabled || s.always_on}
              onClick={() => toggle(s.id)}
              title={`${s.description}${s.always_on ? " (always on)" : st === "auto" ? " (recommender decides)" : ""}`}
              className={`border px-1.5 py-0.5 font-mono text-[10px] ${CHIP_STYLE[st]}`}
              data-testid={`strategy-chip-${s.id}`}
            >
              {s.label}
              {s.llm ? " · LLM" : ""}
            </button>
          );
        })}
      </div>

      <div className="font-mono text-[10px] text-slate-500">
        Engines on this host:{" "}
        {["verilator", "sby", "yosys", "eqy"].map((t) => (
          <span key={t} className={tools[t] ? "text-emerald-400" : "text-slate-600"}>
            {t}
            {tools[t] ? "✓" : "✗"}{" "}
          </span>
        ))}
        · Missing engines fall back to bounded checks, which are labelled as such and are not proofs.
      </div>

      {plan && (
        <div className="border border-cyan-500/30 bg-cyan-500/5 p-2.5 space-y-1.5" data-testid="strategy-plan">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="font-mono text-xs text-cyan-200">
              Recommended: <span className="font-semibold">{plan.label}</span> · {plan.run_ids.length} algorithm(s) ·
              cost {plan.estimated_cost}
            </div>
            <button type="button" onClick={adopt} className="btn-neon text-[10px]" data-testid="btn-adopt-plan">
              Use this plan
            </button>
          </div>
          <ul className="font-mono text-[10px] text-slate-300 list-disc pl-4">
            {(plan.rationale || []).map((r) => (
              <li key={r}>{r}</li>
            ))}
          </ul>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-1">
            {plan.strategies.map((r) => (
              <div key={r.id} className="font-mono text-[10px] flex items-center gap-1.5 min-w-0">
                <span className={r.status === "run" ? "text-emerald-400" : "text-slate-600"}>
                  {r.status === "run" ? "●" : "○"}
                </span>
                <span className={r.status === "run" ? "text-slate-200" : "text-slate-500"}>{r.label}</span>
                {r.status === "run" ? (
                  <span className={`pin-badge text-[9px] ${STRENGTH_STYLE[r.proof_strength] || ""}`}>
                    {STRENGTH_LABEL[r.proof_strength] || r.proof_strength} · {r.engine}
                  </span>
                ) : (
                  <span className="text-slate-600 truncate" title={r.reason}>
                    skipped: {r.reason}
                  </span>
                )}
                {r.added_by && <span className="text-cyan-400">+{r.added_by}</span>}
              </div>
            ))}
          </div>
          {plan.advisor?.rationale && (
            <pre className="font-mono text-[10px] text-slate-300 whitespace-pre-wrap border-t border-cyan-500/20 pt-1.5">
              {plan.advisor.rationale}
            </pre>
          )}
        </div>
      )}
    </div>
  );
}
