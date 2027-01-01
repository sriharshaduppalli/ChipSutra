import { useState } from "react";
import { API, runAgenticPipelineStream } from "@/lib/api";
import { Bot, Loader2, Play, CheckCircle2, XCircle, MinusCircle, ShieldAlert, Upload, X } from "lucide-react";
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
  const [parallelStages, setParallelStages] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [running, setRunning] = useState(false);
  const [stages, setStages] = useState({});
  const [donePayload, setDonePayload] = useState(null);
  const [activeTab, setActiveTab] = useState("rtl");

  const handleSpecUpload = async (ev) => {
    const file = ev.target.files?.[0];
    ev.target.value = "";
    if (!file) return;
    setUploading(true);
    try {
      const form = new FormData();
      form.append("file", file);
      const token = localStorage.getItem("chipsutra_token") || localStorage.getItem("token") || "";
      const res = await fetch(`${API}/agent/parse-spec-file`, {
        method: "POST",
        headers: token ? { Authorization: `Bearer ${token}` } : {},
        body: form,
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || `Upload failed (${res.status})`);
      }
      const data = await res.json();
      setSpecText(data.clean_text || "");
      toast.success(`Loaded ${data.filename} via ${data.extractor_used} (${data.tables_count || 0} table(s))`);
    } catch (err) {
      toast.error(err?.message || "Failed to parse specification file");
    } finally {
      setUploading(false);
    }
  };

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
          parallel_stages: parallelStages,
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
  const hsir = result?.hsir;
  const hsirVal = result?.hsir_validation;
  const vplan = donePayload?.vplan || result?.vplan;
  const manifest = donePayload?.manifest || result?.manifest;
  const route = result?.rtl_route;
  const subBlocks = result?.sub_block_results || [];
  const warnings = hsirVal?.warnings || [];
  const specCoverage = result?.spec_kg?.coverage || null;
  const specIrSummary = result?.spec_kg?.spec_ir_summary || null;
  const checksSv = result?.spec_kg?.checks_sv || "";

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
          <label className="flex cursor-pointer items-center gap-1.5">
            <input type="checkbox" checked={parallelStages} onChange={(e) => setParallelStages(e.target.checked)} />
            Parallel stages
          </label>
          <label className="inline-flex cursor-pointer items-center gap-1 rounded border border-slate-700 bg-slate-900 px-2 py-1 text-[11px] text-slate-200 hover:border-emerald-500">
            <Upload size={12} />
            {uploading ? "Parsing..." : "Upload spec"}
            <input
              type="file"
              accept=".pdf,.docx,.md,.txt,.rst,.tsv,.csv,.svd,.rdl,.xml"
              className="hidden"
              onChange={handleSpecUpload}
              disabled={uploading}
            />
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
            {route && (
              <span className="rounded bg-sky-500/15 px-2 py-0.5 font-mono text-sky-300">
                tier: {route.tier} (score {route.score})
              </span>
            )}
            {hsir?.design_family?.id && (
              <span className="rounded bg-indigo-500/15 px-2 py-0.5 font-mono text-indigo-300">
                {hsir.design_family.id} · {hsir.hierarchy_level?.id || "L1"}
              </span>
            )}
            {manifest?.quality_tier && (
              <span className="rounded bg-emerald-500/15 px-2 py-0.5 font-mono text-emerald-300">
                {manifest.quality_tier}
              </span>
            )}
            {mut && (
              <span className="rounded bg-slate-800 px-2 py-0.5 font-mono">
                mutants: {mut.killed}/{mut.total}
              </span>
            )}
            {specIrSummary && (
              <span className="rounded bg-teal-500/15 px-2 py-0.5 font-mono text-teal-300">
                IR: {specIrSummary.ports}p/{specIrSummary.registers}r/{specIrSummary.commands}c/{specIrSummary.behavioral_rules}br
              </span>
            )}
            {specCoverage && (
              <span className="rounded bg-emerald-500/15 px-2 py-0.5 font-mono text-emerald-300">
                cov: {specCoverage.covered}/{specCoverage.digital_total} ({Math.round(specCoverage.coverage_pct ?? 0)}%)
              </span>
            )}
            <span className="rounded bg-slate-800 px-2 py-0.5 font-mono">
              total: {result.timings_ms?.total ?? 0} ms
            </span>
          </div>

          {result.escalation_reason && (
            <div className="rounded border border-sky-500/30 bg-sky-500/10 px-3 py-1.5 font-mono text-[11px] text-sky-200">
              escalation: {result.escalation_reason}
            </div>
          )}

          {warnings.length > 0 && (
            <div className="rounded border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-200">
              <div className="mb-1 font-semibold">
                HSIR Warnings ({warnings.length}) — ambiguities & spec gaps
              </div>
              <ul className="space-y-0.5 font-mono text-[11px] text-amber-100/90">
                {warnings.slice(0, 6).map((w, idx) => (
                  <li key={idx}>[{w.code}] {w.detail}</li>
                ))}
              </ul>
            </div>
          )}

          {subBlocks.length > 0 && (
            <div className="rounded border border-slate-800 bg-slate-900/60 px-3 py-2 text-xs">
              <div className="mb-1.5 font-semibold text-slate-200">
                Decomposition Sub-Blocks ({subBlocks.length})
              </div>
              <div className="flex flex-wrap gap-1.5">
                {subBlocks.map((b) => (
                  <span
                    key={b.id}
                    className={`rounded px-2 py-0.5 font-mono text-[11px] ${
                      b.status === "template_ok"
                        ? "bg-emerald-500/15 text-emerald-300"
                        : b.status === "template_fail"
                          ? "bg-red-500/15 text-red-300"
                          : "bg-slate-800 text-slate-300"
                    }`}
                  >
                    {b.id}: {b.status}
                  </span>
                ))}
              </div>
            </div>
          )}

          {promotion && (
            <div className="flex items-center gap-2 rounded border border-emerald-500/30 bg-emerald-500/10 px-3 py-1.5 text-xs text-emerald-200">
              <ShieldAlert size={14} />
              {promotion.ok
                ? `Auto-promoted tenant golden ${promotion.id} (v${promotion.version})`
                : `Not auto-promoted: ${promotion.reason}`}
            </div>
          )}

          <div className="flex flex-wrap gap-2 text-xs">
            {[
              { id: "rtl", label: "Generated RTL" },
              { id: "tb_sv", label: "Independent spec2tb" },
              ...(checksSv ? [{ id: "checks_sv", label: "Checks (SVA)" }] : []),
              ...(specCoverage ? [{ id: "coverage", label: `Spec Coverage (${Math.round(specCoverage.coverage_pct ?? 0)}%)` }] : []),
              ...(vplan?.items?.length ? [{ id: "vplan", label: `vPlan (${vplan.summary?.completion_pct ?? 0}%)` }] : []),
              ...(donePayload?.leaf_rtl || result?.leaf_rtl
                ? [{ id: "leaf_rtl", label: "Sub-blocks" }]
                : []),
              { id: "hsir", label: "HSIR / Manifest" },
            ].map((tab) => (
              <button
                key={tab.id}
                onClick={() => setActiveTab(tab.id)}
                className={`rounded px-2.5 py-1 font-mono ${
                  activeTab === tab.id ? "bg-emerald-600/30 text-emerald-300" : "bg-slate-800 text-slate-400 hover:text-white"
                }`}
              >
                {tab.label}
              </button>
            ))}
          </div>
          {activeTab === "coverage" && specCoverage ? (
            <div className="max-h-72 space-y-2 overflow-auto rounded-lg border border-slate-800 bg-slate-950 p-3 text-xs">
              <div className="flex flex-wrap items-center gap-2 font-mono text-[11px] text-slate-300">
                <span className="rounded bg-slate-800 px-2 py-0.5">
                  covered: {specCoverage.covered}/{specCoverage.digital_total} ({(specCoverage.coverage_pct ?? 0).toFixed(1)}%)
                </span>
                <span className="rounded bg-slate-800 px-2 py-0.5">
                  unimplemented: {specCoverage.unimplemented_count ?? 0}
                </span>
                <span className="rounded bg-slate-800 px-2 py-0.5">
                  unmapped sections: {(specCoverage.unmapped_sections || []).length}
                </span>
              </div>
              <div className="overflow-x-auto">
                <table className="w-full text-left font-mono text-[11px]">
                  <thead className="border-b border-slate-800 text-slate-400">
                    <tr>
                      <th className="py-1 pr-2">ID</th>
                      <th className="py-1 pr-2">Category</th>
                      <th className="py-1 pr-2">Status</th>
                      <th className="py-1">Item</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/60">
                    {(specCoverage.items || []).map((it) => (
                      <tr key={it.item_id}>
                        <td className="py-1 pr-2 text-slate-200">{it.item_id}</td>
                        <td className="py-1 pr-2 text-slate-400">{it.category}</td>
                        <td className="py-1 pr-2">
                          <span
                            className={`rounded px-1.5 py-0.5 ${
                              it.status === "implemented_det" || it.status === "implemented_llm"
                                ? "bg-emerald-500/15 text-emerald-300"
                                : it.status === "skipped_analog"
                                  ? "bg-slate-800 text-slate-400"
                                  : "bg-amber-500/15 text-amber-300"
                            }`}
                          >
                            {it.status}
                          </span>
                        </td>
                        <td className="py-1 text-slate-300">{it.name}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          ) : activeTab === "vplan" && vplan ? (
            <div className="max-h-72 space-y-2 overflow-auto rounded-lg border border-slate-800 bg-slate-950 p-3 text-xs">
              <div className="flex flex-wrap items-center gap-2 font-mono text-[11px] text-slate-300">
                <span className="rounded bg-slate-800 px-2 py-0.5">
                  strategy: {vplan.strategy?.tb_style}
                </span>
                <span className="rounded bg-slate-800 px-2 py-0.5">
                  risk: {vplan.strategy?.risk_level}
                </span>
                <span className="rounded bg-slate-800 px-2 py-0.5">
                  completion: {vplan.summary?.completion_pct ?? 0}% ({vplan.summary?.passed ?? 0}/{vplan.summary?.total_items ?? 0})
                </span>
                <span className="rounded bg-slate-800 px-2 py-0.5">
                  blocked: {vplan.summary?.blocked_by_gap ?? 0}
                </span>
              </div>
              <div className="overflow-x-auto">
                <table className="w-full text-left font-mono text-[11px]">
                  <thead className="border-b border-slate-800 text-slate-400">
                    <tr>
                      <th className="py-1 pr-2">ID</th>
                      <th className="py-1 pr-2">Status</th>
                      <th className="py-1 pr-2">Methods</th>
                      <th className="py-1">Description</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/60">
                    {(vplan.items || []).map((it) => (
                      <tr key={it.id}>
                        <td className="py-1 pr-2 text-slate-200">{it.id}</td>
                        <td className="py-1 pr-2">
                          <span
                            className={`rounded px-1.5 py-0.5 ${
                              ["passed", "proved", "killed"].includes(it.status)
                                ? "bg-emerald-500/15 text-emerald-300"
                                : it.status === "failed"
                                  ? "bg-red-500/15 text-red-300"
                                  : it.status === "blocked_by_gap"
                                    ? "bg-amber-500/15 text-amber-300"
                                    : "bg-slate-800 text-slate-300"
                            }`}
                          >
                            {it.status}
                          </span>
                        </td>
                        <td className="py-1 pr-2 text-slate-400">{(it.methods || []).join(", ")}</td>
                        <td className="py-1 text-slate-300">{it.description}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {(vplan.next_actions || []).length > 0 && (
                <ul className="space-y-0.5 border-t border-slate-800 pt-2 font-mono text-[11px] text-sky-200">
                  {vplan.next_actions.map((a, idx) => (
                    <li key={idx}>• {a}</li>
                  ))}
                </ul>
              )}
            </div>
          ) : (
            <pre className="max-h-72 overflow-auto rounded-lg border border-slate-800 bg-slate-950 p-3 font-mono text-[11px] text-slate-200">
              {activeTab === "rtl"
                ? donePayload?.rtl || "// Empty"
                : activeTab === "tb_sv"
                  ? donePayload?.tb_sv || "// Empty"
                  : activeTab === "checks_sv"
                    ? checksSv || "// Empty"
                    : activeTab === "leaf_rtl"
                      ? donePayload?.leaf_rtl || result?.leaf_rtl || "// Empty"
                      : JSON.stringify({ hsir, hsir_validation: hsirVal, manifest }, null, 2)}
            </pre>
          )}
        </div>
      )}
    </div>
  );
}
