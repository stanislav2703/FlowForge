import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "tests",
  testMatch: "**/*.spec.ts",
  workers: 1,
  timeout: 45_000,
  use: {
    baseURL: process.env.FLOWFORGE_ORIGIN ?? "http://localhost:18080",
    viewport: { width: 1680, height: 900 },
    trace: "retain-on-failure",
    channel: process.env.FLOWFORGE_BROWSER || undefined,
  },
});
