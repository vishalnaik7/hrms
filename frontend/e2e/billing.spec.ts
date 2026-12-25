import { expect, test, type Browser } from "@playwright/test";

import { latestEmailTo, linkFrom, login, urls, users } from "./helpers";

const PASSWORD = "Str0ngPassw0rd!";

/** Register a throwaway company through the API, verify its admin via Mailpit, and sign in. */
async function newCompany(browser: Browser, prefix: string) {
  const page = await browser.newPage();
  const slug = `${prefix}${Date.now().toString(36)}`;
  const email = `admin@${slug}.example.com`;
  const r = await page.request.post(`${urls.apex}/api/v1/auth/register-company`, {
    data: {
      company: { name: `Co ${slug}`, subdomain: slug, business_email: `hi@${slug}.example.com`, country: "IN", timezone: "Asia/Kolkata" },
      admin: { full_name: "Ada Admin", email, password: PASSWORD, confirm_password: PASSWORD },
    },
  });
  expect(r.status()).toBe(201);
  const mail = await latestEmailTo(page.request, email);
  await page.goto(linkFrom(mail.text));
  await expect(page.getByText(/address is verified/)).toBeVisible();
  await login(page, email, urls.tenant(slug), PASSWORD);
  return { page, slug };
}

test("public pricing comes from the plan catalogue", async ({ page }) => {
  await page.goto(`${urls.apex}/pricing`);
  await expect(page.getByRole("heading", { name: "Plans and pricing" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Foundation" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Recruitment Pro" })).toBeVisible();
  await expect(page.getByText("Enterprise (custom)")).toHaveCount(0);
});

test("a new company trials, pays through the simulator and gets an invoice", async ({ browser }) => {
  const { page } = await newCompany(browser, "pay");
  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Subscription" }).click();
  await expect(page.getByText("Trial", { exact: true })).toBeVisible();
  await expect(page.getByText(/Simulated billing/)).toBeVisible();

  const foundation = page.locator("div.rounded-xl", { has: page.getByRole("heading", { name: "Foundation", level: 3 }) });
  await foundation.getByRole("button", { name: "Subscribe" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByText("Due now")).toBeVisible();
  await dialog.getByRole("button", { name: "Continue to payment" }).click();

  await expect(page.getByRole("heading", { name: "Simulated payment" })).toBeVisible();
  await expect(page.getByText(/No card is charged/)).toBeVisible();
  await page.getByRole("button", { name: "Simulate success" }).click();
  await expect(page.getByText(/Simulated payment succeeded/)).toBeVisible();

  await page.getByRole("link", { name: "Back to subscription" }).click();
  await expect(page.getByText("Active", { exact: true })).toBeVisible();
  const invoiceRow = page.getByRole("row").filter({ hasText: /INV-\d{4}-/ }).first();
  await expect(invoiceRow).toContainText("paid");
  await expect(invoiceRow).toContainText("Simulated");
});

test("platform owner creates and publishes a plan, then suspends a company", async ({ browser }) => {
  const { page: companyPage, slug } = await newCompany(browser, "sus");
  const owner = await browser.newPage();
  await login(owner, users.platformOwner, urls.platform);

  // Create and publish a plan; it appears in the public catalogue.
  const code = `e2e-${Date.now().toString(36)}`;
  await owner.goto(`${urls.platform}/plans/new`);
  await owner.getByLabel("Code").fill(code);
  await owner.getByLabel("Name").fill(`E2E ${code}`);
  await owner.getByLabel(/^Price/).fill("99.00");
  await owner.getByLabel("Show in the public catalogue").check();
  await owner.getByLabel("Employee directory").check();
  await owner.getByRole("button", { name: "Create draft plan" }).click();
  await expect(owner.getByText("Version 1")).toBeVisible();
  owner.once("dialog", (d) => d.accept());
  await owner.getByRole("button", { name: "Publish v1" }).click();
  await expect(owner.getByText(/existing ones keep theirs/)).toBeVisible();
  const pricing = await browser.newPage();
  await pricing.goto(`${urls.apex}/pricing`);
  await expect(pricing.getByRole("heading", { name: `E2E ${code}` })).toBeVisible();

  // Suspend the new company: its feature pages explain why, its subscription page still works.
  await owner.goto(`${urls.platform}/subscriptions`);
  await owner.getByLabel("Search companies").fill(slug);
  await owner.getByRole("link", { name: `Co ${slug}` }).click();
  await owner.getByRole("button", { name: "Suspend" }).click();
  await owner.getByRole("dialog").getByLabel("Reason").fill("E2E suspension check");
  await owner.getByRole("dialog").getByRole("button", { name: "Confirm" }).click();
  await expect(owner.getByText("Suspended", { exact: true })).toBeVisible();

  await companyPage.goto(`${urls.tenant(slug)}/employees`);
  await expect(companyPage.getByRole("heading", { name: "Your subscription needs attention" })).toBeVisible();
  await companyPage.goto(`${urls.tenant(slug)}/admin/subscription`);
  await expect(companyPage.getByText(/Suspended by ConnectHiveCRM/)).toBeVisible();

  await owner.getByRole("button", { name: "Lift suspension" }).click();
  await owner.getByRole("dialog").getByLabel("Reason").fill("E2E suspension lifted");
  await owner.getByRole("dialog").getByRole("button", { name: "Confirm" }).click();
  await companyPage.goto(`${urls.tenant(slug)}/employees`);
  await expect(companyPage.getByRole("heading", { name: "Employees" })).toBeVisible();
});

test("employees cannot reach billing", async ({ page }) => {
  await login(page, users.employee);
  await expect(page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Subscription" })).toHaveCount(0);
  await page.goto("/admin/subscription");
  await expect(page.getByRole("heading", { name: "Access restricted" })).toBeVisible();
});
