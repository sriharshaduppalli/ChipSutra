import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "@/lib/api";
import { Cpu, Copy, Check, FolderPlus, ShieldCheck, Search, FileCode2 } from "lucide-react";
import { toast } from "sonner";

export default function Templates() {
  const [templates, setTemplates] = useState([]);
  const [copied, setCopied] = useState(null);
  const [creating, setCreating] = useState(null);
  const [category, setCategory] = useState("All");
  const [query, setQuery] = useState("");
  const nav = useNavigate();

  useEffect(() => {
    api.get("/templates").then((r) => setTemplates(r.data || []));
  }, []);

  const copy = (t) => {
    navigator.clipboard.writeText(t.prompt_seed);
    setCopied(t.id);
    toast.success("Prompt copied — paste it in a project's Generate panel");
    setTimeout(() => setCopied(null), 1500);
  };

  const instantiate = async (t) => {
    setCreating(t.id);
    try {
      const r = await api.post(`/templates/${t.id}/instantiate`, {});
      const pid = r.data?.project?.id;
      const count = r.data?.files?.length ?? 0;
      toast.success(`Created "${r.data?.project?.name || t.name}" with ${count} starter file${count === 1 ? "" : "s"}`);
      if (pid) nav(`/app/projects/${pid}`);
    } catch (e) {
      toast.error(e.response?.data?.detail || "Could not create project from template");
    } finally {
      setCreating(null);
    }
  };

  const categories = useMemo(() => {
    const seen = [];
    for (const t of templates) {
      if (t.category && !seen.includes(t.category)) seen.push(t.category);
    }
    return ["All", ...seen];
  }, [templates]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return templates.filter((t) => {
      if (category !== "All" && t.category !== category) return false;
      if (!q) return true;
      const hay = [t.name, t.description, t.category, ...(t.tags || []), ...(t.starter_filenames || [])]
        .join(" ")
        .toLowerCase();
      return hay.includes(q);
    });
  }, [templates, category, query]);

  const byCat = useMemo(() => {
    return filtered.reduce((acc, t) => {
      acc[t.category] = acc[t.category] || [];
      acc[t.category].push(t);
      return acc;
    }, {});
  }, [filtered]);

  const verifiedCount = templates.filter((t) => t.tier === "verified").length;

  return (
    <div className="p-8" data-testid="templates-page">
      <div className="flex flex-wrap items-end justify-between gap-4 mb-6">
        <div>
          <div className="pin-badge mb-2 inline-block">GALLERY</div>
          <h1 className="font-display text-3xl font-bold">IP & Chiplet Templates</h1>
          <p className="font-mono text-xs text-slate-400 mt-1">
            {verifiedCount} verified starter pack{verifiedCount === 1 ? "" : "s"} with real RTL/TB or MAS specs (one-click project setup), plus chiplet verification prompt seeds.
          </p>
        </div>
        <div className="relative w-full sm:w-64">
          <Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-500" />
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Filter templates..."
            className="w-full pl-9 pr-3 py-2 bg-[#0B0E14] border border-[#1E293B] text-xs font-mono text-slate-100 placeholder:text-slate-500 focus:outline-none focus:border-emerald-500/60"
            data-testid="templates-search"
          />
        </div>
      </div>

      <div className="flex flex-wrap gap-2 mb-6" data-testid="templates-filters">
        {categories.map((cat) => (
          <button
            key={cat}
            type="button"
            onClick={() => setCategory(cat)}
            className={`font-mono text-[11px] px-3 py-1.5 border transition ${
              category === cat
                ? "border-emerald-500 bg-emerald-500/10 text-emerald-400"
                : "border-[#1E293B] text-slate-400 hover:border-slate-500 hover:text-slate-200"
            }`}
            data-testid={`templates-filter-${cat.toLowerCase().replace(/\s+/g, "-")}`}
          >
            {cat}
          </button>
        ))}
      </div>

      {Object.entries(byCat).map(([cat, list]) => (
        <div key={cat} className="mb-8">
          <div className="flex items-center gap-3 mb-3">
            <div className="pin-badge border-emerald-500/40 text-emerald-400">{cat}</div>
            <div className="divider-glow flex-1"></div>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
            {list.map((t) => {
              const isVerified = t.tier === "verified" && t.has_starter;
              return (
                <div
                  key={t.id}
                  className="card-surface neon-border p-5 flex flex-col"
                  data-testid={`template-${t.id}`}
                >
                  <div className="flex items-center justify-between gap-2 mb-3">
                    <div className="flex items-center gap-2">
                      <Cpu size={16} className={isVerified ? "text-emerald-400" : "text-slate-500"} />
                      {isVerified ? (
                        <span
                          className="inline-flex items-center gap-1 font-mono text-[10px] px-2 py-0.5 border border-emerald-500/40 bg-emerald-500/10 text-emerald-400"
                          data-testid={`template-tier-${t.id}`}
                        >
                          <ShieldCheck size={10} /> verified
                        </span>
                      ) : (
                        <span
                          className="font-mono text-[10px] px-2 py-0.5 border border-slate-700 text-slate-400"
                          data-testid={`template-tier-${t.id}`}
                        >
                          prompt only
                        </span>
                      )}
                    </div>
                    <button
                      type="button"
                      onClick={() => copy(t)}
                      className="text-xs font-mono text-slate-300 hover:text-emerald-400 hover:underline inline-flex items-center gap-1"
                      data-testid={`template-copy-${t.id}`}
                    >
                      {copied === t.id ? <><Check size={12} /> copied</> : <><Copy size={12} /> copy prompt</>}
                    </button>
                  </div>

                  <div className="font-display text-lg font-medium mb-2">{t.name}</div>
                  <div className="font-mono text-[11px] text-slate-400 leading-relaxed mb-3 min-h-[3.5rem]">
                    {t.description}
                  </div>

                  <div className="flex flex-wrap gap-1 mb-3">
                    {(t.tags || []).map((tg) => (
                      <span key={tg} className="pin-badge text-[9px]">{tg}</span>
                    ))}
                  </div>

                  {isVerified && (t.starter_filenames || []).length > 0 && (
                    <div className="flex items-start gap-1.5 font-mono text-[10px] text-slate-500 mb-3">
                      <FileCode2 size={12} className="mt-0.5 shrink-0 text-emerald-500/70" />
                      <span className="break-all">{t.starter_filenames.join(" · ")}</span>
                    </div>
                  )}

                  <div className="border-t border-[#1E293B] pt-3 mt-auto flex items-end justify-between gap-2">
                    <div>
                      <div className="font-mono text-[10px] text-slate-500 mb-1">Recommended modules</div>
                      <div className="flex flex-wrap gap-1">
                        {(t.modules || []).map((m) => (
                          <span key={m} className="pin-badge text-[9px] text-emerald-400 border-emerald-500/40">{m}</span>
                        ))}
                      </div>
                    </div>
                    {isVerified && (
                      <button
                        type="button"
                        disabled={creating === t.id}
                        onClick={() => instantiate(t)}
                        className="btn-outline-neon text-[11px] py-1.5 px-2.5 inline-flex items-center gap-1 shrink-0"
                        data-testid={`template-use-${t.id}`}
                      >
                        <FolderPlus size={12} />
                        {creating === t.id ? "Creating..." : "Create project"}
                      </button>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      ))}

      {filtered.length === 0 && (
        <div className="card-surface p-8 text-center font-mono text-xs text-slate-500">
          No templates match your filter.
        </div>
      )}

      <div className="mt-8 card-surface p-6 text-center">
        <div className="font-mono text-xs text-slate-400 mb-2">Missing a template you need?</div>
        <Link to="/#contact" className="btn-outline-neon inline-block" data-testid="templates-request">
          Request a template →
        </Link>
      </div>
    </div>
  );
}
