import { useState } from "react";
import { runAgenticPipelineStream } from "@/lib/api";
import { Bot, Loader2, Play, CheckCircle2, XCircle, MinusCircle, ShieldAlert, X } from "lucide-react";
import { toast } from "sonner";

const STAGE_ORDER = ["parse_spec", "spec2rtl", "spec2tb", "simulate", "debug", "mutate", "formal", "verdict"];

function StageIcon({ status }) {
  if (status === "ok") return <CheckCircle2 size={14} className="text-emerald-400" />;
  if (status === "fail") return <XCircle size={14} className="text-red-400" />;
  if (status === "running") return <Loader2 size={14} className="animate-spin text-emerald-400" />;
  return <MinusCircle size={14} className="text-slate-500" />;
}

export default function AgenticRunPanel({ projectId = null, initialSpec = "", onClose }) {
  const [specText, setSpecText] = useState(initialSpec);
  const [useLlm, setUseLlm] = useState(true);
  const [autoPromote, setAutoPromote] = useState(false);
  const [running, setRunning] = useState(false);
  const [stages, setStages] = useState({});
  const [donePayload, setDonePayload] = useState(null);
  const [activeTab, setActiveTab] = useState("rtl");

  const startRun = async () => {
    if (!specText.trim()) return toast.error("Enter a hardware specification first");
    setRunning(true);
    setStages({});
    setDonePayload(null);
    try {
      await runAgenticPipelineStream(
        {
          spec_text: specText,
          project_id: projectId,
          use_llm: useLlm,
          auto_promote: autoPromote,
        },
        (ev) => {
          if (ev.type === "progress" && ev.stage) {
            setStages((prev) => ({
              ...prev,
              [ev.stage]: { status: ev.status, message: ev.message },
            }));
          } else if (ev.type === "done") {
            setDonePayload(ev);
          } else if (ev.type === "error") {
            toast.error(ev.error || "Agentic run failed");
          }
        },
      );
    } catch (err) {
      toast.error(err?.message || "Agentic run failed");
    } finally {
      setRunning(false);
    }
  };

  const result = donePayload?.result;
  const verdict = result?.verdict;
  const mut = result?.mutation;
  const promotion = donePayload?.promotion;

  return (
    <div className="rounded-xl border border-slate-800 bg-slate-950/90 p-4 text-slate-100 shadow-xl">
      <div className="mb-3 flex items-center justify-between">
        <div className="flex items-center gap-2">
          <Bot size={18} className="text-emerald-400" />
          <h3 className="text-sm font-semibold">Agentic AI Verification Run</h3>
          <span className="rounded border border-amber-500/30 bg-amber-500/10 px-2 py-0.5 text-[10px] text-amber-300">
            OSS EDA · tool_of_record=false
          </span>
        </div>
        {onClose && (
          <button onClick={onClose} className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-white">
            <X size={16} />
          </button>
        )}
      </div>

      <textarea
        value={specText}
        onChange={(e) => setSpecText(e.target.value)}
        placeholder="# counter_en: 4-bit enabled counter&#10;Ports: clk, rst_n, enable, count[3:0]..."
        rows={6}
        className="w-full rounded-lg border border-slate-700 bg-slate-900 p-3 font-mono text-xs text-slate-100 placeholder:text-slate-500 focus:border-emerald-500 focus:outline-none"
      />

      <div className="mt-3 flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-4 text-xs text-slate-300">
          <label className="flex cursor-pointer items-center gap-1.5">
            <input type="checkbox" checked={useLlm} onChange={(e) => setUseLlm(e.target.checked)} />
            Use LLM fallback for non-template specs
          </label>
          <label className="flex cursor-pointer items-center gap-1.5">
            <input type="checkbox" checked={autoPromote} onChange={(e) => setAutoPromote(e.target.checked)} />
            Auto-promote tenant golden if 100% mutants killed
          </label>
        </div>
        <button
          onClick={startRun}
          disabled={running}
          className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-emerald-500 disabled:opacity-50"
        >
          {running ? <Loader2 size={14} className="animate-spin" /> : <Play size={14} />}
          {running ? "Running..." : "Run Pipeline"}
        </button>
      </div>

      {(running || Object.keys(stages).length > 0) && (
        <div className="mt-4 grid grid-cols-1 gap-1.5 sm:grid-cols-2">
          {STAGE_ORDER.map((stage) => {
            const info = stages[stage];
            if (!info && !running) return null;
            return (
              <div key={stage} className="flex items-center gap-2 rounded border border-slate-800 bg-slate-900/70 px-2.5 py-1.5 text-xs">
                <StageIcon status={info?.status || "idle"} />
                <span className="font-mono text-[11px] text-slate-300">{stage}</span>
                {info?.message && <span className="truncate text-[11px] text-slate-400">{info.message}</span>}
              </div>
            );
          })}
        </div>
      )}

      {result && (
        <div className="mt-4 space-y-3">
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span className="rounded bg-slate-800 px-2 py-0.5 font-mono">verdict: {verdict}</span>
            <span className="rounded bg-slate-800 px-2 py-0.5 font-mono">engine: {result.rtl_engine || "none"}</span>
            <span className="rounded bg-slate-800 px-2 py-0.5 font-mono">llm_calls: {result.llm_calls}</span>
            {mut && (
              <span className="rounded bg-slate-800 px-2 py-0.5 font-mono">
                mutants: {mut.killed}/{mut.total}
              </span>
            )}
            <span className="rounded bg-slate-800 px-2 py-0.5 font-mono">
              total: {result.timings_ms?.total ?? 0} ms
            </span>
          </div>

          {promotion && (
            <div className="flex items-center gap-2 rounded border border-emerald-500/30 bg-emerald-500/10 px-3 py-1.5 text-xs text-emerald-200">
              <ShieldAlert size={14} />
              {promotion.ok
                ? `Auto-promoted tenant golden ${promotion.id} (v${promotion.version})`
                : `Not auto-promoted: ${promotion.reason}`}
            </div>
          )}

          <div className="flex gap-2 text-xs">
            {["rtl", "tb_sv"].map((tab) => (
              <button
                key={tab}
                onClick={() => setActiveTab(tab)}
                className={`rounded px-2.5 py-1 font-mono ${
                  activeTab === tab ? "bg-emerald-600/30 text-emerald-300" : "bg-slate-800 text-slate-400 hover:text-white"
                }`}
              >
                {tab === "rtl" ? "Generated RTL" : "Independent spec2tb"}
              </button>
            ))}
          </div>
          <pre className="max-h-72 overflow-auto rounded-lg border border-slate-800 bg-slate-950 p-3 font-mono text-[11px] text-slate-200">
            {(activeTab === "rtl" ? donePayload?.rtl : donePayload?.tb_sv) || "// Empty"}
          </pre>
        </div>
      )}
    </div>
  );
}
