import { expect, test } from "@playwright/test";
import { ACCOUNTS, OTHER_OWNER, OWNER, QUALITY, signedIn } from "./people";

test.describe("staff", () => {
  test.use({ storageState: signedIn(QUALITY) });

  test("see only their folders, and no owner screens", async ({ page }) => {
    await page.goto("/documents");
    await expect(page.getByRole("link", { name: "COA-114.pdf" })).toBeVisible();
    await expect(page.getByText("INV-0311.pdf")).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Accounts" })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "New folder" })).toHaveCount(0);
    for (const name of ["Quality", "Activity"]) {
      await expect(page.getByRole("link", { name, exact: true })).toHaveCount(0);
    }
    await page.goto("/activity");
    await expect(page.getByText("Only the owner can open this screen.")).toBeVisible();
  });

  for (const email of [ACCOUNTS, OTHER_OWNER]) {
    test(`a document of ${email} is not found`, async ({ page, browser }) => {
      const theirs = await browser.newContext({ storageState: signedIn(email) });
      const list: { id: string; title: string }[] = await (
        await theirs.request.get("/api/documents")
      ).json();
      await theirs.close();
      await page.goto(`/documents/${list[0].id}`);
      await expect(page.getByText("Document not found.")).toBeVisible();
      await expect(page.getByText(list[0].title)).toHaveCount(0);
    });
  }
});

test.describe("owner", () => {
  test.use({ storageState: signedIn(OWNER) });

  test("opens a trace and sees how the answer was made", async ({ page }) => {
    const question = `What was the purity of batch 114? Check ${Date.now()}`;
    await page.goto("/ask");
    await page.getByLabel("Your question").fill(question);
    await page.getByRole("button", { name: "Ask", exact: true }).click();
    await expect(page.getByRole("heading", { name: "Sources" })).toBeVisible();
    await page.getByRole("link", { name: "Activity" }).click();
    await page.getByRole("link", { name: question }).click();
    await expect(page.getByRole("heading", { level: 1, name: question })).toBeVisible();
    await expect(page.getByRole("row", { name: /^Rerank/ })).toContainText("s");
    await expect(page.getByText(/\d+ tokens in, \d+ out/)).toBeVisible();
    const first = page.getByRole("listitem").filter({ hasText: "COA-114.pdf" }).first();
    await expect(first).toContainText(/Score \d/);
    await expect(first).toContainText("Cited");
  });

  test("sees who did what", async ({ page }) => {
    await page.goto("/activity");
    await page.getByRole("button", { name: "Everything else" }).click();
    await expect(page.getByRole("listitem").first()).toContainText(/signed in|asked|opened|added|deleted|created|changed|signed out/);
  });
});
