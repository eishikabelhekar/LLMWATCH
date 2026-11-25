import { defineConfig } from "@playwright/test";

/**
 * E2E tests run against a live stack: backend with DEMO_MODE=true and seeded demo data
 * (`python -m app.demo.seed`) on :8000, and this dashboard on :3000.
 * Set PW_CHROME_PATH to use a system Chrome instead of Playwright's bundled browser.
 */
export default defineConfig({
  testDir: "./e2e",
  timeout: 45_000,
  retries: process.env.CI ? 1 : 0,
  reporter: [["list"]],
  use: {
    baseURL: process.env.E2E_BASE_URL || "http://localhost:3000",
    viewport: { width: 1440, height: 960 },
    colorScheme: "dark",
    screenshot: "only-on-failure",
    launchOptions: process.env.PW_CHROME_PATH ? { executablePath: process.env.PW_CHROME_PATH, args: ["--no-sandbox"] } : {},
  },
});
