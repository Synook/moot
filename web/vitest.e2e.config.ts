// The end-to-end smoke test, run with `npm run e2e` (which builds first and
// sets MOOT_E2E=1). It drives a real server and a real browser, so it is not
// part of `npm test`, and it skips itself without MOOT_E2E.

import { defineConfig } from "vitest/config";

export default defineConfig({
  test: {
    environment: "node",
    include: ["e2e/**/*.test.ts"],
    testTimeout: 120_000,
    hookTimeout: 120_000,
  },
});
