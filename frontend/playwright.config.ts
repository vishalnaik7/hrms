import { defineConfig, devices } from "@playwright/test";

// Runs against a running stack with seeded demo data:
//   docker compose up -d && docker compose exec backend python -m app.scripts.seed
//   E2E_BASE_URL=http://localhost:8080 npm run e2e        (Docker)
//   npm run build && npm run preview & npm run e2e      (production build on :4173, proxied to the API on :8000)
export default defineConfig({
  testDir: "./e2e",
  fullyParallel: true,
  // Each worker is a full browser; more than a few just starves the API of CPU on a dev machine.
  workers: process.env.CI ? 2 : 4,
  expect: { timeout: 10_000 },
  retries: process.env.CI ? 1 : 0,
  reporter: [["list"]],
  use: {
    // Specs run against the seeded Acme company unless they navigate to another host.
    baseURL: `http://acme.${process.env.E2E_ORIGIN ?? "localhost:4173"}`,
    trace: "retain-on-failure",
  },
  projects: [
    { name: "chromium", use: { ...devices["Desktop Chrome"] } },
    { name: "mobile", use: { ...devices["Pixel 7"] }, testMatch: /navigation\.spec/ },
  ],
});
