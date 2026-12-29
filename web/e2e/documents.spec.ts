import { readFileSync } from "node:fs";
import { expect, test, type Page } from "@playwright/test";
import { OWNER, QUALITY, signedIn } from "./people";

test.use({ storageState: signedIn(QUALITY) });

/** A scan no other run has uploaded. Extra bytes after the end of a JPEG change nothing. */
function newScan(name: string, extraBytes = 0) {
  const photo = readFileSync("../sample-data/out/zintara/Accounts/IMG_4471.jpg");
  const end = Buffer.from(`${Date.now()} ${Math.random()}`);
  return { name, mimeType: "image/jpeg", buffer: Buffer.concat([photo, Buffer.alloc(extraBytes), end]) };
}

const row = (page: Page, name: string) => page.getByRole("listitem").filter({ hasText: name });

async function removeAll(page: Page, name: string) {
  const documents: { id: string; title: string }[] = await (await page.request.get("/api/documents")).json();
  for (const { id } of documents.filter((d) => d.title === name)) {
    await page.request.delete(`/api/documents/${id}`, {
      headers: { Origin: test.info().project.use.baseURL!, "X-Requested-With": "rag" },
    });
  }
}

function listOf(page: Page, changes: object) {
  const document = {
    id: "00000000-0000-4000-8000-000000000001", folder_id: "x", title: "made-up.pdf", kind: "pdf",
    size_bytes: 1000, status: "ready", status_reason: null, waiting_until: null, doc_type: "invoice",
    fields: {}, created_at: "2026-10-01T05:00:00Z", ready_at: null, uploaded_by: "Someone",
    page_count: 1, can_delete: true, ...changes,
  };
  return page.route(/\/api\/documents(\?.*)?$/, (route) => route.fulfill({ json: [document] }));
}

test("a scan becomes ready without refreshing, and is deleted only after asking", async ({ page }) => {
  const name = `scan-${Date.now()}.jpg`;
  await page.goto("/documents");
  // Nearly 20 MB, to prove that the web app passes large files through whole.
  await page.getByLabel("Add files").setInputFiles(newScan(name, 19_000_000));
  await expect(row(page, name)).toContainText("Ready", { timeout: 15_000 });
  await row(page, name).getByRole("link").click();
  await expect(page.getByRole("heading", { level: 1, name })).toBeVisible();
  await expect(page.getByRole("img", { name: `Page 1 of ${name}` })).toBeVisible();
  await page.getByRole("button", { name: "Delete" }).click();
  await expect(page.getByText("This can't be undone.")).toBeVisible();
  await page.getByRole("button", { name: "Keep" }).click();
  await page.getByRole("button", { name: "Delete" }).click();
  await page.getByRole("button", { name: "Delete for good" }).click();
  await expect(page).toHaveURL(/\/documents$/);
  await expect(page.getByText("COA-114.pdf")).toBeVisible();
  await expect(row(page, name)).toHaveCount(0);
});

test("a password-protected file shows its reason and can be retried", async ({ page }) => {
  await page.goto("/documents");
  await removeAll(page, "locked.pdf");
  await page.getByLabel("Add files").setInputFiles("e2e/files/locked.pdf");
  await expect(row(page, "locked.pdf")).toContainText("needs a password", { timeout: 15_000 });
  await row(page, "locked.pdf").getByRole("button", { name: "Retry" }).click();
  await expect(row(page, "locked.pdf")).toContainText("needs a password", { timeout: 15_000 });
  await removeAll(page, "locked.pdf");
});

test("a file that can't be used is refused with the reason", async ({ page }) => {
  await page.goto("/documents");
  await page.getByLabel("Add files").setInputFiles([
    newScan("huge.jpg", 25_000_000),
    { name: "tool.exe", mimeType: "application/octet-stream", buffer: Buffer.from("MZ") },
    {
      name: "COA-114.pdf",
      mimeType: "application/pdf",
      buffer: readFileSync("../sample-data/out/zintara/Quality/COA-114.pdf"),
    },
  ]);
  const problems = page.getByRole("alert");
  await expect(problems.filter({ hasText: "huge.jpg" })).toContainText("larger than 25 MB");
  await expect(problems.filter({ hasText: "tool.exe" })).toContainText("isn't supported");
  await expect(problems.filter({ hasText: "already in the folder" })).toContainText("COA-114.pdf");
});

test("a waiting file says when it will resume", async ({ page }) => {
  await listOf(page, {
    status: "queued", waiting_until: new Date(Date.now() + 3 * 3600_000).toISOString(),
    status_reason: "Waiting for the AI service's usage limit to reset.",
  });
  await page.goto("/documents");
  await expect(row(page, "made-up.pdf")).toContainText("usage limit");
  await expect(row(page, "made-up.pdf")).toContainText(/Resumes around .*\d/);
});

