import { expect, test, type Page } from "@playwright/test";
import { OWNER, QUALITY, signedIn } from "./people";

const box = (page: Page) => page.getByLabel("Your question");

async function ask(page: Page, question: string) {
  await box(page).fill(question);
  await page.getByRole("button", { name: "Ask", exact: true }).click();
}

function answerWith(page: Page, final: object) {
  const data = {
    conversation_id: "00000000-0000-4000-8000-000000000001",
    message_id: "00000000-0000-4000-8000-000000000002",
    text: "", found: true, citations: [], files: [], notices: [], nothing_to_search: false,
    ...final,
  };
  return page.route("**/api/ask", (route) =>
    route.fulfill({
      contentType: "text/event-stream",
      body: `event: final\ndata: ${JSON.stringify(data)}\n\n`,
    }),
  );
}

test.describe("signed out", () => {
  test("every screen leads to sign in", async ({ page }) => {
    for (const path of ["/", "/ask", "/documents", "/activity"]) {
      await page.goto(path);
      await expect(page).toHaveURL(/\/login$/);
    }
  });

  test("an ended session leads to sign in", async ({ page, context }) => {
    await context.addCookies([{ name: "rag_session", value: "old", url: test.info().project.use.baseURL! }]);
    await page.goto("/ask");
    await expect(page).toHaveURL(/\/login$/);
  });

  test("a wrong password shows one clear message", async ({ page }) => {
    await page.goto("/login");
    await page.getByLabel("Email").fill("nobody@zintara.example");
    await page.getByLabel("Password").fill("wrong password");
    await page.getByRole("button", { name: "Sign in" }).click();
    await expect(page.getByRole("alert").filter({ hasText: /\S/ })).toHaveText(
      "That email and password don't match.",
    );
    await expect(page.getByLabel("Email")).toHaveValue("nobody@zintara.example");
  });

  test("security headers are set", async ({ request }) => {
    const headers = (await request.get("/login")).headers();
    const csp = headers["content-security-policy"];
    expect(csp).toMatch(/script-src 'self' 'nonce-[\w+/=]+' 'strict-dynamic'/);
    expect(csp).not.toContain("unsafe");
    expect(csp).toContain("frame-ancestors 'none'");
    expect(headers["strict-transport-security"]).toContain("max-age=");
    expect(headers["x-content-type-options"]).toBe("nosniff");
    expect(headers["referrer-policy"]).toBe("same-origin");
    expect(headers["permissions-policy"]).toContain("camera=()");
    const again = (await request.get("/login")).headers()["content-security-policy"];
    expect(again).not.toBe(csp);
  });
});

