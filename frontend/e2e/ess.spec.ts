import { expect, test } from "@playwright/test";

import { login, users } from "./helpers";

test("employee home shows live self-service cards", async ({ page }) => {
  await login(page, users.employee);
  const home = page.getByRole("region", { name: "Today" });
  await expect(home).toBeVisible();
  await expect(page.getByRole("progressbar", { name: "Profile completion" })).toBeVisible();
  await expect(page.getByRole("region", { name: "Leave" })).toBeVisible();
  await expect(page.getByRole("region", { name: "My requests" })).toBeVisible();
});

test("profile correction: employee requests, HR approves in Approvals", async ({ page, browser }) => {
  const reason = `E2E correction ${Date.now()}`;
  await login(page, users.employee);
  await page.goto("/profile");
  await page.getByRole("button", { name: "Request a correction" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Field").selectOption({ label: "Middle name" });
  await dialog.getByLabel("Correct value").fill(`M${Date.now().toString().slice(-5)}`);
  await dialog.getByLabel(/Reason/).fill(reason);
  await dialog.getByRole("button", { name: "Send request" }).click();
  await expect(page.getByText("Correction requested. HR will review it.")).toBeVisible();

  const context = await browser.newContext();
  const hr = await context.newPage();
  await login(hr, users.hrAdmin);
  await hr.goto("/approvals?tab=profile");
  const row = hr.getByRole("row").filter({ hasText: reason });
  await row.getByRole("button", { name: /^Approve/ }).click();
  await hr.getByRole("dialog").getByRole("button", { name: "Approve" }).click();
  await expect(hr.getByText("Record updated.")).toBeVisible();
  await context.close();
});

test("HR publishes a poll and an employee answers it once", async ({ page, browser }) => {
  const question = `E2E poll ${Date.now()}`;
  await login(page, users.hrAdmin);
  await page.goto("/polls");
  await page.getByRole("button", { name: /New poll/ }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel(/^Question/).fill(question);
  await dialog.getByLabel("Answer 1").fill("Yes");
  await dialog.getByLabel("Answer 2").fill("No");
  await dialog.getByRole("button", { name: "Save draft" }).click();
  const card = page.getByRole("article", { name: question });
  await card.getByRole("button", { name: "Publish" }).click();

  const context = await browser.newContext();
  const emp = await context.newPage();
  await login(emp, users.employee);
  await emp.goto("/polls");
  const pollCard = emp.getByRole("article", { name: question });
  await pollCard.getByRole("radio", { name: "Yes" }).check();
  await pollCard.getByRole("button", { name: /Submit answer/ }).click();
  await expect(pollCard.getByText("You answered this poll.")).toBeVisible();
  await expect(pollCard.getByRole("button", { name: /Submit answer/ })).toHaveCount(0);
  await context.close();
});

test("mobile: bottom tabs, no horizontal overflow, installable manifest", async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 375, height: 740 }, isMobile: true, hasTouch: true });
  const page = await context.newPage();
  await login(page, users.employee);
  const tabs = page.getByRole("navigation", { name: "Quick" });
  await expect(tabs).toBeVisible();
  await expect(tabs.getByRole("link", { name: "Leave" })).toBeVisible();
  for (const path of ["/", "/leave", "/attendance", "/payslips", "/expenses", "/profile"]) {
    await page.goto(path);
    await page.waitForLoadState("networkidle");
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(overflow, `horizontal overflow on ${path}`).toBeLessThanOrEqual(1);
  }
  const manifest = await page.request.get("/manifest.webmanifest");
  expect(manifest.ok()).toBe(true);
  expect((await manifest.json()).theme_color).toBe("#FF7900");
  // The service worker never stores API responses.
  await page.waitForFunction(() => navigator.serviceWorker?.controller !== undefined, null, { timeout: 10_000 }).catch(() => undefined);
  const cached = await page.evaluate(async () => {
    const urls: string[] = [];
    for (const key of await caches.keys()) for (const req of await (await caches.open(key)).keys()) urls.push(new URL(req.url).pathname);
    return urls;
  });
  expect(cached.filter((u) => u.startsWith("/api/"))).toEqual([]);
  await context.close();
});
