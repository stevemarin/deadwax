import { defineConfig, devices } from "@playwright/test";

// End-to-end tests drive the real app in a browser: Next on :5173 in front of
// FastAPI on :8000. Start both first (`make dev`), or set BASE_URL to a running copy.
export default defineConfig({
  testDir: "e2e",
  fullyParallel: false, // the tests share one collection
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["github"], ["html", { open: "never" }]] : "list",
  use: {
    baseURL: process.env.BASE_URL ?? "http://localhost:5173",
    trace: "retain-on-failure",
  },
  projects: [{ name: "iphone", use: { ...devices["iPhone 15"], browserName: "chromium" } }],
});
