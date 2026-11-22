import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { loadEnv } from "vite";
import { defineConfig } from "vitest/config";

// The dashboard always calls the API on its own origin ("/api/..."). In
// development Vite forwards those calls to the backend, so no CORS setup is
// needed and Server-Sent Events work through the same path.
//
// Set ARGUS_BACKEND_URL (environment or frontend/.env) if the backend does not
// run on http://localhost:8000.
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, ".", "ARGUS_");
  const backend = env.ARGUS_BACKEND_URL ?? "http://localhost:8000";

  return {
    plugins: [react(), tailwindcss()],
    server: {
      port: 5173,
      proxy: {
        "/api": { target: backend, changeOrigin: true },
        "/healthz": { target: backend, changeOrigin: true },
      },
    },
    test: {
      environment: "jsdom",
      setupFiles: ["./src/test/setup.ts"],
      css: false,
    },
  };
});
