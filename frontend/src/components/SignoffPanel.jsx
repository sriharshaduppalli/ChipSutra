import { useCallback, useEffect, useState } from "react";
import { api, API, getToken } from "@/lib/api";
import {
  Award,
  CheckCircle2,
  AlertTriangle,
  XCircle,
  Loader2,
  X,
  Sparkles,
  Download,
  ShieldCheck,
  Play,
  FileCheck2,
} from "lucide-react";
import { toast } from "sonner";
import VerifyStrategyPicker, {
  DEFAULT_STRATEGY,
  strategyRequestFields,
} from "@/components/VerifyStrategyPicker";
import AssertionKillPanel from "@/components/AssertionKillPanel";
import SpecTracePanel from "@/components/SpecTracePanel";

// Optional stages only appear when the selected strategy plan runs them.
const STAGES = [
  { id: "analyze", label: "RTL & Protocol" },
  { id: "plan", label: "Strategy Plan" },
  { id: "testbench", label: "Auto Testbench" },
  { id: "assertions", label: "Assertion Kill Score", optional: true },
  { id: "formal", label: "Auto Formal SVA" },
  { id: "exhaustive", label: "Exhaustive", optional: true },
  { id: "equivalence", label: "Equivalence", optional: true },
  { id: "closure", label: "Coverage Closure", optional: true },
  { id: "regression", label: "Seed Regression", optional: true },
  { id: "spec", label: "Spec Trace", optional: true },
  { id: "simulate", label: "Sim + Cov + Mutate" },
  { id: "cdc", label: "Deep CDC" },
  { id: "signoff", label: "Stamp & Review" },
];

const FINDING_LABEL = {
  exhaustive: "Exhaustive enumeration",
  equivalence: "RTL-vs-RTL equivalence",
  constrained_random: "Seed regression",
  coverage_closure: "Coverage closure",
  cover_reachability: "Cover reachability",
  formal_prove: "k-induction prove",
  best_of_n: "Best-of-N bench selection",
  assertion_kill: "Assertion mutation score",
  spec_trace: "Spec traceability",
};

