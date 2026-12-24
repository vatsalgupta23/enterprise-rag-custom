import { expect, test } from "@playwright/test";
import { ACCOUNTS, OTHER_OWNER, OWNER, PASSWORD, QUALITY, signedIn } from "./people";

for (const email of [OWNER, QUALITY, ACCOUNTS, OTHER_OWNER]) {
  test(`sign in ${email}`, async ({ page }) => {
    test.setTimeout(90_000);
    await page.goto("/login");
    await page.getByLabel("Email").fill(email);
    await page.getByLabel("Password").fill(PASSWORD);
    await page.getByRole("button", { name: "Sign in" }).click();
    await expect(page).toHaveURL(/\/ask$/);
    await page.context().storageState({ path: signedIn(email) });
    // The sample documents may still be on their way through the worker.
    const unfinished = async () => {
      const documents: { status: string }[] = await (await page.request.get("/api/documents")).json();
      return documents.length ? documents.filter((d) => d.status !== "ready").length : -1;
    };
    await expect.poll(unfinished, { timeout: 80_000 }).toBe(0);
  });
}
