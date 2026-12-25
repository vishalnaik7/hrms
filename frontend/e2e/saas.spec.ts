import { expect, test } from "@playwright/test";

import { latestEmailTo, linkFrom, login, urls, users } from "./helpers";

// These flows read real e-mails from Mailpit, so the API must run with EMAIL_BACKEND=smtp
// pointing at it (docker compose does this).

test("a company registers, verifies its e-mail and signs in at its own address", async ({ page, request }) => {
  const slug = `e2e${Date.now().toString(36)}`;
  const email = `founder@${slug}.example.com`;
  const password = "Str0ngPassw0rd!";

  await page.goto(urls.apex);
  await page.getByRole("link", { name: "Register your company" }).click();
  await page.getByLabel(/Company name/).fill(`E2E ${slug}`);
  await page.getByLabel(/Subdomain/).fill(slug);
  await expect(page.getByLabel(/Subdomain/)).toHaveValue(slug);
  await page.getByLabel(/Business e-mail/).fill(`hello@${slug}.example.com`);
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByLabel(/Full name/).fill("Fran Founder");
  await page.getByLabel(/Work e-mail/).fill(email);
  await page.getByLabel(/^Password/).fill(password);
  await page.getByLabel(/Confirm password/).fill(password);
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByRole("button", { name: "Create company" }).click();
  await expect(page.getByRole("heading", { name: "Your company is registered" })).toBeVisible();
  await expect(page.getByText(`${slug}.`).first()).toBeVisible();

  // Signing in before verifying is refused with a clear reason.
  await page.goto(`${urls.tenant(slug)}/login`);
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("alert")).toContainText("Verify your e-mail");

  const mail = await latestEmailTo(request, email);
  expect(mail.subject).toBe("Verify your e-mail address");
  await page.goto(linkFrom(mail.text));
  await expect(page.getByText(/address is verified/)).toBeVisible();

  await login(page, email, urls.tenant(slug), password);
  await expect(page.getByText(`E2E ${slug}`).first()).toBeVisible();
  await expect(page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Company profile" })).toBeVisible();
});

test("duplicate subdomains are refused", async ({ page }) => {
  await page.goto(`${urls.apex}/register`);
  await page.getByLabel(/Company name/).fill("Another Acme");
  await page.getByLabel(/Subdomain/).fill("acme");
  await page.getByLabel(/Business e-mail/).fill("x@example.com");
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByLabel(/Full name/).fill("Someone Else");
  await page.getByLabel(/Work e-mail/).fill(`someone${Date.now()}@example.com`);
  await page.getByLabel(/^Password/).fill("Str0ngPassw0rd!");
  await page.getByLabel(/Confirm password/).fill("Str0ngPassw0rd!");
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByRole("button", { name: "Create company" }).click();
  await expect(page.getByLabel(/Subdomain/)).toBeVisible();
  await expect(page.getByText("This subdomain is already taken").first()).toBeVisible();
});

test("unregistered company addresses show a not-found page", async ({ page }) => {
  await page.goto(urls.tenant("no-such-company-here"));
  await expect(page.getByRole("heading", { name: "Company not found" })).toBeVisible();
});

test("password reset by e-mail", async ({ page, request }) => {
  // Globex's admin is used only by this test and the tenant-isolation test (which signs in, not changes).
  const email = users.globex;
  await page.goto(`${urls.globex}/login`);
  await page.getByRole("link", { name: "Forgot your password?" }).click();
  const before = Date.now();
  await page.getByLabel("Email").fill(email);
  await page.getByRole("button", { name: "Send reset link" }).click();
  await expect(page.getByText(/If an account exists/)).toBeVisible();

  const mail = await latestEmailTo(request, email);
  expect(mail.subject).toBe("Reset your password");
  expect(Date.now() - before).toBeLessThan(60_000);
  // Set the same seeded password again so other tests keep working.
  await page.goto(linkFrom(mail.text));
  await page.getByLabel("New password", { exact: true }).fill(process.env.SEED_PASSWORD ?? "Welcome@2026");
  await page.getByLabel("Confirm new password").fill(process.env.SEED_PASSWORD ?? "Welcome@2026");
  await page.getByRole("button", { name: "Set new password" }).click();
  await expect(page.getByText(/password has been reset/)).toBeVisible();
  await login(page, email, urls.globex);
});

test("platform owner manages companies; deactivation blocks the company", async ({ browser }) => {
  // A throwaway company so deactivating it cannot disturb the other tests.
  const owner = await browser.newPage();
  const slug = `off${Date.now().toString(36)}`;
  const reg = await owner.request.post(`${urls.apex}/api/v1/auth/register-company`, {
    data: {
      company: { name: `Off ${slug}`, subdomain: slug, business_email: `hi@${slug}.example.com`, country: "IN", timezone: "Asia/Kolkata" },
      admin: { full_name: "Ola Off", email: `ola@${slug}.example.com`, password: "Str0ngPassw0rd!", confirm_password: "Str0ngPassw0rd!" },
    },
  });
  expect(reg.status()).toBe(201);

  await login(owner, users.platformOwner, urls.platform);
  await expect(owner.getByText("Companies", { exact: true }).first()).toBeVisible();
  await owner.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Companies" }).click();
  await owner.getByLabel("Search companies").fill(slug);
  await owner.getByRole("link", { name: `Off ${slug}` }).click();
  await expect(owner.getByText(`${slug}.`, { exact: false }).first()).toBeVisible();

  owner.once("dialog", (d) => d.accept());
  await owner.getByLabel(/Reason/).fill("E2E deactivation");
  await owner.getByRole("button", { name: "Deactivate company" }).click();
  await expect(owner.getByText(`Off ${slug} is now inactive.`)).toBeVisible();

  const visitor = await browser.newPage();
  await visitor.goto(`${urls.tenant(slug)}/login`);
  await expect(visitor.getByRole("heading", { name: "Account not active" })).toBeVisible();

  await owner.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Audit log" }).click();
  await expect(owner.getByRole("row").filter({ hasText: "platform.tenant_deactivated" }).first()).toBeVisible();

  // Company users cannot enter the console.
  const intruder = await browser.newPage();
  await intruder.goto(`${urls.platform}/login`);
  await intruder.getByLabel("Email").fill(users.companyAdmin);
  await intruder.getByLabel("Password").fill(process.env.SEED_PASSWORD ?? "Welcome@2026");
  await intruder.getByRole("button", { name: "Sign in" }).click();
  await expect(intruder.getByRole("alert")).toHaveText("Invalid email or password");
});
