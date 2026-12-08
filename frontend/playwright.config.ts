import { defineConfig, devices } from "@playwright/test";

// End-to-end tests drive the real UI against a real API with its own freshly seeded
// database (backend/devtools/e2e_server.py), so they never touch the demo data.
// Run: npm run test:e2e   (first time: npx playwright install chromium)
const API = 8100;
const UI = 5180;

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false, // the tests share one database and some of them change it
  workers: 1,
  retries: 0,
  timeout: 30_000,
  expect: { timeout: 7_000 },
  reporter: [["list"], ["html", { open: "never", outputFolder: "playwright-report" }]],
  use: {
    baseURL: `http://127.0.0.1:${UI}`,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"], viewport: { width: 1400, height: 900 } } }],
  webServer: [
    {
      command: "cd ../backend && .venv/bin/python -m devtools.e2e_server",
      url: `http://127.0.0.1:${API}/api/auth/config`,
      timeout: 120_000,
      reuseExistingServer: false,
      env: { E2E_API_PORT: String(API) },
    },
    {
      command: `npx vite --host 127.0.0.1 --port ${UI} --strictPort`,
      url: `http://127.0.0.1:${UI}`,
      timeout: 60_000,
      reuseExistingServer: false,
      env: { API_URL: `http://127.0.0.1:${API}` },
    },
  ],
});
