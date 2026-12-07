/// <reference types="vitest/config" />
// The client's build, its development server and its unit tests.
//
// `npm run dev` serves the app on http://localhost:5173/ and proxies the API,
// the guide, the terms and the WebSocket to a Moot server (`python -m moot serve`, on port 8000
// unless $MOOT_BACKEND says otherwise). `npm run dev:mock` needs no server:
// the app talks to the in-browser mock in src/mock/. `npm run build` writes
// web/dist/, which the gateway serves.

import react from "@vitejs/plugin-react";
import { defineConfig, type Plugin } from "vite";

const backend = process.env.MOOT_BACKEND ?? "http://127.0.0.1:8000";

/** Drop index.html's "not built" notice, which is only for the page served as it is. */
function dropUnbuiltNotice(): Plugin {
  return {
    name: "moot-drop-unbuilt-notice",
    transformIndexHtml: (html) => html.replace(/\s*<!-- unbuilt:[\s\S]*?<!-- \/unbuilt -->/, ""),
  };
}

export default defineConfig({
  base: "./",
  plugins: [react(), dropUnbuiltNotice()],
  server: {
    // The Host header is kept as the browser sent it (no changeOrigin), so
    // the gateway's same-origin check on the WebSocket passes through the proxy.
    proxy: {
      "/api": { target: backend },
      "/guide": { target: backend },
      "/terms": { target: backend },
      "/ws": { target: backend.replace(/^http/, "ws"), ws: true },
    },
  },
  build: {
    outDir: "dist",
    emptyOutDir: true,
    // Per-chunk warning threshold (kB). The initial bundle (index-*.js, ~410 kB) contains only
    // what the login screen and Play console need. CodeMirror (editor-*.js, ~430 kB), Build view
    // panes (buildPanes-*.js, ~95 kB), AdminPane, passkey dialogs, and password removal are all
    // lazy-loaded on demand.
    chunkSizeWarningLimit: 520,
    rolldownOptions: {
      output: {
        // Keep all initial-screen imports (React, src/api/) in the main chunk so shared modules
        // are not split into extra chunks that still load eagerly on first render.
        codeSplitting: { groups: [{ name: "main", tags: ["$initial"] }] },
      },
    },
  },
  test: {
    environment: "jsdom",
    include: ["src/**/*.test.{ts,tsx}"],
    setupFiles: ["src/test/setup.ts"],
    restoreMocks: true,
    unstubGlobals: true,
  },
});