export default function SignoffPanel({
  project,
  selectedFileIds = [],
  currentUser,
  onClose,
  onArtifactsCreated,
}) {
  const [loading, setLoading] = useState(true);
  const [verdictData, setVerdictData] = useState(null);
  const [analysis, setAnalysis] = useState(null);
  const [analyzingLlm, setAnalyzingLlm] = useState(false);

  // Auto-Verify controls & live state
  const [runningAuto, setRunningAuto] = useState(false);
  const [useLlm, setUseLlm] = useState(true);
  const [profile, setProfile] = useState("readiness");
  const [specNote, setSpecNote] = useState("");
  const [stageMap, setStageMap] = useState({});
  const [liveMsg, setLiveMsg] = useState("");
  const [strategy, setStrategy] = useState(DEFAULT_STRATEGY);
  const [runFindings, setRunFindings] = useState(null);
  const [runPlan, setRunPlan] = useState(null);
  const [assertionKill, setAssertionKill] = useState(null);
  const [specTrace, setSpecTrace] = useState(null);
  const [contract, setContract] = useState(null);

  // Sign & Waiver controls
  const [signedBy, setSignedBy] = useState(
    currentUser?.name || currentUser?.email || ""
  );
  const [signNote, setSignNote] = useState(
    "Verified block simulation, mutation kill-rate, coverage, and SVA assertions."
  );
  const [signing, setSigning] = useState(false);
  const [waiverGate, setWaiverGate] = useState("");
  const [waiverReason, setWaiverReason] = useState("");
  const [waiverExpires, setWaiverExpires] = useState(() => {
    const d = new Date(Date.now() + 30 * 86400 * 1000);
    return d.toISOString().slice(0, 10);
  });
  const [savingWaiver, setSavingWaiver] = useState(false);
  const [downloadingZip, setDownloadingZip] = useState(false);

  const rtlFiles = (project?.files || []).filter(
    (f) =>
      ["v", "sv"].includes(f.ext) &&
      f.kind !== "tb" &&
      !String(f.original_filename || "")
        .toLowerCase()
        .match(/(_tb\.sv|_tb\.v|_sva\.sv|_formal\.sv)$/)
  );
  const chosenRtlIds = selectedFileIds.filter((id) =>
    rtlFiles.some((f) => f.id === id)
  );

  const fetchSignoff = useCallback(async () => {
    setLoading(true);
    try {
      const { data } = await api.get(`/projects/${project.id}/signoff`);
      setVerdictData(data);
      if (data.analysis) setAnalysis((prev) => ({ ...(prev || {}), ...data.analysis, llm_review: prev?.llm_review || data.analysis.llm_review }));
    } catch {
      toast.error("Could not load project sign-off status");
    }
    setLoading(false);
  }, [project.id]);

  useEffect(() => {
    fetchSignoff();
  }, [fetchSignoff]);

  const runAutoVerify = async () => {
    setRunningAuto(true);
    setStageMap({});
    setRunFindings(null);
    setRunPlan(null);
    setAssertionKill(null);
    setSpecTrace(null);
    setContract(null);
    setLiveMsg("Starting 1-Click Auto-Verify pipeline…");
    try {
      const res = await fetch(`${API}/projects/${project.id}/auto-verify/stream`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${getToken()}`,
        },
        body: JSON.stringify({
          rtl_file_ids: chosenRtlIds,
          spec: specNote,
          profile,
          level: "block",
          use_llm: useLlm,
          ...strategyRequestFields(strategy),
        }),
      });
      if (!res.ok || !res.body) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || "Auto-Verify request failed");
      }
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const parts = buffer.split("\n\n");
        buffer = parts.pop() || "";
        for (const p of parts) {
          const line = p.trim();
          if (!line.startsWith("data:")) continue;
          try {
            const ev = JSON.parse(line.slice(5).trim());
            if (ev.type === "stage") {
              setStageMap((prev) => ({ ...prev, [ev.stage]: ev.status }));
              if (ev.message) setLiveMsg(ev.message);
            } else if (ev.type === "progress" && ev.message) {
              setLiveMsg(ev.message);
            } else if (ev.type === "plan" && ev.plan) {
              setRunPlan(ev.plan);
            } else if (ev.type === "error") {
              toast.error(ev.message || "Auto-Verify stage error");
            } else if (ev.type === "done") {
              if (ev.analysis) setAnalysis(ev.analysis);
              if (ev.findings) setRunFindings(ev.findings);
              if (ev.strategy_results?.assertion_kill) setAssertionKill(ev.strategy_results.assertion_kill);
              if (ev.strategy_results?.spec_trace) setSpecTrace(ev.strategy_results.spec_trace);
              if (ev.strategy_results?.contract) setContract(ev.strategy_results.contract);
              if (ev.status === "done") {
                toast.success(
                  ev.ready_to_sign
                    ? "Auto-Verify complete — Ready for 1-Click Sign-Off!"
                    : `Auto-Verify complete (${ev.decision || "done"})`
                );
              }
            }
          } catch {}
        }
      }
      await fetchSignoff();
      if (onArtifactsCreated) onArtifactsCreated();
    } catch (e) {
      toast.error(e?.message || "Auto-Verify failed");
    }
    setRunningAuto(false);
  };

  const runAiAnalyst = async () => {
    setAnalyzingLlm(true);
    try {
      const { data } = await api.post(`/projects/${project.id}/signoff/analyze`, {
        use_llm: true,
      });
      setAnalysis(data);
      toast.success(
        data.llm_review
          ? `ChipSutra-VLSI Sign-Off review generated (${data.llm_model || "LLM"})`
          : "Deterministic DV sign-off analysis refreshed"
      );
    } catch {
      toast.error("Could not run Sign-Off Analyst");
    }
    setAnalyzingLlm(false);
  };

  const primaryRecItem = (verdictData?.records || [])[0] || null;
  const activeGenId =
    analysis?.generation_id || primaryRecItem?.generation_id || null;
  const activeRecord = primaryRecItem?.record || null;

  const handleSignRecord = async () => {
    if (!activeGenId) return;
    if (!signedBy.trim()) {
      toast.error("Enter your name or email to sign the record");
      return;
    }
    setSigning(true);
    try {
      const { data } = await api.post(
        `/generations/${activeGenId}/signoff-record/sign`,
        {
          signed_by: signedBy.trim(),
          note: signNote.trim(),
        }
      );
      toast.success(
        `Signed & sealed with ${data.crypto_scheme || "Ed25519"} (${String(data.record_id || "").slice(0, 18)}…)`
      );
      await fetchSignoff();
    } catch (e) {
      toast.error(e?.response?.data?.detail || "Could not sign record");
    }
    setSigning(false);
  };

  const handleApplyWaiver = async () => {
    if (!activeGenId || !waiverGate) return;
    if (!waiverReason.trim()) {
      toast.error("Provide an engineering reason for the waiver");
      return;
    }
    setSavingWaiver(true);
    try {
      const existing = (activeRecord?.waivers || [])
        .filter((w) => w.valid && w.gate !== waiverGate)
        .map((w) => ({
          id: w.id || `W-${w.gate}`,
          gate: w.gate,
          owner: w.owner,
          reason: "Carried forward valid waiver",
          expires: w.expires,
        }));
      const nextWaivers = [
        ...existing,
        {
          id: `W-${waiverGate.toUpperCase()}`,
          gate: waiverGate,
          owner: (signedBy || currentUser?.email || "dv-lead").trim(),
          reason: waiverReason.trim(),
          expires: waiverExpires,
        },
      ];
      await api.post(`/generations/${activeGenId}/signoff-record/waivers`, {
        waivers: nextWaivers,
      });
      toast.success(`Waiver applied to ${waiverGate}`);
      setWaiverGate("");
      setWaiverReason("");
      await fetchSignoff();
    } catch (e) {
      toast.error(e?.response?.data?.detail || "Waiver rejected");
    }
    setSavingWaiver(false);
  };

  const downloadSignoffBundle = async () => {
    setDownloadingZip(true);
    try {
      const res = await fetch(`${API}/projects/${project.id}/signoff.zip`, {
        headers: { Authorization: `Bearer ${getToken()}` },
      });
      if (!res.ok) throw new Error();
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `chipsutra_${project.id.slice(0, 8)}_signoff.zip`;
      a.click();
      URL.revokeObjectURL(url);
      toast.success("Downloaded auditable signoff.zip bundle");
    } catch {
      toast.error("Could not download sign-off bundle");
    }
    setDownloadingZip(false);
  };

  const statusBadge = (st) => {
    const s = String(st || "").toUpperCase();
    if (s === "PASS")
      return "text-emerald-400 border-emerald-500/50 bg-emerald-500/10";
    if (s === "CONDITIONAL_PASS" || s === "WAIVED")
      return "text-amber-300 border-amber-500/50 bg-amber-500/10";
    if (s === "FAIL") return "text-red-400 border-red-500/50 bg-red-500/10";
    return "text-slate-400 border-slate-600 bg-slate-800/40";
  };

  const gateIcon = (st) => {
    const s = String(st || "").toLowerCase();
    if (s === "pass")
      return <CheckCircle2 size={14} className="text-emerald-400 flex-shrink-0" />;
    if (s === "waived")
      return <AlertTriangle size={14} className="text-amber-400 flex-shrink-0" />;
    if (s === "fail")
      return <XCircle size={14} className="text-red-400 flex-shrink-0" />;
    return <AlertTriangle size={14} className="text-slate-500 flex-shrink-0" />;
  };

  const gates = analysis?.gate_breakdown || [];
  const readyToSign = Boolean(analysis?.ready_to_sign);
  const alreadySigned = Boolean(analysis?.already_signed);
  const findings = runFindings || activeRecord?.runs?.strategies || [];
  const visibleStages = STAGES.filter((s) => !s.optional || stageMap[s.id]);

  return (
    <div
      className="fixed inset-0 bg-black/75 backdrop-blur-sm z-50 flex items-center justify-center p-4"
      data-testid="signoff-modal"
    >
      <div className="card-surface w-full max-w-5xl h-[88vh] flex flex-col">
        {/* Header */}
        <div className="border-b border-[#1E293B] px-5 py-3 flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <Award size={17} className="text-emerald-400" />
            <div className="font-mono text-sm font-semibold">
              Auto-Verify & Verification Sign-Off · {project.name}
            </div>
            {verdictData?.status && (
              <span
                className={`pin-badge uppercase ${statusBadge(verdictData.status)}`}
                data-testid="signoff-verdict-badge"
              >
                {verdictData.status}
              </span>
            )}
            {typeof analysis?.confidence_score === "number" && activeRecord && (
              <span className="pin-badge text-emerald-300 border-emerald-500/30">
                Confidence {analysis.confidence_score}%
              </span>
            )}
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={downloadSignoffBundle}
              disabled={downloadingZip}
              className="btn-outline-neon text-[11px] inline-flex items-center gap-1"
              data-testid="signoff-download-zip"
            >
              <Download size={12} />{" "}
              {downloadingZip ? "Bundling…" : "Export signoff.zip"}
            </button>
            <button
              onClick={onClose}
              className="text-slate-400 hover:text-slate-100"
              data-testid="signoff-close"
            >
              <X size={16} />
            </button>
          </div>
        </div>

        {/* 1-Click Auto-Verify Launcher */}
        <div className="p-4 border-b border-[#1E293B] bg-[#0B0E14]/70 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <div className="font-mono text-xs text-emerald-400 uppercase tracking-wider">
                1-Click Autonomous Verification & Sign-Off Pipeline
              </div>
              <div className="font-mono text-[11px] text-slate-400 mt-0.5">
                Generates layered SV testbench + SVA formal assertions, runs Verilator coverage & parallel mutation, checks CDC, and stamps an Ed25519-ready sign-off record.
              </div>
            </div>
            <div className="flex flex-wrap items-center gap-2.5">
              <select
                value={profile}
                onChange={(e) => setProfile(e.target.value)}
                className="bg-[#0B0E14] border border-[#1E293B] px-2.5 py-1.5 text-xs font-mono"
                data-testid="signoff-profile-select"
              >
                <option value="readiness">Readiness Profile (OSS / Internal)</option>
                <option value="signoff">Tapeout Candidate Profile</option>
              </select>
              <label className="font-mono text-[11px] text-slate-300 inline-flex items-center gap-1.5 cursor-pointer">
                <input
                  type="checkbox"
                  checked={useLlm}
                  onChange={(e) => setUseLlm(e.target.checked)}
                  data-testid="signoff-use-llm"
                />
                ChipSutra-VLSI LLM
              </label>
              <button
                type="button"
                disabled={runningAuto || rtlFiles.length === 0}
                onClick={runAutoVerify}
                className="btn-neon text-xs inline-flex items-center gap-1.5"
                data-testid="btn-run-auto-verify"
              >
                {runningAuto ? (
                  <>
                    <Loader2 size={13} className="animate-spin" /> Auto-Verifying…
                  </>
                ) : (
                  <>
                    <Play size={13} /> Run 1-Click Auto-Verify
                  </>
                )}
              </button>
            </div>
          </div>

          <input
            value={specNote}
            onChange={(e) => setSpecNote(e.target.value)}
            placeholder="Optional design spec / requirement notes for ChipSutra-VLSI TB & SVA synthesis…"
            className="w-full bg-[#0B0E14] border border-[#1E293B] px-3 py-1.5 text-xs font-mono text-slate-200 focus:outline-none focus:border-emerald-500"
            data-testid="signoff-spec-input"
          />

          <VerifyStrategyPicker
            project={project}
            rtlFiles={rtlFiles}
            chosenRtlIds={chosenRtlIds}
            specNote={specNote}
            useLlm={useLlm}
            value={strategy}
            onChange={setStrategy}
            disabled={runningAuto}
          />

          {(runningAuto || Object.keys(stageMap).length > 0) && (
            <div className="space-y-2 pt-1">
              {runPlan && (
                <div className="font-mono text-[10px] text-cyan-300" data-testid="auto-verify-plan-line">
                  Plan: {runPlan.label} · {runPlan.run_ids.join(", ")}
                </div>
              )}
              <div className="grid grid-cols-2 md:grid-cols-6 gap-1.5">
                {visibleStages.map((s, i) => {
                  const st = stageMap[s.id];
                  const cls =
                    st === "done"
                      ? "border-emerald-500/60 bg-emerald-500/10 text-emerald-300"
                      : st === "running"
                        ? "border-cyan-400/60 bg-cyan-500/10 text-cyan-300 animate-pulse"
                        : st === "error"
                          ? "border-red-500/60 bg-red-500/10 text-red-300"
                          : "border-[#1E293B] text-slate-500";
                  return (
                    <div
                      key={s.id}
                      className={`border px-2 py-1 font-mono text-[10px] truncate ${cls}`}
                    >
                      {i + 1}. {s.label}
                    </div>
                  );
                })}
              </div>
              {liveMsg && (
                <div className="font-mono text-[11px] text-emerald-300 truncate">
                  ▸ {liveMsg}
                </div>
              )}
            </div>
          )}
        </div>

        {/* Main Scrollable Content */}
        <div className="flex-1 overflow-y-auto p-5 space-y-5">
          {loading ? (
            <div className="font-mono text-xs text-slate-400 flex items-center gap-2">
              <Loader2 size={14} className="animate-spin" /> Loading sign-off evidence…
            </div>
          ) : (
            <>
              {/* Headline + 1-Click Sign Banner */}
              <div className="border border-[#1E293B] bg-[#0F141C] p-4 space-y-3">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <div className="font-mono text-xs font-semibold text-slate-100">
                      {analysis?.headline || verdictData?.meaning}
                    </div>
                    {activeRecord?.record_id && (
                      <div className="font-mono text-[10px] text-slate-500 mt-1">
                        DUT:{" "}
                        <span className="text-slate-300">
                          {activeRecord.design?.dut}
                        </span>{" "}
                        · Protocol:{" "}
                        <span className="text-slate-300">
                          {activeRecord.design?.protocol}
                        </span>{" "}
                        · Claim:{" "}
                        <span className="text-emerald-400">
                          {activeRecord.design?.claim}
                        </span>{" "}
                        · Record SHA:{" "}
                        <span className="text-slate-400">
                          {activeRecord.record_id.slice(0, 26)}…
                        </span>
                      </div>
                    )}
                  </div>
                  <button
                    type="button"
                    onClick={runAiAnalyst}
                    disabled={analyzingLlm || !activeRecord}
                    className="btn-outline-neon text-[11px] inline-flex items-center gap-1"
                    data-testid="btn-ai-signoff-analyst"
                  >
                    {analyzingLlm ? (
                      <>
                        <Loader2 size={12} className="animate-spin" /> Analyzing…
                      </>
                    ) : (
                      <>
                        <Sparkles size={12} /> Ask ChipSutra-VLSI Analyst
                      </>
                    )}
                  </button>
                </div>

                {/* Signed Attestation Badge */}
                {alreadySigned && (
                  <div
                    className="border border-emerald-500/50 bg-emerald-500/10 p-3 flex items-center justify-between gap-3"
                    data-testid="signed-attestation-banner"
                  >
                    <div className="flex items-center gap-2.5">
                      <ShieldCheck size={18} className="text-emerald-400" />
                      <div className="font-mono text-xs text-emerald-200">
                        Signed & cryptographically sealed by{" "}
                        <span className="font-bold text-emerald-300">
                          {activeRecord?.signature?.signed_by}
                        </span>{" "}
                        ({activeRecord?.signature?.scheme || "ed25519"} verified)
                        {activeRecord?.signature?.note
                          ? ` — "${activeRecord.signature.note}"`
                          : ""}
                      </div>
                    </div>
                    <FileCheck2 size={16} className="text-emerald-400" />
                  </div>
                )}

                {/* 1-Click Human Acceptance & Ed25519 Sign Form */}
                {readyToSign && activeGenId && (
                  <div
                    className="border border-emerald-500/40 bg-emerald-500/5 p-3.5 space-y-2.5"
                    data-testid="one-click-sign-box"
                  >
                    <div className="font-mono text-[11px] text-emerald-400 uppercase tracking-wider">
                      Ready for 1-Click Sign-Off (Ed25519 Cryptographic Attestation)
                    </div>
                    <div className="grid grid-cols-1 md:grid-cols-12 gap-2">
                      <input
                        value={signedBy}
                        onChange={(e) => setSignedBy(e.target.value)}
                        placeholder="Signer name or email (required)"
                        className="md:col-span-4 bg-[#0B0E14] border border-[#1E293B] px-2.5 py-1.5 text-xs font-mono text-slate-100"
                        data-testid="signoff-signer-input"
                      />
                      <input
                        value={signNote}
                        onChange={(e) => setSignNote(e.target.value)}
                        placeholder="Acceptance note"
                        className="md:col-span-5 bg-[#0B0E14] border border-[#1E293B] px-2.5 py-1.5 text-xs font-mono text-slate-200"
                        data-testid="signoff-note-input"
                      />
                      <button
                        type="button"
                        disabled={signing}
                        onClick={handleSignRecord}
                        className="md:col-span-3 btn-neon text-xs inline-flex items-center justify-center gap-1.5"
                        data-testid="btn-sign-record"
                      >
                        {signing ? (
                          <>
                            <Loader2 size={12} className="animate-spin" /> Signing…
                          </>
                        ) : (
                          <>
                            <ShieldCheck size={13} /> Sign & Seal Record
                          </>
                        )}
                      </button>
                    </div>
                    <div className="font-mono text-[10px] text-slate-500">
                      Attaches named human acceptance + Ed25519 signature over RTL/TB/SVA SHA-256 digests. Internal readiness acceptance; not a commercial foundry tapeout certificate.
                    </div>
                  </div>
                )}
              </div>

              {/* ChipSutra-VLSI Executive Review */}
              {analysis?.llm_review && (
                <div
                  className="border border-cyan-500/30 bg-cyan-500/5 p-4 space-y-2"
                  data-testid="signoff-llm-review"
                >
                  <div className="font-mono text-[11px] uppercase tracking-wider text-cyan-300 flex items-center gap-1.5">
                    <Sparkles size={13} /> ChipSutra-VLSI Executive Sign-Off Review
                    {analysis.llm_model && (
                      <span className="text-[10px] text-slate-400">
                        ({analysis.llm_model})
                      </span>
                    )}
                  </div>
                  <pre className="font-mono text-xs text-slate-200 whitespace-pre-wrap leading-relaxed">
                    {analysis.llm_review}
                  </pre>
                </div>
              )}

              {findings.length > 0 && (
                <div className="space-y-2" data-testid="strategy-findings">
                  <div className="font-mono text-xs uppercase tracking-widest text-slate-400">
                    Verification Algorithm Results
                  </div>
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
                    {findings.map((f) => (
                      <div
                        key={f.id}
                        className={`border p-2.5 bg-[#0B0E14] ${
                          f.blocking ? "border-red-500/50" : "border-[#1E293B]"
                        }`}
                        data-testid={`finding-${f.id}`}
                      >
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="font-mono text-xs font-semibold text-slate-100">
                            {FINDING_LABEL[f.id] || f.id}
                          </span>
                          <span className="pin-badge text-[10px] text-slate-300 border-slate-600">
                            {f.status}
                          </span>
                          {f.proof ? (
                            <span className="pin-badge text-[10px] text-emerald-300 border-emerald-500/50">
                              proof
                            </span>
                          ) : (
                            <span className="pin-badge text-[10px] text-slate-400 border-slate-700">
                              evidence, not a proof
                            </span>
                          )}
                          {f.blocking && (
                            <span className="pin-badge text-[10px] text-red-300 border-red-500/50">
                              blocks sign-off
                            </span>
                          )}
                        </div>
                        <div className="font-mono text-[10px] text-slate-500 mt-1">
                          {f.engine ? `${f.engine}${f.proof_kind ? ` · ${f.proof_kind}` : ""}` : ""}
                        </div>
                        {f.detail && (
                          <div className="font-mono text-[11px] text-slate-300 mt-1 break-words">
                            {f.detail}
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                </div>
              )}

              <AssertionKillPanel result={assertionKill} />
              <SpecTracePanel result={specTrace} contract={contract} />

              {/* Evidence Gate Matrix */}
              {gates.length > 0 && (
                <div className="space-y-2">
                  <div className="font-mono text-xs uppercase tracking-widest text-slate-400">
                    Verification Evidence Gates ({gates.filter((g) => g.status === "pass").length}/{gates.length} Passed)
                  </div>
                  <div className="grid grid-cols-1 gap-2">
                    {gates.map((g) => (
                      <div
                        key={g.id}
                        className="border border-[#1E293B] bg-[#0B0E14] p-3 flex flex-wrap items-start justify-between gap-3"
                        data-testid={`gate-${g.id}`}
                      >
                        <div className="flex items-start gap-2.5 min-w-0 flex-1">
                          {gateIcon(g.status)}
                          <div className="min-w-0 flex-1">
                            <div className="flex flex-wrap items-center gap-2">
                              <span className="font-mono text-xs font-semibold text-slate-100">
                                {g.label}
                              </span>
                              <span className="font-mono text-[10px] text-slate-500">
                                ({g.id})
                              </span>
                              <span
                                className={`pin-badge uppercase text-[10px] ${statusBadge(g.status)}`}
                              >
                                {g.status}
                              </span>
                              {g.required ? (
                                <span className="font-mono text-[10px] text-amber-400">
                                  required
                                </span>
                              ) : (
                                <span className="font-mono text-[10px] text-slate-500">
                                  advisory
                                </span>
                              )}
                            </div>
                            <div className="font-mono text-[11px] text-slate-300 mt-1">
                              {g.detail}
                            </div>
                            {g.remediation && g.status !== "pass" && (
                              <div className="font-mono text-[10px] text-slate-500 mt-1">
                                Fix: {g.remediation}
                              </div>
                            )}
                          </div>
                        </div>
                        {g.status === "fail" &&
                          !["g_compile", "g_sim"].includes(g.id) &&
                          activeGenId && (
                            <button
                              type="button"
                              onClick={() => setWaiverGate(g.id)}
                              className="btn-outline-neon text-[10px]"
                              data-testid={`waive-${g.id}`}
                            >
                              Waive…
                            </button>
                          )}
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {/* Guided Waiver Modal-in-Panel */}
              {waiverGate && (
                <div className="border border-amber-500/40 bg-amber-500/5 p-3.5 space-y-2.5">
                  <div className="flex items-center justify-between">
                    <div className="font-mono text-xs text-amber-300">
                      Add Time-Bounded Engineering Waiver for `{waiverGate}`
                    </div>
                    <button
                      type="button"
                      onClick={() => setWaiverGate("")}
                      className="text-slate-400 hover:text-slate-200"
                    >
                      <X size={13} />
                    </button>
                  </div>
                  <div className="grid grid-cols-1 md:grid-cols-12 gap-2">
                    <input
                      value={waiverReason}
                      onChange={(e) => setWaiverReason(e.target.value)}
                      placeholder="Documented technical justification for waiving this gate…"
                      className="md:col-span-7 bg-[#0B0E14] border border-[#1E293B] px-2.5 py-1.5 text-xs font-mono text-slate-100"
                      data-testid="waiver-reason-input"
                    />
                    <input
                      type="date"
                      value={waiverExpires}
                      onChange={(e) => setWaiverExpires(e.target.value)}
                      className="md:col-span-3 bg-[#0B0E14] border border-[#1E293B] px-2.5 py-1.5 text-xs font-mono text-slate-200"
                      data-testid="waiver-expires-input"
                    />
                    <button
                      type="button"
                      disabled={savingWaiver}
                      onClick={handleApplyWaiver}
                      className="md:col-span-2 btn-outline-neon text-xs"
                      data-testid="btn-submit-waiver"
                    >
                      {savingWaiver ? "Saving…" : "Apply Waiver"}
                    </button>
                  </div>
                </div>
              )}

              {/* Recommended Next Actions */}
              {(analysis?.next_actions || []).length > 0 && (
                <div className="space-y-1.5">
                  <div className="font-mono text-xs uppercase tracking-widest text-slate-400">
                    Recommended Actions
                  </div>
                  {analysis.next_actions.map((act) => (
                    <div
                      key={act.id}
                      className="border border-[#1E293B] bg-[#0F141C] px-3 py-2 font-mono text-xs"
                    >
                      <span className="text-emerald-400 font-semibold">
                        {act.title}:
                      </span>{" "}
                      <span className="text-slate-300">{act.detail}</span>
                    </div>
                  ))}
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}
