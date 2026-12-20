import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

const __dirname = path.dirname(fileURLToPath(import.meta.url));

// Dev/preview port: PORT env, else ports.frontend in the repo-root toolchain.json.
// Image builds only see frontend/, have no toolchain.json, and never serve.
function resolvePort() {
  const fromEnv = Number(process.env.PORT);
  if (fromEnv) return fromEnv;
  try {
    const tc = JSON.parse(fs.readFileSync(path.resolve(__dirname, "..", "toolchain.json"), "utf8"));
    return Number(tc.ports.frontend) || undefined;
  } catch {
    return undefined;
  }
}

function resolveBasePath() {
  const raw = (process.env.PUBLIC_URL || "").trim();
  if (!raw || raw === "/") return "/";
  const withLead = raw.startsWith("/") ? raw : `/${raw}`;
  return `${withLead.replace(/\/+$/, "")}/`;
}

export default defineConfig({
  base: resolveBasePath(),
  plugins: [react()],
  // Accept both standard VITE_* and existing REACT_APP_* variables so Docker,
  // GitHub Actions, and local .env files continue working unchanged.
  envPrefix: ["VITE_", "REACT_APP_"],
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "src"),
    },
  },
  server: {
    host: true,
    port: resolvePort(),
    strictPort: true,
  },
  preview: {
    host: true,
    port: resolvePort(),
  },
  build: {
    outDir: "build",
    assetsDir: "static",
    sourcemap: false,
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (!id.includes("node_modules")) return undefined;
          if (id.includes("framer-motion") || id.includes("lucide-react")) return "ui";
          if (id.includes("@radix-ui")) return "radix";
          return "vendor";
        },
      },
    },
  },
});
