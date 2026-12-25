import { expect, test, type APIRequestContext } from "@playwright/test";

import { PASSWORD, login, urls, users } from "./helpers";

/**
 * Phase 2 statutory payroll on the live stack (read-only, so the demo data is not changed):
 * the payroll admin sees the compliance rules with verified templates and the warning that no
 * income-tax rule is approved; statutory profiles show identifiers masked; an employee has no
 * access to statutory data and sees that no tax estimate is available without an approved rule.
 */
async function token(request: APIRequestContext, email: string): Promise<string> {
  const r = await request.post(`${urls.acme}/api/v1/auth/login`, { data: { email, password: PASSWORD } });
  expect(r.ok(), await r.text()).toBeTruthy();
  return (await r.json()).access_token as string;
}

test("payroll admin sees compliance rules, verified templates and masked profiles", async ({ page }) => {
  test.setTimeout(60_000);
  await login(page, users.payroll);
  await page.goto(`${urls.acme}/payroll/statutory?tab=rules`);
  await expect(page.getByRole("heading", { name: "Statutory compliance" })).toBeVisible();
  await expect(page.getByText(/qualified Indian payroll compliance specialist/)).toBeVisible();
  await expect(page.getByRole("heading", { name: "Verified templates" })).toBeVisible();
  await expect(page.getByText(/wage ceiling ₹25,000/)).toBeVisible();
  await page.getByRole("tab", { name: "Employee profiles" }).click();
  await expect(page.getByRole("heading", { name: "Employee statutory profiles" })).toBeVisible();
  // Identifiers, where recorded, are only ever shown masked.
  await expect(page.locator("td.font-mono").filter({ hasText: /^[A-Z]{5}[0-9]{4}[A-Z]$/ })).toHaveCount(0);
});

test("employees cannot reach statutory data and get no tax estimate without an approved rule", async ({ page, request }) => {
  test.setTimeout(60_000);
  const auth = { Authorization: `Bearer ${await token(request, users.employee)}` };
  for (const path of ["/api/v1/payroll/compliance/rules", "/api/v1/payroll/statutory/profiles", "/api/v1/payroll/tax/annual?financial_year=2026-27"]) {
    const r = await request.get(`${urls.acme}${path}`, { headers: auth });
    expect(r.status(), path).toBe(403);
  }
  const est = await request.get(`${urls.acme}/api/v1/payroll/tax/calculations/me?financial_year=2026-27`, { headers: auth });
  expect(est.ok(), await est.text()).toBeTruthy();
  const body = await est.json();
  if (!body.available) expect(body.reason).toMatch(/No approved income-tax rule/);

  await login(page, users.employee);
  await expect(page.getByRole("link", { name: "Statutory compliance" })).toHaveCount(0);
});
