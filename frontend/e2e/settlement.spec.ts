import { expect, test, type APIRequestContext } from "@playwright/test";

import { PASSWORD, login, urls, users } from "./helpers";

/**
 * Phase 3 loans, advances, arrears and Full & Final on the live stack (read-only, so the demo
 * data is not changed): the payroll admin reaches the loan, advance, arrears and settlement
 * screens; an employee can see only their own loans and settlement and is refused the
 * company-wide lists and reports.
 */
async function token(request: APIRequestContext, email: string): Promise<string> {
  const r = await request.post(`${urls.acme}/api/v1/auth/login`, { data: { email, password: PASSWORD } });
  expect(r.ok(), await r.text()).toBeTruthy();
  return (await r.json()).access_token as string;
}

test("payroll admin reaches loans, advances, arrears and Full & Final", async ({ page }) => {
  test.setTimeout(90_000);
  await login(page, users.payroll);
  for (const [path, heading] of [
    ["/loans", "Employee loans"],
    ["/advances", "Salary advances"],
    ["/payroll/arrears", "Salary arrears"],
    ["/settlements", "Exits and Full & Final"],
  ] as const) {
    await page.goto(`${urls.acme}${path}`);
    await expect(page.getByRole("heading", { name: heading, exact: true })).toBeVisible();
  }
});

test("employees see only their own loans and settlement", async ({ page, request }) => {
  test.setTimeout(90_000);
  const auth = { Authorization: `Bearer ${await token(request, users.employee)}` };
  for (const path of [
    "/api/v1/payroll/arrears",
    "/api/v1/settlements",
    "/api/v1/settlements/reports/loans",
    "/api/v1/settlements/policies",
  ]) {
    const r = await request.get(`${urls.acme}${path}`, { headers: auth });
    expect(r.status(), path).toBe(403);
  }
  for (const path of ["/api/v1/loans?mine=true", "/api/v1/advances?mine=true", "/api/v1/settlements/mine"]) {
    const r = await request.get(`${urls.acme}${path}`, { headers: auth });
    expect(r.ok(), `${path}: ${await r.text()}`).toBeTruthy();
  }

  await login(page, users.employee);
  await expect(page.getByRole("link", { name: "Full & Final" })).toHaveCount(0);
  await page.goto(`${urls.acme}/my-settlement`);
  await expect(page.getByRole("heading", { name: "My final settlement" })).toBeVisible();
});
