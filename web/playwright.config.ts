import { defineConfig, devices } from "@playwright/test";

// Needs the whole app running with the sample companies and AI_MODE=fake.
export default defineConfig({
  testDir: "e2e",
  fullyParallel: true,
  workers: 3,
  forbidOnly: !!process.env.CI,
  reporter: process.env.CI ? "github" : "line",
  timeout: 20_000,
  use: {
    baseURL: process.env.BASE_URL ?? "http://localhost:3000",
    trace: "retain-on-failure",
  },
  projects: [
    { name: "setup", testMatch: "sign-in.setup.ts" },
    { name: "chromium", use: devices["Desktop Chrome"], dependencies: ["setup"] },
  ],
});
