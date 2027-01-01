import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { useAuth } from "@/context/AuthContext";
import { FileText, Download, ShieldAlert, ShieldCheck, X } from "lucide-react";
import { toast } from "sonner";

const TILE_COLOR = {
  pass: "text-emerald-400 border-emerald-500/40",
  fail: "text-red-400 border-red-500/40",
  skip: "text-amber-400 border-amber-500/40",
  missing: "text-slate-500 border-[#1E293B]",
};

export default function Reports() {
  const { user } = useAuth();
  const [projects, setProjects] = useState([]);
  const [selected, setSelected] = useState(null);
  const [gens, setGens] = useState([]);
  const [signoff, setSignoff] = useState(null);
  const [trace, setTrace] = useState(null);
  const [learning, setLearning] = useState(null);
  const [showLearning, setShowLearning] = useState(false);
  const [evidenceGenId, setEvidenceGenId] = useState(null);
  const [evidence, setEvidence] = useState(null);
  const [waiverForm, setWaiverForm] = useState({ gate: "", reason: "", expires: "" });
  const [signNote, setSignNote] = useState("");
  const [evidenceBusy, setEvidenceBusy] = useState(false);

  useEffect(() => {
    api.get("/projects").then(r => setProjects(r.data));
  }, []);

  useEffect(() => {
    if (!showLearning || learning) return;
    api.get("/learning/status").then(r => setLearning(r.data)).catch(() => setLearning(null));
  }, [showLearning, learning]);

  useEffect(() => {
    if (!selected) {
      setGens([]);
      setSignoff(null);
      setTrace(null);
      setEvidenceGenId(null);
      setEvidence(null);
      return;
    }
    api.get(`/projects/${selected}/generations`).then(r => setGens(r.data));
    api.get(`/projects/${selected}/signoff`).then(r => setSignoff(r.data)).catch(() => setSignoff(null));
    api.get(`/projects/${selected}/traceability`).then(r => setTrace(r.data)).catch(() => setTrace(null));
  }, [selected]);

  const openEvidence = async (genId) => {
    setEvidenceGenId(genId);
    setEvidenceBusy(true);
    try {
      const { data } = await api.get(`/generations/${genId}/signoff-record`);
      setEvidence(data);
    } catch (err) {
      toast.error(err.response?.data?.detail || "Could not load sign-off evidence record");
    } finally {
      setEvidenceBusy(false);
    }
  };

  const addWaiver = async (e) => {
    e.preventDefault();
    if (!evidenceGenId || !waiverForm.gate || !waiverForm.reason || !waiverForm.expires) return;
    setEvidenceBusy(true);
    try {
      const existing = (evidence?.record?.waivers || []).map((w) => ({
        id: w.id || "",
        gate: w.gate,
        owner: w.owner,
        reason: w.reason,
        expires: w.expires,
      }));
      await api.post(`/generations/${evidenceGenId}/signoff-record/waivers`, {
        waivers: [
          ...existing,
          {
            id: `W-${existing.length + 1}`,
            gate: waiverForm.gate,
            owner: user?.email || user?.name || "lead",
            reason: waiverForm.reason,
            expires: waiverForm.expires,
          },
        ],
      });
      setWaiverForm({ gate: "", reason: "", expires: "" });
      toast.success("Waiver recorded");
      await openEvidence(evidenceGenId);
    } catch (err) {
      toast.error(err.response?.data?.detail || "Waiver rejected");
    } finally {
      setEvidenceBusy(false);
    }
  };

  const signEvidence = async (e) => {
    e.preventDefault();
    if (!evidenceGenId) return;
    setEvidenceBusy(true);
    try {
      const { data } = await api.post(`/generations/${evidenceGenId}/signoff-record/sign`, {
        signed_by: user?.email || user?.name || "dv_engineer",
        note: signNote,
      });
      setSignNote("");
      toast.success(data?.warning || "Sign-off record cryptographically signed (Ed25519)");
      await openEvidence(evidenceGenId);
    } catch (err) {
      toast.error(err.response?.data?.detail || "Sign-off failed");
    } finally {
      setEvidenceBusy(false);
    }
  };

  const downloadEvidenceMd = async () => {
    if (!evidenceGenId) return;
    try {
      const { data } = await api.get(`/generations/${evidenceGenId}/signoff-report.md`, { responseType: "blob" });
      const url = URL.createObjectURL(data);
      const a = document.createElement("a");
      a.href = url;
      a.download = `signoff_report_${evidenceGenId.slice(0, 8)}.md`;
      a.click();
      URL.revokeObjectURL(url);
    } catch {
      toast.error("Failed to download report");
    }
  };

  const download = (g) => {
    const ext = ["testbench","assertions","checkers","covergroups","spec2rtl","coverage_holes","formal_hints"].includes(g.module) ? "sv" : "md";
    const blob = new Blob([g.output || ""], { type: "text/plain" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url; a.download = `chipsutra_${g.module}_${g.id.slice(0,8)}.${ext}`; a.click();
    URL.revokeObjectURL(url);
  };

  const downloadSignoff = async () => {
    if (!selected) return;
    const { data } = await api.get(`/projects/${selected}/signoff.zip`, { responseType: "blob" });
    const url = URL.createObjectURL(data);
    const a = document.createElement("a");
    a.href = url;
    a.download = `chipsutra_signoff_${selected.slice(0, 8)}.zip`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const rec = evidence?.record;
  const ver = evidence?.integrity;

  return (
    <div className="p-8" data-testid="reports-page">
      <div className="pin-badge mb-2 inline-block">ARTIFACTS</div>
      <h1 className="font-display text-3xl font-bold mb-1">Reports & Downloads</h1>
      <p className="font-mono text-xs text-slate-400 mb-6">Download every generation artifact you've produced. Readiness tiles are not vendor sign-off.</p>

      <div className="mb-6">
        <button
          type="button"
          onClick={() => setShowLearning((v) => !v)}
          className="font-mono text-[11px] text-slate-500 hover:text-slate-300 transition"
          data-testid="model-learning-toggle"
        >
          {showLearning ? "▾ Hide model telemetry" : "▸ Show model telemetry (internal)"}
        </button>
        {showLearning && learning && (
          <div className="card-surface p-4 mt-2" data-testid="model-learning">
          <div className="font-mono text-xs uppercase tracking-widest text-slate-400 mb-2">Model learning</div>
          <div className="font-mono text-[11px] text-slate-300 mb-3">
            Proven benches from your isolated tenant scope are retrieved into the next prompt. Fail→fix pairs train a QLoRA pass only when the gate is green and the threshold is met.
          </div>
          <div className="grid grid-cols-2 md:grid-cols-4 gap-2 mb-3">
            {[
              ["experiences", learning.experiences],
              ["proven", learning.proven_benches],
              ["fail→fix", learning.failfix_pairs],
              ["+1 / −1", `${learning.rated_up || 0} / ${learning.rated_down || 0}`],
            ].map(([k, v]) => (
              <div key={k} className="border border-[#1E293B] p-2">
                <div className="font-mono text-[10px] text-slate-500 uppercase">{k}</div>
                <div className="font-mono text-lg text-emerald-400">{v ?? 0}</div>
              </div>
            ))}
          </div>
          <div className="font-mono text-[11px] text-slate-400" data-testid="finetune-note">
            QLoRA: {learning.finetune?.ready ? "ready" : "collecting"} — {learning.finetune?.note}
          </div>
          <div className="mt-2 flex flex-wrap gap-2">
            {(learning.loops || []).map((lp) => (
              <span
                key={lp.id}
                className={`font-mono text-[10px] px-2 py-1 border ${lp.live ? "border-emerald-500/40 text-emerald-400" : "border-slate-600 text-slate-500"}`}
                title={lp.detail}
              >
                {lp.live ? "live" : "offline"} · {lp.name}
              </span>
            ))}
          </div>
        </div>
        )}
      </div>

      {evidenceGenId && (
        <div className="card-surface border border-emerald-500/50 p-5 mb-6" data-testid="signoff-evidence-drawer">
          <div className="flex items-start justify-between mb-3">
            <div>
              <div className="font-mono text-xs uppercase tracking-widest text-emerald-400 flex items-center gap-1.5">
                <ShieldCheck size={14} /> Content-Addressed Sign-Off Evidence Record
              </div>
              {rec && (
                <div className="font-mono text-[11px] text-slate-400 mt-1">
                  record_id: <span className="text-slate-200">{rec.record_id?.slice(0, 20)}…</span> · decision: <span className="text-emerald-400">{evidence?.decision}</span> · tool_of_record: <span className="text-slate-200">{evidence?.tool_of_record ? "yes" : "no (Verilator internal)"}</span>
                </div>
              )}
              {evidence?.available === false && (
                <div className="font-mono text-xs text-amber-400 mt-1">{evidence.reason}</div>
              )}
            </div>
            <div className="flex items-center gap-2">
              {evidence?.available && (
                <button type="button" onClick={downloadEvidenceMd} className="btn-outline-neon text-xs inline-flex items-center gap-1">
                  <Download size={12} /> signoff_report.md
                </button>
              )}
              <button type="button" onClick={() => { setEvidenceGenId(null); setEvidence(null); }} className="text-slate-400 hover:text-slate-200">
                <X size={16} />
              </button>
            </div>
          </div>

          {ver && (
            <div className="flex flex-wrap gap-2 mb-4 font-mono text-[10px]">
              <span className={`px-2 py-0.5 border ${ver.record_id_matches ? "border-emerald-500/50 text-emerald-400" : "border-red-500/50 text-red-400"}`}>
                SHA-256 Digest: {ver.record_id_matches ? "VALID" : "TAMPERED"}
              </span>
              {rec?.signature?.signed_by && (
                <span className={`px-2 py-0.5 border ${ver.crypto_verified ? "border-emerald-500/50 text-emerald-400" : "border-amber-500/50 text-amber-400"}`}>
                  Ed25519 Signature: {ver.crypto_verified ? `VERIFIED (${rec.signature.signed_by})` : `UNSIGNED/LEGACY (${rec.signature.signed_by})`}
                </span>
              )}
            </div>
          )}

          {rec && (
            <>
              <div className="grid grid-cols-2 md:grid-cols-3 gap-2 mb-4">
                {(rec.gates || []).map((gt) => (
                  <div key={gt.id} className={`border p-2 font-mono text-[11px] ${gt.status === "pass" ? "border-emerald-500/40 text-emerald-400" : gt.status === "waived" ? "border-amber-500/40 text-amber-400" : "border-red-500/40 text-red-400"}`}>
                    <div>{gt.id}</div>
                    <div className="text-[10px] text-slate-400">{String(gt.status || "").toUpperCase()} · {gt.detail || "—"}</div>
                  </div>
                ))}
              </div>

              <div className="grid grid-cols-1 md:grid-cols-2 gap-4 pt-3 border-t border-[#1E293B]">
                <form onSubmit={addWaiver} className="space-y-2" data-testid="waiver-form">
                  <div className="font-mono text-[11px] uppercase text-slate-400">Record Owned Waiver</div>
                  <select value={waiverForm.gate} onChange={e => setWaiverForm({ ...waiverForm, gate: e.target.value })} className="w-full bg-[#0B0E14] border border-[#1E293B] px-2 py-1.5 text-xs font-mono">
                    <option value="">— Select gate to waive —</option>
                    {(rec.gates || []).filter(g => g.status !== "pass").map(g => (
                      <option key={g.id} value={g.id}>{g.id} ({g.status})</option>
                    ))}
                  </select>
                  <input placeholder="Technical justification" value={waiverForm.reason} onChange={e => setWaiverForm({ ...waiverForm, reason: e.target.value })} className="w-full bg-[#0B0E14] border border-[#1E293B] px-2 py-1.5 text-xs font-mono" />
                  <input type="date" value={waiverForm.expires} onChange={e => setWaiverForm({ ...waiverForm, expires: e.target.value })} className="w-full bg-[#0B0E14] border border-[#1E293B] px-2 py-1.5 text-xs font-mono" />
                  <button disabled={evidenceBusy} className="btn-outline-neon text-xs">Add Waiver</button>
                </form>

                <form onSubmit={signEvidence} className="space-y-2" data-testid="sign-evidence-form">
                  <div className="font-mono text-[11px] uppercase text-slate-400">Cryptographic Human Acceptance (Ed25519)</div>
                  <input placeholder="Acceptance scope / review note" value={signNote} onChange={e => setSignNote(e.target.value)} className="w-full bg-[#0B0E14] border border-[#1E293B] px-2 py-1.5 text-xs font-mono" />
                  <button disabled={evidenceBusy} className="btn-neon text-xs">Sign Record (Ed25519)</button>
                  {rec.signature?.signed_by && (
                    <div className="font-mono text-[10px] text-slate-400">
                      Signed by {rec.signature.signed_by} at {rec.signature.signed_at}
                    </div>
                  )}
                </form>
              </div>
            </>
          )}
        </div>
      )}

      <div className="grid grid-cols-12 gap-4">
        <div className="col-span-12 md:col-span-4 card-surface p-4">
          <div className="font-mono text-xs uppercase tracking-widest text-slate-400 mb-3">Projects</div>
          <div className="space-y-1 max-h-[500px] overflow-y-auto">
            {projects.map(p => (
              <button key={p.id} onClick={() => setSelected(p.id)} className={`w-full text-left p-2 font-mono text-xs ${selected === p.id ? 'bg-emerald-500/10 text-emerald-400 border-l-2 border-emerald-500' : 'text-slate-300 hover:bg-[#1A212D] border-l-2 border-transparent'}`} data-testid={`rp-${p.id}`}>
                <div>{p.name}</div>
                <div className="text-[10px] text-slate-500">{p.design_type} · {p.language}</div>
              </button>
            ))}
            {projects.length === 0 && <div className="font-mono text-[11px] text-slate-500 text-center py-4">No projects yet</div>}
          </div>
        </div>
        <div className="col-span-12 md:col-span-8 card-surface p-4">
          {signoff && selected && (
            <div className="mb-6" data-testid="signoff-board">
              <div className="flex items-center justify-between mb-2">
                <div className="font-mono text-xs uppercase tracking-widest text-slate-400">
                  Readiness {signoff.score ?? signoff.readiness_score ?? 0}/100
                </div>
                <button
                  type="button"
                  onClick={downloadSignoff}
                  className="btn-outline-neon text-xs inline-flex items-center gap-1"
                  data-testid="signoff-zip"
                >
                  <Download size={12} /> sign-off zip
                </button>
              </div>
              <div className="flex items-start gap-2 font-mono text-[10px] text-amber-400/90 mb-3">
                <ShieldAlert size={12} className="mt-0.5 shrink-0" />
                ChipSutra does not claim vendor sign-off (Questa/VCS/Xcelium UCIS).
              </div>
              <div className="grid grid-cols-2 md:grid-cols-3 gap-2 mb-3">
                {(signoff.tiles || []).map((t) => (
                  <div
                    key={t.name}
                    className={`border px-2 py-2 ${TILE_COLOR[t.status] || TILE_COLOR.missing}`}
                    data-testid={`signoff-tile-${t.name}`}
                  >
                    <div className="font-mono text-[10px] uppercase tracking-widest">{t.name}</div>
                    <div className="font-mono text-xs">{t.status}</div>
                    {t.detail && <div className="font-mono text-[10px] text-slate-500 mt-1">{t.detail}</div>}
                  </div>
                ))}
              </div>
              {(signoff.residual_risk || []).length > 0 && (
                <ul className="font-mono text-[10px] text-slate-500 space-y-0.5 mb-4">
                  {signoff.residual_risk.slice(0, 6).map((r) => (
                    <li key={r}>· {r}</li>
                  ))}
                </ul>
              )}
            </div>
          )}
          {trace && selected && (
            <div className="mb-6" data-testid="trace-matrix">
              <div className="font-mono text-xs uppercase tracking-widest text-slate-400 mb-2">
                Traceability {trace.coverage_pct ?? 0}% · {trace.counts?.covered || 0}/{trace.counts?.plan || 0} plan items
              </div>
              <div className="font-mono text-[10px] text-slate-500 mb-2">
                Sources: {["testplan", "tb", "sva", "covergroups"].filter((k) => trace.sources?.[k]).join(", ") || "none yet"}
                {trace.counts?.sva != null ? ` · SVA ${trace.counts.sva}` : ""}
                {trace.counts?.coverpoints != null ? ` · CG ${trace.counts.coverpoints}` : ""}
              </div>
              <div className="space-y-1 max-h-[240px] overflow-y-auto mb-3">
                {(trace.rows || []).slice(0, 24).map((r) => (
                  <div key={r.id} className="flex items-start justify-between gap-2 border border-[#1E293B] px-2 py-1" data-testid={`trace-row-${r.id}`}>
                    <div className="min-w-0">
                      <div className="font-mono text-[11px] text-slate-200 truncate">{r.id} · {r.title}</div>
                      <div className="font-mono text-[10px] text-slate-500 truncate">
                        {(r.hits || []).map((h) => h.id).join(", ") || "no TB / SVA / CG hit"}
                      </div>
                    </div>
                    <span className={`font-mono text-[10px] shrink-0 ${r.covered ? "text-emerald-400" : "text-amber-400"}`}>
                      {r.covered ? "covered" : "gap"}
                    </span>
                  </div>
                ))}
                {!(trace.rows || []).length && (
                  <div className="font-mono text-[10px] text-slate-500">Generate a testplan + TB to populate the matrix.</div>
                )}
              </div>
              {(trace.orphans || []).length > 0 && (
                <div className="font-mono text-[10px] text-slate-500 mb-4">
                  Orphan checkers: {trace.orphans.slice(0, 8).map((o) => o.id).join(", ")}
                </div>
              )}
            </div>
          )}
          <div className="font-mono text-xs uppercase tracking-widest text-slate-400 mb-3">Generation Artifacts</div>
          {!selected ? (
            <div className="font-mono text-xs text-slate-500 text-center py-16">Select a project on the left.</div>
          ) : gens.length === 0 ? (
            <div className="font-mono text-xs text-slate-500 text-center py-16">No artifacts for this project yet.</div>
          ) : (
            <div className="space-y-2 max-h-[600px] overflow-y-auto">
              {gens.map(g => (
                <div key={g.id} className="border border-[#1E293B] p-3 flex items-start gap-3" data-testid={`report-${g.id}`}>
                  <FileText size={16} className="text-emerald-400 mt-0.5" />
                  <div className="flex-1 min-w-0">
                    <div className="font-mono text-sm">{g.module}</div>
                    <div className="font-mono text-[10px] text-slate-500">{g.model} · {new Date(g.created_at).toLocaleString()} · {g.status}</div>
                    {g.output && <div className="font-mono text-[11px] text-slate-400 mt-1 line-clamp-2 whitespace-pre-wrap">{g.output.slice(0, 200)}...</div>}
                  </div>
                  <div className="flex items-center gap-1.5 shrink-0">
                    {g.module === "testbench" && (
                      <button type="button" onClick={() => openEvidence(g.id)} className="btn-outline-neon text-xs inline-flex items-center gap-1" data-testid={`report-evidence-${g.id}`}>
                        <ShieldCheck size={12} /> evidence
                      </button>
                    )}
                    {g.output && (
                      <button onClick={() => download(g)} className="btn-outline-neon text-xs inline-flex items-center gap-1" data-testid={`report-dl-${g.id}`}>
                        <Download size={12} /> download
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
