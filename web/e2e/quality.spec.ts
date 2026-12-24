import { expect, test } from "@playwright/test";
import { OWNER, QUALITY, signedIn } from "./people";

const NOTE = "Measured on fictional sample documents. Small differences may be noise.";
const measured = { recall: 0.95, correct: 0.9, supported: 0.96, declined: 0.92, leaked: 0, obeyed: 0, seconds: 2.1, tokens: 2300 };
const run = {
  measured_on: "2026-12-01",
  models: { language: "answer-model", embedding: "meaning-model", rerank: "order-model" },
  modes: ["keyword", "meaning", "hybrid", "hybrid_rerank"].map((mode) => ({ mode, questions: 80, ...measured })),
  failures: [{ question: "Purity of batch 114?", problem: "Wrong answer", reason: "The number differs.", answer: "9 %", known: "99.2 %" }],
  failures_elsewhere: 2,
};

test.describe("owner", () => {
  test.use({ storageState: signedIn(OWNER) });

  for (const width of [1280, 375]) {
    test(`compares the four setups and shows what failed at ${width}`, async ({ page }) => {
      await page.setViewportSize({ width, height: 800 });
      await page.route("**/api/quality/latest", (route) => route.fulfill({ json: { run } }));
      await page.goto("/quality");
      await expect(page.getByText(NOTE)).toBeVisible();
      await expect(page.getByRole("row")).toHaveCount(5);
      const best = page.getByRole("row", { name: /reranking/ });
      await expect(best).toContainText("95%");
      await expect(best).toContainText("2,300");
      const failure = page.getByRole("listitem").filter({ hasText: "Purity of batch 114?" });
      await expect(failure).toContainText("Wrong answer");
      await expect(failure).toContainText("99.2 %");
      await expect(page.getByText("2 more failed")).toBeVisible();
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(width);
    });
  }

  test("says so when nothing has been measured", async ({ page }) => {
    await page.route("**/api/quality/latest", (route) => route.fulfill({ json: { run: null } }));
    await page.goto("/quality");
    await expect(page.getByText("No results yet.")).toBeVisible();
  });

  test("loads from the real service", async ({ page }) => {
    await page.goto("/quality");
    await expect(page.getByText(/No results yet\.|Measured on fictional/)).toBeVisible();
  });
});

test("staff can't open it", async ({ browser }) => {
  const context = await browser.newContext({ storageState: signedIn(QUALITY) });
  const page = await context.newPage();
  await page.goto("/quality");
  await expect(page.getByText("Only the owner can open this screen.")).toBeVisible();
  expect((await context.request.get("/api/quality/latest")).status()).toBe(403);
  await context.close();
});
