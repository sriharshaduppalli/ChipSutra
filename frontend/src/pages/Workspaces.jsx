import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { Plus, Users, Activity, X, Crown, Cpu, Building2, KeyRound, ShieldCheck, Copy } from "lucide-react";
import { toast } from "sonner";
import { Link } from "react-router-dom";

export default function Workspaces() {
  const [tab, setTab] = useState("workspaces"); // workspaces | orgs | keys

  // Workspaces state
  const [items, setItems] = useState([]);
  const [creating, setCreating] = useState(false);
  const [form, setForm] = useState({ name: "", description: "" });
  const [selected, setSelected] = useState(null);
  const [detail, setDetail] = useState(null);
  const [activity, setActivity] = useState([]);
  const [projects, setProjects] = useState([]);
  const [inviteEmail, setInviteEmail] = useState("");
  const [inviteRole, setInviteRole] = useState("member");

  // Orgs state
  const [orgs, setOrgs] = useState([]);
  const [creatingOrg, setCreatingOrg] = useState(false);
  const [orgName, setOrgName] = useState("");
  const [selectedOrgId, setSelectedOrgId] = useState(null);
  const [orgDetail, setOrgDetail] = useState(null);
  const [orgProjects, setOrgProjects] = useState([]);
  const [orgAudit, setOrgAudit] = useState(null);
  const [orgInviteEmail, setOrgInviteEmail] = useState("");
  const [orgInviteRole, setOrgInviteRole] = useState("member");

  // API Keys state
  const [keys, setKeys] = useState([]);
  const [creatingKey, setCreatingKey] = useState(false);
  const [newKeyRaw, setNewKeyRaw] = useState("");
  const [keyForm, setKeyForm] = useState({
    name: "",
    scopes: ["read", "ci", "simulate"],
    org_id: "",
    expires_days: 90,
  });

  const load = async () => {
    const { data } = await api.get("/workspaces");
    setItems(data);
  };

  const loadOrgs = async () => {
    try {
      const { data } = await api.get("/orgs");
      setOrgs(data || []);
    } catch {
      setOrgs([]);
    }
  };

  const loadKeys = async () => {
    try {
      const { data } = await api.get("/api-keys");
      setKeys(Array.isArray(data) ? data : data?.items || []);
    } catch {
      setKeys([]);
    }
  };

  useEffect(() => {
    load();
    loadOrgs();
    loadKeys();
  }, []);

  const loadDetail = async (wid) => {
    setSelected(wid);
    const [d, a, p] = await Promise.all([
      api.get(`/workspaces/${wid}`),
      api.get(`/workspaces/${wid}/activity`),
      api.get(`/workspaces/${wid}/projects`),
    ]);
    setDetail(d.data);
    setActivity(a.data);
    setProjects(p.data);
  };

  const loadOrgDetail = async (oid) => {
    setSelectedOrgId(oid);
    try {
      const [d, p, aud] = await Promise.all([
        api.get(`/orgs/${oid}`),
        api.get(`/orgs/${oid}/projects`).catch(() => ({ data: [] })),
        api.get(`/orgs/${oid}/audit-logs`).catch(() => ({ data: null })),
      ]);
      setOrgDetail(d.data);
      setOrgProjects(p.data || []);
      setOrgAudit(aud.data);
    } catch {
      toast.error("Failed to load organisation");
    }
  };

  const create = async (e) => {
    e.preventDefault();
    if (!form.name.trim()) return;
    try {
      await api.post("/workspaces", form);
      toast.success("Workspace created");
      setCreating(false);
      setForm({ name: "", description: "" });
      load();
    } catch {
      toast.error("Failed");
    }
  };

  const createOrg = async (e) => {
    e.preventDefault();
    if (!orgName.trim()) return;
    try {
      const { data } = await api.post("/orgs", { name: orgName, plan: "free" });
      toast.success("Organisation created");
      setCreatingOrg(false);
      setOrgName("");
      await loadOrgs();
      if (data?.id) loadOrgDetail(data.id);
    } catch (err) {
      toast.error(err.response?.data?.detail || "Could not create organisation");
    }
  };

  const invite = async (e) => {
    e.preventDefault();
    if (!inviteEmail.trim()) return;
    try {
      await api.post(`/workspaces/${selected}/members`, { email: inviteEmail, role: inviteRole });
      toast.success("Member invited");
      setInviteEmail("");
      loadDetail(selected);
      load();
    } catch (err) {
      toast.error(err.response?.data?.detail || "Failed");
    }
  };

  const inviteOrgMember = async (e) => {
    e.preventDefault();
    if (!orgInviteEmail.trim() || !selectedOrgId) return;
    try {
      await api.post(`/orgs/${selectedOrgId}/members`, {
        email: orgInviteEmail,
        role: orgInviteRole,
      });
      toast.success(`Member added (${orgInviteRole})`);
      setOrgInviteEmail("");
      loadOrgDetail(selectedOrgId);
      loadOrgs();
    } catch (err) {
      toast.error(err.response?.data?.detail || "Invite failed");
    }
  };

  const toggleOrgLearning = async (nextVal) => {
    if (!selectedOrgId) return;
    try {
      await api.patch(`/orgs/${selectedOrgId}/policy`, { allow_model_learning: nextVal });
      toast.success(nextVal ? "Intra-org exemplar memory enabled" : "Model learning disabled (zero retention)");
      loadOrgDetail(selectedOrgId);
    } catch (err) {
      toast.error(err.response?.data?.detail || "Failed to update policy");
    }
  };

  const removeMember = async (uid) => {
    try {
      await api.delete(`/workspaces/${selected}/members/${uid}`);
      toast.success("Removed");
      loadDetail(selected);
    } catch {
      toast.error("Failed");
    }
  };

  const toggleScope = (sc) => {
    setKeyForm((prev) => ({
      ...prev,
      scopes: prev.scopes.includes(sc) ? prev.scopes.filter((x) => x !== sc) : [...prev.scopes, sc],
    }));
  };

  const mintKey = async (e) => {
    e.preventDefault();
    if (!keyForm.name.trim()) return;
    try {
      const { data } = await api.post("/api-keys", {
        name: keyForm.name,
        scopes: keyForm.scopes,
        org_id: keyForm.org_id || null,
        expires_days: Number(keyForm.expires_days) || 90,
      });
      setNewKeyRaw(data.api_key || "");
      setCreatingKey(false);
      setKeyForm({ name: "", scopes: ["read", "ci", "simulate"], org_id: "", expires_days: 90 });
      toast.success("API key minted — copy it now (shown once)");
      loadKeys();
    } catch (err) {
      toast.error(err.response?.data?.detail || "Failed to create API key");
    }
  };

  const revokeKey = async (kid) => {
    try {
      await api.delete(`/api-keys/${kid}`);
      toast.success("API key revoked");
      loadKeys();
    } catch {
      toast.error("Could not revoke API key");
    }
  };

  return (
    <div className="p-8" data-testid="workspaces-page">
      <div className="flex flex-wrap items-center justify-between gap-4 mb-6">
        <div>
          <div className="pin-badge mb-2 inline-block">TEAM & GOVERNANCE</div>
          <h1 className="font-display text-3xl font-bold">Workspaces & Organisations</h1>
          <p className="font-mono text-xs text-slate-400 mt-1">Manage project teams, tenant-isolated organisations, RBAC, and scoped CI/CD API keys.</p>
        </div>
        <div className="flex gap-2">
          {tab === "workspaces" && (
            <button onClick={() => setCreating(true)} className="btn-neon inline-flex items-center gap-2" data-testid="new-ws-btn">
              <Plus size={16} /> New Workspace
            </button>
          )}
          {tab === "orgs" && (
            <button onClick={() => setCreatingOrg(true)} className="btn-neon inline-flex items-center gap-2" data-testid="new-org-btn">
              <Plus size={16} /> New Organisation
            </button>
          )}
          {tab === "keys" && (
            <button onClick={() => setCreatingKey(true)} className="btn-neon inline-flex items-center gap-2" data-testid="new-key-btn">
              <Plus size={16} /> Mint API Key
            </button>
          )}
        </div>
      </div>

      <div className="flex gap-2 border-b border-[#1E293B] mb-6">
        {[
          { id: "workspaces", label: `Workspaces (${items.length})`, icon: Users },
          { id: "orgs", label: `Organisations (${orgs.length})`, icon: Building2 },
          { id: "keys", label: `CI API Keys (${keys.filter((k) => !k.revoked_at).length})`, icon: KeyRound },
        ].map((t) => {
          const Icon = t.icon;
          return (
            <button
              key={t.id}
              type="button"
              onClick={() => setTab(t.id)}
              className={`px-4 py-2 font-mono text-xs inline-flex items-center gap-2 border-b-2 ${
                tab === t.id ? "border-emerald-500 text-emerald-400" : "border-transparent text-slate-400 hover:text-slate-200"
              }`}
              data-testid={`tab-${t.id}`}
            >
              <Icon size={13} /> {t.label}
            </button>
          );
        })}
      </div>

      {tab === "workspaces" && (
        <>
          {creating && (
            <form onSubmit={create} className="card-surface p-6 mb-6 space-y-3" data-testid="new-ws-form">
              <input required placeholder="workspace name" value={form.name} onChange={e => setForm({ ...form, name: e.target.value })} className="w-full bg-[#0B0E14] border border-[#1E293B] px-3 py-2.5 text-sm font-mono focus:outline-none focus:border-emerald-500" data-testid="nw-name" />
              <input placeholder="description (optional)" value={form.description} onChange={e => setForm({ ...form, description: e.target.value })} className="w-full bg-[#0B0E14] border border-[#1E293B] px-3 py-2.5 text-sm font-mono focus:outline-none focus:border-emerald-500" data-testid="nw-desc" />
              <div className="flex gap-2">
                <button className="btn-neon" data-testid="nw-submit">Create</button>
                <button type="button" onClick={() => setCreating(false)} className="btn-outline-neon" data-testid="nw-cancel">Cancel</button>
              </div>
            </form>
          )}

          <div className="grid grid-cols-12 gap-4">
            <div className="col-span-12 md:col-span-4 space-y-2">
              {items.length === 0 ? (
                <div className="card-surface p-8 text-center">
                  <Users size={32} className="mx-auto mb-3 text-slate-600" />
                  <div className="font-display text-lg mb-1">No workspaces</div>
                  <div className="font-mono text-xs text-slate-400">Create one to invite teammates.</div>
                </div>
              ) : items.map(w => (
                <button key={w.id} onClick={() => loadDetail(w.id)} className={`w-full text-left card-surface p-4 ${selected === w.id ? 'border-emerald-500/60' : ''}`} data-testid={`ws-${w.id}`}>
                  <div className="flex items-center justify-between mb-1">
                    <div className="font-display text-base font-medium">{w.name}</div>
                    {w.is_owner && <Crown size={12} className="text-amber-400" />}
                  </div>
                  <div className="font-mono text-[10px] text-slate-400">{w.project_count || 0} projects · {(w.members?.length || 0) + 1} people</div>
                </button>
              ))}
            </div>

            <div className="col-span-12 md:col-span-8 card-surface p-6">
              {!detail ? (
                <div className="font-mono text-xs text-slate-500 text-center py-16">Select a workspace to view members and activity.</div>
              ) : (
                <>
                  <div className="flex items-start justify-between mb-6">
                    <div>
                      <div className="pin-badge mb-2 inline-block">{detail.current_role?.toUpperCase()}</div>
                      <h2 className="font-display text-2xl font-bold">{detail.name}</h2>
                      <div className="font-mono text-xs text-slate-400">{detail.description || "—"}</div>
                    </div>
                    <div className="flex items-center gap-2">
                      <div className="pin-badge">Seat: {(detail.members?.length || 0) + 1} / {detail.seat_limit}</div>
                      {detail.current_role === "owner" && (
                        <button onClick={async () => {
                          if (!window.confirm(`Delete workspace "${detail.name}"? Projects will be unlinked (not deleted).`)) return;
                          try {
                            await api.delete(`/workspaces/${detail.id}`);
                            toast.success("Workspace deleted");
                            setDetail(null); setSelected(null); load();
                          } catch { toast.error("Failed"); }
                        }} className="text-red-400 hover:text-red-300 border border-red-500/30 hover:border-red-500/60 px-2 py-1 text-[10px] font-mono uppercase tracking-widest" data-testid="ws-delete">
                          Delete
                        </button>
                      )}
                    </div>
                  </div>

                  {(detail.current_role === "owner" || detail.current_role === "admin") && (
                    <form onSubmit={invite} className="flex gap-2 mb-6" data-testid="ws-invite-form">
                      <input type="email" required placeholder="member@email.com" value={inviteEmail} onChange={e => setInviteEmail(e.target.value)} className="flex-1 bg-[#0B0E14] border border-[#1E293B] px-3 py-2 text-xs font-mono focus:outline-none focus:border-emerald-500" data-testid="ws-invite-email" />
                      <select value={inviteRole} onChange={e => setInviteRole(e.target.value)} className="bg-[#0B0E14] border border-[#1E293B] px-2 text-xs font-mono" data-testid="ws-invite-role">
                        <option value="admin">admin</option>
                        <option value="member">member</option>
                      </select>
                      <button className="btn-neon text-xs" data-testid="ws-invite-submit">Invite</button>
                    </form>
                  )}

                  <div className="mb-6">
                    <div className="font-mono text-xs uppercase tracking-widest text-slate-400 mb-2">Members ({(detail.members?.length || 0) + 1})</div>
                    <div className="space-y-1">
                      <div className="flex items-center gap-2 p-2 border border-[#1E293B]">
                        <Crown size={12} className="text-amber-400" />
                        <div className="font-mono text-xs flex-1">{detail.owner_email}</div>
                        <span className="pin-badge">owner</span>
                      </div>
                      {(detail.members || []).map(m => (
                        <div key={m.user_id} className="flex items-center gap-2 p-2 border border-[#1E293B]" data-testid={`ws-member-${m.user_id}`}>
                          <div className="w-5 h-5 bg-emerald-500/20 border border-emerald-500/40 flex items-center justify-center font-mono text-[10px] text-emerald-400">{(m.name || m.email)[0]?.toUpperCase()}</div>
                          <div className="font-mono text-xs flex-1">{m.name || m.email}</div>
                          <span className="pin-badge">{m.role}</span>
                          {(detail.current_role === "owner" || detail.current_role === "admin") && (
                            <button onClick={() => removeMember(m.user_id)} className="text-slate-500 hover:text-red-400" data-testid={`ws-rm-${m.user_id}`}><X size={12} /></button>
                          )}
                        </div>
                      ))}
                    </div>
                  </div>

                  <div className="mb-6">
                    <div className="font-mono text-xs uppercase tracking-widest text-slate-400 mb-2">Projects ({projects.length})</div>
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                      {projects.map(p => (
                        <Link to={`/app/projects/${p.id}`} key={p.id} className="border border-[#1E293B] hover:border-emerald-500/40 p-3" data-testid={`ws-proj-${p.id}`}>
                          <div className="flex items-center gap-2 mb-1">
                            <Cpu size={12} className="text-emerald-400" />
                            <div className="font-mono text-xs">{p.name}</div>
                          </div>
                          <div className="font-mono text-[10px] text-slate-500">{p.design_type} · {p.language}</div>
                        </Link>
                      ))}
                      {projects.length === 0 && <div className="col-span-2 font-mono text-[11px] text-slate-500 text-center py-4">No projects. Create one and assign it to this workspace.</div>}
                    </div>
                  </div>

                  <div>
                    <div className="font-mono text-xs uppercase tracking-widest text-slate-400 mb-2 flex items-center gap-1"><Activity size={12} /> Activity Log</div>
                    <div className="max-h-[300px] overflow-y-auto space-y-1">
                      {activity.map(a => (
                        <div key={a.id} className="border-l-2 border-emerald-500/40 pl-3 py-1 font-mono text-[11px]" data-testid={`activity-${a.id}`}>
                          <span className="text-emerald-400">{a.actor_name}</span> <span className="text-slate-400">{a.action}</span> <span className="text-slate-300">{a.target_name}</span>
                          <div className="text-[9px] text-slate-500">{new Date(a.created_at).toLocaleString()}</div>
                        </div>
                      ))}
                      {activity.length === 0 && <div className="font-mono text-[10px] text-slate-500 text-center py-4">No activity yet.</div>}
                    </div>
                  </div>
                </>
              )}
            </div>
          </div>
        </>
      )}

      {tab === "orgs" && (
        <>
          {creatingOrg && (
            <form onSubmit={createOrg} className="card-surface p-6 mb-6 space-y-3" data-testid="new-org-form">
              <div className="font-mono text-xs uppercase tracking-widest text-slate-400">New Tenant-Isolated Organisation (Free Plan)</div>
              <input required placeholder="organisation name (e.g. Acme Silicon)" value={orgName} onChange={e => setOrgName(e.target.value)} className="w-full bg-[#0B0E14] border border-[#1E293B] px-3 py-2.5 text-sm font-mono focus:outline-none focus:border-emerald-500" data-testid="new-org-name" />
              <div className="flex gap-2">
                <button className="btn-neon" data-testid="new-org-submit">Create Organisation</button>
                <button type="button" onClick={() => setCreatingOrg(false)} className="btn-outline-neon">Cancel</button>
              </div>
            </form>
          )}

          <div className="grid grid-cols-12 gap-4">
            <div className="col-span-12 md:col-span-4 space-y-2">
              {orgs.length === 0 ? (
                <div className="card-surface p-8 text-center">
                  <Building2 size={32} className="mx-auto mb-3 text-slate-600" />
                  <div className="font-display text-lg mb-1">No organisations</div>
                  <div className="font-mono text-xs text-slate-400">Create an organisation for tenant-isolated exemplar memory, signoff_lead RBAC, and tamper-evident audit logs.</div>
                </div>
              ) : orgs.map((o) => (
                <button key={o.id} onClick={() => loadOrgDetail(o.id)} className={`w-full text-left card-surface p-4 ${selectedOrgId === o.id ? "border-emerald-500/60" : ""}`} data-testid={`org-${o.id}`}>
                  <div className="flex items-center justify-between mb-1">
                    <div className="font-display text-base font-medium">{o.name}</div>
                    <span className="pin-badge uppercase">{o.plan}</span>
                  </div>
                  <div className="font-mono text-[10px] text-slate-400">role: {o.current_role} · seats: {o.seats?.used ?? 1}/{o.seats?.limit ?? "∞"}</div>
                </button>
              ))}
            </div>

            <div className="col-span-12 md:col-span-8 card-surface p-6">
              {!orgDetail ? (
                <div className="font-mono text-xs text-slate-500 text-center py-16">Select an organisation to inspect RBAC, data policy, and audit chain.</div>
              ) : (
                <div className="space-y-6">
                  <div className="flex items-start justify-between">
                    <div>
                      <div className="flex gap-2 mb-2">
                        <span className="pin-badge uppercase">{orgDetail.plan}</span>
                        <span className="pin-badge uppercase text-emerald-400">{orgDetail.current_role}</span>
                      </div>
                      <h2 className="font-display text-2xl font-bold">{orgDetail.name}</h2>
                      <div className="font-mono text-[11px] text-slate-400">slug: {orgDetail.slug} · seats: {orgDetail.seats?.used ?? 1}/{orgDetail.seats?.limit ?? "∞"}</div>
                    </div>
                  </div>

                  <div className="border border-[#1E293B] p-4 flex items-center justify-between gap-4">
                    <div>
                      <div className="font-mono text-xs text-slate-200">Intra-Org Exemplar Memory Policy</div>
                      <div className="font-mono text-[11px] text-slate-400">
                        Cross-tenant sharing is always blocked. Toggle whether proven benches inside this org can retrieve into future prompts for members of this org.
                      </div>
                    </div>
                    <button
                      type="button"
                      disabled={!["admin", "owner"].includes(orgDetail.current_role)}
                      onClick={() => toggleOrgLearning(!orgDetail.allow_model_learning)}
                      className={`px-3 py-1.5 font-mono text-xs border ${orgDetail.allow_model_learning ? "border-emerald-500/60 text-emerald-400" : "border-amber-500/60 text-amber-400"}`}
                      data-testid="org-learning-toggle"
                    >
                      {orgDetail.allow_model_learning ? "Intra-Org Enabled" : "Zero-Retention"}
                    </button>
                  </div>

                  {["admin", "owner"].includes(orgDetail.current_role) && (
                    <form onSubmit={inviteOrgMember} className="flex gap-2" data-testid="org-invite-form">
                      <input type="email" required placeholder="engineer@company.com" value={orgInviteEmail} onChange={e => setOrgInviteEmail(e.target.value)} className="flex-1 bg-[#0B0E14] border border-[#1E293B] px-3 py-2 text-xs font-mono focus:outline-none focus:border-emerald-500" />
                      <select value={orgInviteRole} onChange={e => setOrgInviteRole(e.target.value)} className="bg-[#0B0E14] border border-[#1E293B] px-2 text-xs font-mono">
                        <option value="viewer">viewer</option>
                        <option value="member">member</option>
                        <option value="signoff_lead">signoff_lead</option>
                        <option value="admin">admin</option>
                      </select>
                      <button className="btn-neon text-xs">Invite</button>
                    </form>
                  )}

                  <div>
                    <div className="font-mono text-xs uppercase tracking-widest text-slate-400 mb-2">Members ({(orgDetail.members || []).length})</div>
                    <div className="space-y-1">
                      {(orgDetail.members || []).map((m) => (
                        <div key={m.user_id} className="flex items-center justify-between p-2 border border-[#1E293B] font-mono text-xs">
                          <span>{m.email || m.user_id}</span>
                          <span className="pin-badge">{m.role}</span>
                        </div>
                      ))}
                    </div>
                  </div>

                  <div>
                    <div className="font-mono text-xs uppercase tracking-widest text-slate-400 mb-2">Org Projects ({orgProjects.length})</div>
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                      {orgProjects.map((p) => (
                        <Link to={`/app/projects/${p.id}`} key={p.id} className="border border-[#1E293B] hover:border-emerald-500/40 p-3">
                          <div className="font-mono text-xs text-emerald-400">{p.name}</div>
                          <div className="font-mono text-[10px] text-slate-500">{p.design_type} · {p.language}</div>
                        </Link>
                      ))}
                      {orgProjects.length === 0 && <div className="col-span-2 font-mono text-[11px] text-slate-500">Assign a project to this org from Projects → New Project.</div>}
                    </div>
                  </div>

                  {orgAudit && (
                    <div>
                      <div className="flex items-center justify-between mb-2">
                        <div className="font-mono text-xs uppercase tracking-widest text-slate-400 flex items-center gap-1">
                          <ShieldCheck size={13} className="text-emerald-400" /> Tamper-Evident Audit Chain
                        </div>
                        <span className={`font-mono text-[10px] px-2 py-0.5 border ${orgAudit.integrity?.ok ? "border-emerald-500/50 text-emerald-400" : "border-red-500/50 text-red-400"}`}>
                          {orgAudit.integrity?.ok ? `CHAIN VERIFIED (${orgAudit.integrity?.checked || 0})` : "CHAIN TAMPERED"}
                        </span>
                      </div>
                      <div className="max-h-[220px] overflow-y-auto space-y-1">
                        {(orgAudit.items || []).map((ev) => (
                          <div key={ev.id} className="border border-[#1E293B] px-3 py-1.5 font-mono text-[11px]">
                            <div className="flex justify-between">
                              <span className="text-emerald-400">{ev.action}</span>
                              <span className="text-[10px] text-slate-500">{ev.entry_hash?.slice(0, 12)}…</span>
                            </div>
                            <div className="text-[10px] text-slate-400">{ev.actor_email || ev.actor_id} · {ev.target_type}:{ev.target_id} · {ev.created_at}</div>
                          </div>
                        ))}
                        {!(orgAudit.items || []).length && <div className="font-mono text-[10px] text-slate-500">No audit events recorded yet.</div>}
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>
        </>
      )}

      {tab === "keys" && (
        <div className="space-y-4">
          {newKeyRaw && (
            <div className="card-surface border border-emerald-500/60 p-4" data-testid="minted-api-key-banner">
              <div className="font-mono text-xs text-emerald-400 mb-1">Copy your new CI/CD API key now — ChipSutra stores only its SHA-256 hash:</div>
              <div className="flex items-center gap-2 bg-[#0B0E14] border border-[#1E293B] p-2 font-mono text-xs break-all">
                <span className="flex-1">{newKeyRaw}</span>
                <button
                  type="button"
                  onClick={() => {
                    navigator.clipboard.writeText(newKeyRaw);
                    toast.success("Copied API key");
                  }}
                  className="btn-outline-neon text-xs inline-flex items-center gap-1"
                >
                  <Copy size={12} /> Copy
                </button>
              </div>
            </div>
          )}

          {creatingKey && (
            <form onSubmit={mintKey} className="card-surface p-6 space-y-4" data-testid="new-key-form">
              <div className="font-mono text-xs uppercase tracking-widest text-slate-400">Mint Scoped CI/CD API Key</div>
              <input required placeholder="key label (e.g. GitHub Actions PR Gate)" value={keyForm.name} onChange={e => setKeyForm({ ...keyForm, name: e.target.value })} className="w-full bg-[#0B0E14] border border-[#1E293B] px-3 py-2 text-sm font-mono focus:outline-none focus:border-emerald-500" data-testid="nk-name" />
              <div className="flex flex-wrap gap-2">
                {["read", "ci", "simulate", "generate", "signoff"].map((sc) => (
                  <button
                    key={sc}
                    type="button"
                    onClick={() => toggleScope(sc)}
                    className={`px-2.5 py-1 font-mono text-xs border ${keyForm.scopes.includes(sc) ? "border-emerald-500 text-emerald-400 bg-emerald-500/10" : "border-[#1E293B] text-slate-400"}`}
                  >
                    {sc}
                  </button>
                ))}
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <select value={keyForm.org_id} onChange={e => setKeyForm({ ...keyForm, org_id: e.target.value })} className="bg-[#0B0E14] border border-[#1E293B] px-3 py-2 text-xs font-mono">
                  <option value="">Personal scope (no org pin)</option>
                  {orgs.map((o) => <option key={o.id} value={o.id}>Pin to org: {o.name}</option>)}
                </select>
                <input type="number" min={1} max={365} value={keyForm.expires_days} onChange={e => setKeyForm({ ...keyForm, expires_days: e.target.value })} className="bg-[#0B0E14] border border-[#1E293B] px-3 py-2 text-xs font-mono" placeholder="Expires (days)" />
              </div>
              <div className="flex gap-2">
                <button className="btn-neon" data-testid="nk-submit">Create Key</button>
                <button type="button" onClick={() => setCreatingKey(false)} className="btn-outline-neon">Cancel</button>
              </div>
            </form>
          )}

          <div className="card-surface p-6">
            <div className="font-mono text-xs uppercase tracking-widest text-slate-400 mb-3">Issued API Keys</div>
            <div className="space-y-2">
              {keys.map((k) => (
                <div key={k.id} className="border border-[#1E293B] p-3 flex items-center justify-between gap-3 font-mono text-xs" data-testid={`api-key-${k.id}`}>
                  <div>
                    <div className="text-slate-200">{k.name} <span className="text-emerald-400">({k.key_prefix}…)</span></div>
                    <div className="text-[10px] text-slate-500">
                      scopes: {(k.scopes || []).join(", ")} · expires: {k.expires_at?.slice(0, 10)}
                      {k.last_used_at ? ` · last used: ${k.last_used_at.slice(0, 19)}` : ""}
                    </div>
                  </div>
                  {k.revoked || k.revoked_at ? (
                    <span className="pin-badge text-red-400">revoked</span>
                  ) : (
                    <button type="button" onClick={() => revokeKey(k.id)} className="text-red-400 hover:text-red-300 border border-red-500/30 px-2 py-1 text-[10px] uppercase">
                      Revoke
                    </button>
                  )}
                </div>
              ))}
              {keys.length === 0 && <div className="font-mono text-xs text-slate-500 text-center py-8">No CI API keys minted yet.</div>}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