test.describe("signed in", () => {
  test.use({ storageState: signedIn(QUALITY) });

  test("an answer's source opens the right page beside it", async ({ page }) => {
    const problems: string[] = [];
    page.on("console", (message) => message.type() === "error" && problems.push(message.text()));
    await page.goto("/ask");
    await ask(page, "What was the purity of batch 114?");
    const answer = page.getByRole("article").last();
    await expect(answer).toContainText("99.2 %");
    await answer.getByRole("button", { name: "Source 1: COA-114.pdf, page 1" }).first().click();
    const viewer = page.getByRole("region", { name: "Source page" });
    await expect(viewer).toContainText("COA-114.pdf");
    const picture = viewer.getByRole("img", { name: "Page 1 of COA-114.pdf" });
    await expect(picture).toBeVisible();
    await expect.poll(() => picture.evaluate((i: HTMLImageElement) => i.naturalWidth)).toBeGreaterThan(500);
    const [left, right] = [await answer.boundingBox(), await viewer.boundingBox()];
    expect(left!.x + left!.width).toBeLessThanOrEqual(right!.x);
    await viewer.getByRole("button", { name: "Text" }).click();
    await expect(viewer.getByRole("cell", { name: "99.2 %" })).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(viewer).toBeHidden();
    expect(problems).toEqual([]); // includes anything the content policy blocked
  });

  test("an unanswerable question says so and offers files", async ({ page }) => {
    await page.goto("/ask");
    await ask(page, "Who won the cricket match yesterday evening?");
    const answer = page.getByRole("article").last();
    await expect(answer.getByText("I couldn't find this in your documents", { exact: true })).toBeVisible();
    await expect(answer.getByRole("heading", { name: "Closest files" })).toBeVisible();
  });

  test("finding files needs no answer", async ({ page }) => {
    await page.goto("/ask");
    await box(page).fill("B-114");
    await page.getByRole("button", { name: "Find files" }).click();
    await expect(page.getByRole("article").last().getByRole("button").first()).toContainText("COA-114.pdf");
  });

  test("HTML in an answer is shown as text", async ({ page }) => {
    const text = '<img src=x onerror="document.title=1"> <b>bold</b> [1]';
    await answerWith(page, {
      text,
      citations: [{ number: 1, document_id: "x", title: "<i>a</i>.pdf", page_from: 1, page_to: 1 }],
    });
    await page.goto("/ask");
    await ask(page, "x");
    const answer = page.getByRole("article").last();
    await expect(answer).toContainText('<img src=x onerror="document.title=1"> <b>bold</b>');
    await expect(answer).toContainText("<i>a</i>.pdf");
    expect(await answer.locator("img, b, i").count()).toBe(0);
  });

  test("a lost connection is explained and the question kept", async ({ page }) => {
    await page.route("**/api/ask", (route) => route.abort());
    await page.goto("/ask");
    await ask(page, "purity of 114");
    await expect(page.getByRole("article").last().getByRole("alert")).toContainText("connection");
    await page.getByRole("button", { name: "Try again" }).click();
    await expect(page.getByRole("article")).toHaveCount(1);
  });

  test("notices from the service are shown", async ({ page }) => {
    await answerWith(page, { text: "A [1]", notices: ["Only exact words are being searched right now."] });
    await page.goto("/ask");
    await ask(page, "x");
    await expect(page.getByText("Only exact words are being searched right now.")).toBeVisible();
  });

  test("past questions can be opened again", async ({ page }) => {
    await page.goto("/ask");
    const question = `Flash point of Solvent A-20, check ${Date.now()}?`;
    await ask(page, question);
    await expect(page.getByRole("article").last().getByRole("heading", { name: "Sources" })).toBeVisible();
    await page.reload();
    await page.getByRole("button", { name: question }).click();
    await expect(page.getByRole("article").last()).toContainText("Sources");
  });

  test("the screen says who can see questions, and that this is a demo", async ({ page }) => {
    await page.goto("/ask");
    await expect(page.getByText("Your company's owner can see questions asked here.")).toBeVisible();
    await expect(page.getByText("Demo data. Don't upload real documents.")).toBeVisible();
    await expect(page.getByRole("link", { name: "Activity" })).toHaveCount(0);
    await expect(page.getByRole("link", { name: "Quality" })).toHaveCount(0);
  });

  test("a past conversation that opens slowly doesn't replace a new question", async ({ page }) => {
    let release = () => {};
    const held = new Promise<void>((resolve) => (release = resolve));
    const id = "00000000-0000-4000-8000-000000000009";
    await page.route("**/api/conversations?*", (route) =>
      route.fulfill({ json: [{ id, title: "An old question" }] }),
    );
    await page.route(`**/api/conversations/${id}`, async (route) => {
      await held;
      const old = { question: "Old one", answer: "Old answer", found: true, citations: [], notices: [] };
      await route.fulfill({ json: { messages: [old] } });
    });
    await page.goto("/ask");
    await page.getByRole("button", { name: "An old question" }).click();
    await answerWith(page, { text: "New answer" });
    await ask(page, "New question");
    await expect(page.getByText("New answer")).toBeVisible();
    const opened = page.waitForResponse(`**/api/conversations/${id}`);
    release();
    await (await opened).finished();
    await page.waitForTimeout(200);
    await expect(page.getByText("New answer")).toBeVisible();
    await expect(page.getByText("Old answer")).toHaveCount(0);
  });

  test("works on a phone", async ({ page }) => {
    await page.setViewportSize({ width: 375, height: 700 });
    await page.goto("/ask");
    await ask(page, "What was the purity of batch 114?");
    await page.getByRole("button", { name: /^Source 1/ }).first().click();
    const viewer = page.getByRole("dialog", { name: "Source page" });
    expect((await viewer.boundingBox())!.width).toBeCloseTo(375);
    // It covers the screen, so the keyboard must not reach what is behind it.
    for (let n = 0; n < 12; n++) {
      await page.keyboard.press("Tab");
      expect(await viewer.evaluate((v) => v.contains(document.activeElement))).toBe(true);
    }
    const wide = () => page.evaluate(() => document.documentElement.scrollWidth);
    expect(await wide()).toBe(375);
    await viewer.getByRole("button", { name: "Close" }).click();
    await expect(page.getByRole("button", { name: /^Source 1/ }).first()).toBeFocused();
    await expect(box(page)).toBeVisible();
    expect(await wide()).toBe(375);
  });
});

test.describe("owner", () => {
  // A session of its own, because this one ends it.
  test("can sign out", async ({ page }) => {
    await page.goto("/login");
    await page.getByLabel("Email").fill(OWNER);
    await page.getByLabel("Password").fill("sample-password-only");
    await page.getByRole("button", { name: "Sign in" }).click();
    await expect(page.getByRole("link", { name: "Activity" })).toBeVisible();
    await page.getByRole("button", { name: "Sign out" }).click();
    await expect(page).toHaveURL(/\/login$/);
    await page.goto("/ask");
    await expect(page).toHaveURL(/\/login$/);
  });
});
