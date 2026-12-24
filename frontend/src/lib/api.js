import axios from "axios";

const BACKEND_URL = import.meta.env.VITE_BACKEND_URL ?? import.meta.env.REACT_APP_BACKEND_URL ?? "";
export const API = `${BACKEND_URL}/api`;

export const TOKEN_KEY = "chipsutra_token";

export function getToken() {
  return localStorage.getItem(TOKEN_KEY);
}
export function setToken(t) {
  if (t) localStorage.setItem(TOKEN_KEY, t);
  else localStorage.removeItem(TOKEN_KEY);
}

export const api = axios.create({ baseURL: API });

api.interceptors.request.use((config) => {
  const t = getToken();
  if (t) config.headers.Authorization = `Bearer ${t}`;
  return config;
});

/** Stream `POST /api/agent/run` SSE events (progress / done / error). */
export async function runAgenticPipelineStream(payload, onEvent, signal) {
  const token = getToken();
  const res = await fetch(`${API}/agent/run`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: JSON.stringify(payload),
    signal,
  });
  if (!res.ok || !res.body) {
    throw new Error(`Agent run failed (${res.status})`);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    const parts = buf.split("\n\n");
    buf = parts.pop() || "";
    for (const chunk of parts) {
      const line = chunk.split("\n").find((l) => l.startsWith("data:"));
      if (!line) continue;
      try {
        onEvent(JSON.parse(line.slice(5).trim()));
      } catch {
        // ignore malformed keepalive frame
      }
    }
  }
}

export const listGoldens = (params = {}) => api.get("/goldens", { params });
export const adminGoldenDigest = (minCount = 1) =>
  api.get("/admin/goldens/digest", { params: { min_count: minCount } });
export const adminRevokeGolden = (goldenId, reason = "") =>
  api.delete(`/admin/goldens/${encodeURIComponent(goldenId)}`, { params: { reason } });