test("uncertain details are marked", async ({ page }) => {
  const high = (value: string) => ({ value, confidence: "high" });
  await page.route(/\/api\/documents\/[\w-]+$/, async (route) => {
    const reply = await route.fetch();
    const document = await reply.json();
    document.fields = { party: { value: "Brightcoat", confidence: "low" }, batch_number: high("114") };
    await route.fulfill({ json: document });
  });
  await page.goto("/documents");
  await page.getByRole("link", { name: "COA-114.pdf" }).click();
  const details = page.getByRole("definition");
  await expect(details.filter({ hasText: "Brightcoat" })).toContainText("Unconfirmed");
  await expect(details.filter({ hasText: "114" })).not.toContainText("Unconfirmed");
  // The page asks twice. Ending while the second reply is being changed would be an error.
  await page.unrouteAll({ behavior: "wait" });
});

test("staff screens use no technical words", async ({ page }) => {
  for (const path of ["/ask", "/documents"]) {
    await page.goto(path);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    expect(await page.locator("body").innerText()).not.toMatch(/chunk|embedding|vector/i);
  }
});

test("documents work on a phone", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 700 });
  await page.goto("/documents");
  await page.getByRole("link", { name: "COA-127-revised.pdf" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await page.getByRole("button", { name: "View pages" }).click();
  await expect(page.getByRole("dialog", { name: "Source page" })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(375);
});

test.describe("owner", () => {
  test.use({ storageState: signedIn(OWNER) });

  test("makes a folder and chooses who can see it", async ({ page }) => {
    const name = `Folder ${Date.now()}`;
    await page.goto("/documents");
    await page.getByRole("button", { name: "New folder" }).click();
    await page.getByLabel("Folder name").fill(name);
    await page.getByRole("button", { name: "Create folder" }).click();
    await expect(page.getByRole("button", { name })).toHaveAttribute("aria-pressed", "true");
    await page.getByRole("button", { name: "Who can see this folder" }).click();
    const person = page.getByRole("checkbox", { name: /quality@zintara/ });
    await expect(person).not.toBeChecked();
    await person.check();
    await page.getByRole("button", { name: "Save access" }).click();
    await expect(page.getByText("Access saved.")).toBeVisible();
    await page.reload();
    await page.getByRole("button", { name }).click();
    await page.getByRole("button", { name: "Who can see this folder" }).click();
    await expect(page.getByRole("checkbox", { name: /quality@zintara/ })).toBeChecked();
    // Hidden again, so other tests still see the sample folders alone.
    await page.getByRole("checkbox", { name: /quality@zintara/ }).uncheck();
    await page.getByRole("button", { name: "Save access" }).click();
    await expect(page.getByText("Access saved.")).toBeVisible();
  });
});


test("a long list is shown in parts", async ({ page }) => {
  const document = {
    folder_id: "x", kind: "pdf", size_bytes: 1000, status: "ready", status_reason: null, waiting_until: null,
    doc_type: "invoice", fields: {}, created_at: "2026-10-01T05:00:00Z", ready_at: null, uploaded_by: "Someone",
    page_count: 1, can_delete: true,
  };
  const many = Array.from({ length: 120 }, (_, n) => ({ ...document, id: `id-${n}`, title: `file-${n}.pdf` }));
  await page.route(/\/api\/documents(\?.*)?$/, (route) => route.fulfill({ json: many }));
  await page.goto("/documents");
  const files = page.getByRole("link", { name: /^file-/ });
  await expect(files).toHaveCount(50);
  await expect(page.getByText("Showing 50 of 120")).toBeVisible();
  await page.getByRole("button", { name: "Show more" }).click();
  await expect(files).toHaveCount(100);
  await page.getByRole("button", { name: "Show more" }).click();
  await expect(files).toHaveCount(120);
  await expect(page.getByRole("button", { name: "Show more" })).toHaveCount(0);
});

test("a page that fails to load doesn't leave its error on the next page", async ({ page }) => {
  await page.route(/\/pages\/2$/, (route) => route.fulfill({ status: 500, json: { detail: "Page 2 broke." } }));
  await page.goto("/documents");
  await page.getByRole("link", { name: "SDS-Solvent-A20.pdf" }).click();
  await page.getByRole("button", { name: "Next" }).click();
  await expect(page.getByText("Page 2 broke.")).toBeVisible();
  await page.getByRole("button", { name: "Previous" }).click();
  await expect(page.getByRole("img", { name: /^Page 1/ })).toBeVisible();
  await expect(page.getByText("Page 2 broke.")).toHaveCount(0);
});
