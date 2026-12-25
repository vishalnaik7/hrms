import { expect, test, type Browser } from "@playwright/test";

import { latestEmailTo, linkFrom, login, urls, users } from "./helpers";

// Flows with two signed-in people on the 10,000-employee demo company need more than 30 s.
test.describe.configure({ timeout: 120_000 });

/** A throwaway company on a Foundation trial (the demo companies may have changed plans). */
async function foundationCompany(browser: Browser) {
  const page = await browser.newPage();
  const slug = `fdn${Date.now().toString(36)}`;
  const email = `admin@${slug}.example.com`;
  const password = "Str0ngPassw0rd!";
  const r = await page.request.post(`${urls.apex}/api/v1/auth/register-company`, {
    data: {
      company: { name: `Co ${slug}`, subdomain: slug, business_email: `hi@${slug}.example.com`, country: "IN", timezone: "Asia/Kolkata" },
      admin: { full_name: "Ada Admin", email, password, confirm_password: password },
    },
  });
  expect(r.status()).toBe(201);
  await page.goto(linkFrom((await latestEmailTo(page.request, email)).text));
  await expect(page.getByText(/address is verified/)).toBeVisible();
  await login(page, email, urls.tenant(slug), password);
  return { page, slug };
}

function isoDays(days: number) {
  const d = new Date();
  d.setDate(d.getDate() + days);
  return d.toISOString().slice(0, 10);
}

test("travel: employee submits, manager approves; nothing is booked", async ({ page, browser }) => {
  const destination = `Pune ${Date.now().toString().slice(-6)}`;
  await login(page, users.employee);
  await page.goto("/travel");
  await page.getByRole("button", { name: /New trip/ }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel(/Destination/).fill(destination);
  await dialog.getByLabel(/Purpose/).fill("Customer workshop");
  await dialog.getByLabel(/Start date/).fill(isoDays(20));
  await dialog.getByLabel(/End date/).fill(isoDays(22));
  await dialog.getByRole("button", { name: "Submit for approval" }).click();
  await expect(page.getByRole("heading", { name: `Trip to ${destination}` })).toBeVisible();
  await expect(page.getByText("Submitted").first()).toBeVisible();

  const context = await browser.newContext();
  const mgr = await context.newPage();
  await login(mgr, users.manager);
  await mgr.goto("/travel?tab=team");
  await mgr.getByRole("link", { name: destination }).click();
  await mgr.getByRole("button", { name: "Approve" }).click();
  await mgr.getByRole("dialog").getByRole("button", { name: "Approve" }).click();
  await expect(mgr.getByText(/nothing has been booked by ConnectHiveCRM/)).toBeVisible();
  await context.close();
});

test("assets: HR assigns a laptop, the employee sees it", async ({ page, browser }) => {
  const tag = `E2E-${Date.now().toString().slice(-8)}`;
  await login(page, users.hrAdmin);
  await page.goto("/assets");
  await page.getByRole("button", { name: /New asset/ }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel(/Asset tag/).fill(tag);
  await dialog.getByLabel(/Category/).selectOption({ label: "Laptop" });
  await dialog.getByLabel("Make").fill("Dell");
  await dialog.getByRole("button", { name: "Save" }).click();
  await page.getByPlaceholder(/Tag, serial number/).fill(tag);
  await page.getByRole("link", { name: tag }).click();
  await page.getByRole("button", { name: "Assign" }).click();
  const assign = page.getByRole("dialog");
  // The demo employee account (employee@acme.example.com) is employee ACM00249.
  await assign.getByLabel("Employee").fill("ACM00249");
  await assign.getByRole("option", { name: /ACM00249/ }).click();
  await assign.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("Current")).toBeVisible();

  const context = await browser.newContext();
  const emp = await context.newPage();
  await login(emp, users.employee);
  await emp.goto("/my-assets");
  await expect(emp.getByText(new RegExp(tag))).toBeVisible();
  await context.close();
});

test("people analytics shows aggregates with definitions", async ({ page }) => {
  await login(page, users.companyAdmin);
  await page.goto("/analytics");
  await expect(page.getByRole("heading", { name: "People analytics" })).toBeVisible();
  await expect(page.getByText("Headcount at month end")).toBeVisible();
  await expect(page.getByText(/groups smaller than 5 are hidden/)).toBeVisible();
  // Employees have no analytics access.
});

test("anonymous survey: employee answers, results stay hidden below the minimum group", async ({ page, browser }) => {
  const title = `E2E pulse ${Date.now()}`;
  await login(page, users.hrAdmin);
  await page.goto("/surveys/manage");
  await page.getByRole("button", { name: /New survey/ }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Kind").selectOption("pulse");
  await dialog.getByLabel(/^Title/).fill(title);
  await dialog.getByLabel("Question 1", { exact: true }).fill("How was your week?");
  await dialog.getByRole("button", { name: "Save draft" }).click();
  await page.getByRole("button", { name: "Open and invite" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Open" }).click();
  await expect(page.getByRole("button", { name: "Close" })).toBeVisible();
  const surveyId = new URL(page.url()).pathname.split("/").pop();

  const context = await browser.newContext();
  const emp = await context.newPage();
  await login(emp, users.employee);
  await emp.goto("/surveys");
  await expect(emp.getByRole("heading", { name: title })).toBeVisible();
  await emp.goto(`/surveys/${surveyId}/answer`);
  await expect(emp.getByText(/stored without your name/)).toBeVisible();
  await emp.getByLabel("4", { exact: true }).check({ force: true });
  await emp.getByRole("button", { name: "Send answers" }).click();
  await expect(emp.getByText("Thank you, you answered this survey.").first()).toBeVisible();
  await context.close();

  await page.reload();
  await expect(page.getByText(/Fewer than 5 people have answered/)).toBeVisible();
});

test("sign-in: unconfigured SSO and SMS are shown honestly; password sign-in unchanged", async ({ page }) => {
  await page.goto(`${urls.acme}/login`);
  await expect(page.getByRole("button", { name: /Sign in with/ })).toHaveCount(0);
  await expect(page.getByLabel("Mobile number")).toHaveCount(0);
  await login(page, users.companyAdmin);
  await page.goto("/settings/security");
  await expect(page.getByText(/Setup required: no SMS provider is configured/)).toBeVisible();
  await expect(page.getByText("Not configured").first()).toBeVisible();
});

test("Strength modules are not offered on the Foundation plan", async ({ browser }) => {
  const { page, slug } = await foundationCompany(browser);
  const nav = page.getByRole("navigation", { name: "Main" });
  await expect(nav.getByRole("link", { name: "Dashboard", exact: true })).toBeVisible();
  await expect(nav.getByRole("link", { name: "Travel" })).toHaveCount(0);
  await expect(nav.getByRole("link", { name: "People analytics" })).toHaveCount(0);
  await page.goto(`${urls.tenant(slug)}/travel`);
  await expect(page.getByRole("heading", { name: /Travel desk is not (included|available)/ })).toBeVisible();
  await page.close();
});

test("mobile: Strength pages fit a 375 px screen", async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 375, height: 740 }, isMobile: true, hasTouch: true });
  const page = await context.newPage();
  await login(page, users.employee);
  for (const path of ["/travel", "/surveys", "/my-assets", "/my-timeline"]) {
    await page.goto(path);
    await page.waitForLoadState("networkidle");
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(overflow, `horizontal overflow on ${path}`).toBeLessThanOrEqual(1);
  }
  await context.close();
});
