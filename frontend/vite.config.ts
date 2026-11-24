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
    // "@/" is src/, as the Magic UI components import it ("@/lib/utils"). Vite
    // resolves "/src" from the project root, so no path module is needed.
    resolve: {
      alias: { "@": "/src" },
    },
    build: {
      // The landing page's 3D scene is three.js in its own chunk (about 560 kB, 140 kB
      // compressed), fetched only after the first paint and only where it is drawn.
      // Every other chunk stays far below this.
      chunkSizeWarningLimit: 600,
    },
    server: {
      port: 5173,
      proxy: {
        "/api": { target: backend, changeOrigin: true },
        "/healthz": { target: backend, changeOrigin: true },
      },
      // Only the tests read outside frontend/: install.test.ts holds the Connect
      // page's install file to deploy/.
      ...(mode === "test" ? { fs: { allow: [".."] } } : {}),
    },
    test: {
      environment: "jsdom",
      setupFiles: ["./src/test/setup.ts"],
      css: false,
    },
  };
});
