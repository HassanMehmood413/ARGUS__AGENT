/// <reference types="node" />

import { Readable } from "node:stream";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { loadEnv } from "vite";
import { defineConfig } from "vitest/config";

import { clerkSession } from "./server/clerkSession.ts";
import { clusters, syncCluster } from "./server/clusters.ts";
import { workspace } from "./server/workspace.ts";

// The dashboard always calls the API on its own origin ("/api/..."). In
// development Vite forwards those calls to the backend, so no CORS setup is
// needed and Server-Sent Events work through the same path.
//
// Set ARGUS_BACKEND_URL (environment or frontend/.env) if the backend does not
// run on http://localhost:8000.
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, ".", ["ARGUS_", "CLERK_", "VITE_", "DATABASE_URL"]);
  const backend = env.ARGUS_BACKEND_URL ?? "http://localhost:8000";

  return {
    plugins: [
      react(),
      tailwindcss(),
      env.VITE_ARGUS_PUBLIC_SITE === "1" && {
        name: "argus-hosted-api",
        configureServer(server) {
          const endpoints = {
            "/api/v1/auth/session": clerkSession,
            "/api/v1/workspace": workspace,
            "/api/v1/clusters": clusters,
            "/api/v1/cluster-sync": syncCluster,
          };
          for (const [path, handler] of Object.entries(endpoints)) {
            server.middlewares.use(path, (req, res, next) => {
              const url = new URL(req.originalUrl ?? path, `http://${req.headers.host ?? "localhost"}`);
              if (url.pathname !== path) return next();
              const init: RequestInit & { duplex?: "half" } = {
                method: req.method,
                headers: req.headers.authorization ? { authorization: req.headers.authorization } : {},
              };
              if (req.method === "POST") {
                init.body = Readable.toWeb(req) as unknown as ReadableStream<Uint8Array>;
                init.duplex = "half";
              }
              const request = new Request(url, init);
              void handler(request, env).then(async (response) => {
                res.writeHead(response.status, Object.fromEntries(response.headers));
                res.end(await response.text());
              }, next);
            });
          }
        },
      },
    ],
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
