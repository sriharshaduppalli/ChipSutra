import { useCallback, useEffect, useState } from "react";
import { Navigate } from "react-router-dom";
import {
  ResponsiveContainer,
  LineChart,
  Line,
  BarChart,
  Bar,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  Legend,
} from "recharts";
import { Activity, AlertTriangle, CheckCircle2, RefreshCw, ShieldAlert } from "lucide-react";
import { api } from "@/lib/api";
import { useAuth } from "@/context/AuthContext";

const STATUS_BADGE = {
  healthy: "border-emerald-500/40 bg-emerald-500/10 text-emerald-400",
  degraded: "border-amber-500/40 bg-amber-500/10 text-amber-400",
  regression: "border-red-500/40 bg-red-500/10 text-red-400",
  insufficient_data: "border-slate-600 bg-slate-800/40 text-slate-400",
};

const SCORE_COLOR = {
  healthy: "text-emerald-400",
  degraded: "text-amber-400",
  regression: "text-red-400",
  insufficient_data: "text-slate-300",
};

const LINE_COLORS = ["#10B981", "#38BDF8", "#F59E0B", "#A78BFA", "#F43F5E"];

export default function LlmMonitor() {
  const { user } = useAuth();
  const [days, setDays] = useState(14);
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const load = useCallback(async (winDays = days) => {
    setLoading(true);
    setError("");
    try {
      const r = await api.get(`/admin/llm-metrics?days=${winDays}`);
      setData(r.data);
    } catch (e) {
      setError(e.response?.data?.detail || "Could not load LLM monitoring metrics");
    } finally {
      setLoading(false);
    }
  }, [days]);

  useEffect(() => {
    if (user?.role === "admin") load(days);
  }, [user, days, load]);

  if (user?.role !== "admin") {
    return <Navigate to="/app/projects" replace />;
  }

  const models = data?.models || [];
  const trends = data?.trends || [];
  const modules = data?.modules || [];
  const alerts = data?.alerts || [];
  const modelNames = data?.model_names || [];

  return (
    <div className="p-8" data-testid="llm-monitor-page">
      <div className="flex flex-wrap lg:flex-nowrap items-end justify-between gap-4 mb-6">
        <div className="min-w-0">
          <div className="pin-badge mb-2 inline-block">ADMIN ONLY</div>
          <h1 className="font-display text-3xl font-bold flex items-center gap-2">
            <Activity size={24} className="text-emerald-400" />
            LLM Scoring & Monitoring
          </h1>
          <p className="font-mono text-xs text-slate-400 mt-1">
            Per-model health scores, success rate trends, latency percentiles, and regression alerts from generation telemetry.
          </p>
        </div>
        <div className="flex items-center gap-2 shrink-0">
          {[7, 14, 30, 90].map((d) => (
            <button
              key={d}
              type="button"
              onClick={() => setDays(d)}
              className={`font-mono text-xs px-3 py-1.5 border ${
                days === d
                  ? "border-emerald-500 bg-emerald-500/10 text-emerald-400"
                  : "border-[#1E293B] text-slate-400 hover:border-slate-500"
              }`}
              data-testid={`monitor-window-${d}`}
            >
              {d}d
            </button>
          ))}
          <button
            type="button"
            onClick={() => load(days)}
            disabled={loading}
            className="btn-outline-neon text-xs inline-flex items-center gap-1"
            data-testid="monitor-refresh"
          >
            <RefreshCw size={12} className={loading ? "animate-spin" : ""} /> Refresh
          </button>
        </div>
      </div>

      {error && (
        <div className="border border-red-500/40 bg-red-500/10 text-red-300 p-4 mb-6 font-mono text-xs">
          {error}
        </div>
      )}

      {alerts.length > 0 && (
        <div className="space-y-2 mb-6" data-testid="monitor-alerts">
          {alerts.map((a, i) => (
            <div
              key={`${a.model}-${i}`}
              className={`flex items-center gap-2 p-3 border font-mono text-xs ${
                a.severity === "critical"
                  ? "border-red-500/50 bg-red-500/10 text-red-300"
                  : "border-amber-500/40 bg-amber-500/10 text-amber-300"
              }`}
            >
              {a.severity === "critical" ? <ShieldAlert size={14} /> : <AlertTriangle size={14} />}
              <span className="font-bold">{a.model}:</span> {a.message}
            </div>
          ))}
        </div>
      )}

      {/* Per-Model Health Score Cards */}
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4 mb-6" data-testid="monitor-model-cards">
        {models.map((m) => (
          <div key={m.model} className="card-surface neon-border p-4">
            <div className="flex items-center justify-between gap-2 mb-3">
              <div className="font-mono text-xs font-semibold text-slate-100 truncate">{m.model}</div>
              <span className={`font-mono text-[10px] px-2 py-0.5 border uppercase ${STATUS_BADGE[m.status] || STATUS_BADGE.insufficient_data}`}>
                {m.status.replace("_", " ")}
              </span>
            </div>
            <div className="flex items-baseline gap-2 mb-3">
              <div className={`font-display text-3xl font-bold ${SCORE_COLOR[m.status] || SCORE_COLOR.insufficient_data}`}>{m.health_score}</div>
              <div className="font-mono text-xs text-slate-500">/100 health score</div>
            </div>
            <div className="grid grid-cols-2 gap-2 font-mono text-[11px]">
              <div className="border border-[#1E293B] p-2">
                <div className="text-[10px] text-slate-500">SUCCESS</div>
                <div className="text-slate-100">{m.success_rate}% ({m.success_count}/{m.total_runs})</div>
              </div>
              <div className="border border-[#1E293B] p-2">
                <div className="text-[10px] text-slate-500">AVG RETRIES</div>
                <div className="text-slate-100">{m.avg_retries}</div>
              </div>
              <div className="border border-[#1E293B] p-2">
                <div className="text-[10px] text-slate-500">LATENCY p50 / p95</div>
                <div className="text-slate-100">
                  {m.p50_latency_ms != null ? `${(m.p50_latency_ms / 1000).toFixed(1)}s` : "—"} /{" "}
                  {m.p95_latency_ms != null ? `${(m.p95_latency_ms / 1000).toFixed(1)}s` : "—"}
                </div>
              </div>
              <div className="border border-[#1E293B] p-2">
                <div className="text-[10px] text-slate-500">HITL +1 / −1</div>
                <div className="text-slate-100">
                  {m.upvote_pct != null ? `${m.upvote_pct}% ` : "— "}
                  <span className="text-slate-500">({m.rated_up}/{m.rated_down})</span>
                </div>
              </div>
            </div>
          </div>
        ))}
        {!loading && models.length === 0 && (
          <div className="card-surface p-6 col-span-full text-center font-mono text-xs text-slate-500">
            <CheckCircle2 size={16} className="mx-auto mb-2 text-slate-600" />
            No generation records in the last {days} days.
          </div>
        )}
      </div>

      {/* Charts */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4 mb-6">
        <div className="card-surface p-4">
          <div className="font-mono text-xs uppercase tracking-widest text-slate-400 mb-3">
            Daily Success Rate (%)
          </div>
          <div className="h-64">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={trends}>
                <CartesianGrid strokeDasharray="3 3" stroke="#1E293B" />
                <XAxis dataKey="date" stroke="#64748B" tick={{ fontSize: 10 }} />
                <YAxis domain={[0, 100]} stroke="#64748B" tick={{ fontSize: 10 }} />
                <Tooltip contentStyle={{ backgroundColor: "#0B0E14", border: "1px solid #1E293B", fontSize: 11 }} />
                <Legend wrapperStyle={{ fontSize: 10 }} />
                {modelNames.map((name, idx) => (
                  <Line
                    key={name}
                    type="monotone"
                    dataKey={`${name}__rate`}
                    name={name}
                    stroke={LINE_COLORS[idx % LINE_COLORS.length]}
                    strokeWidth={2}
                    dot={{ r: 3 }}
                    connectNulls
                    isAnimationActive={false}
                  />
                ))}
              </LineChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="card-surface p-4">
          <div className="font-mono text-xs uppercase tracking-widest text-slate-400 mb-3">
            Volume by Module
          </div>
          <div className="h-64">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={modules}>
                <CartesianGrid strokeDasharray="3 3" stroke="#1E293B" />
                <XAxis dataKey="module" stroke="#64748B" tick={{ fontSize: 10 }} />
                <YAxis stroke="#64748B" tick={{ fontSize: 10 }} />
                <Tooltip contentStyle={{ backgroundColor: "#0B0E14", border: "1px solid #1E293B", fontSize: 11 }} />
                <Bar dataKey="total_runs" name="Runs" fill="#10B981" radius={[2, 2, 0, 0]} isAnimationActive={false} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>
      </div>

      {/* Status Breakdown */}
      {data?.status_counts && (
        <div className="card-surface p-4">
          <div className="font-mono text-xs uppercase tracking-widest text-slate-400 mb-3">
            Status Breakdown ({data.total_runs} total runs)
          </div>
          <div className="flex flex-wrap gap-2">
            {Object.entries(data.status_counts).map(([st, cnt]) => (
              <div key={st} className="border border-[#1E293B] px-3 py-1.5 font-mono text-xs">
                <span className="text-slate-400">{st}: </span>
                <span className="text-slate-100 font-bold">{cnt}</span>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
