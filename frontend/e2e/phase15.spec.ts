import { expect, test, type APIRequestContext } from "@playwright/test";

import { PASSWORD, login, urls, users, platformApiToken } from "./helpers";

/**
 * Phase 15 on the live stack. Read-only apart from one audit verification (which records an
 * "audit.verified" entry): no flag, incident, retention or notification setting is changed, so
 * the demo data stays as it is.
 */
async function token(request: APIRequestContext, base: string, email: string): Promise<string> {
  if (base === urls.platform) return platformApiToken(request, email);
  const r = await request.post(`${base}/api/v1/auth/login`, { data: { email, password: PASSWORD } });
  expect(r.ok(), await r.text()).toBeTruthy();
  return (await r.json()).access_token as string;
}

test("company admin reaches operations, audit integrity, notification settings and the integration catalogue", async ({ page }) => {
  test.setTimeout(120_000);
  await login(page, users.companyAdmin);

  await page.goto(`${urls.acme}/admin/operations`);
  await expect(page.getByRole("heading", { name: "Operations", exact: true })).toBeVisible();
  await expect(page.getByText("Run success rate")).toBeVisible();
  await expect(page.getByText("Pending approvals")).toBeVisible();

  await page.goto(`${urls.acme}/admin/audit`);
  await expect(page.getByRole("heading", { name: "Audit log", exact: true })).toBeVisible();
  await expect(page.getByText("Retention and integrity")).toBeVisible();
  await page.getByLabel("Category").selectOption("authentication");
  await expect(page.getByRole("button", { name: /Export CSV/ })).toBeVisible();
  await page.getByRole("button", { name: "Verify integrity" }).click();
  await expect(page.getByText(/sealed range\(s\)|problem\(s\) found/)).toBeVisible();

  await page.goto(`${urls.acme}/admin/notifications`);
  await expect(page.getByRole("heading", { name: "Notification settings" })).toBeVisible();
  await expect(page.getByText("Everything else")).toBeVisible();

  await page.goto(`${urls.acme}/admin/integrations`);
  await page.getByRole("tab", { name: "Catalogue" }).click();
  await expect(page.getByText("Through signed webhooks").first()).toBeVisible();
  await page.getByRole("tab", { name: "Delivery log" }).click();
  await expect(page.getByRole("heading", { name: "All deliveries" })).toBeVisible();
});

test("employees cannot use the new admin APIs and see no admin links", async ({ page, request }) => {
  test.setTimeout(90_000);
  const auth = { Authorization: `Bearer ${await token(request, urls.acme, users.employee)}` };
  for (const [method, path] of [
    ["GET", "/api/v1/operations/overview"],
    ["GET", "/api/v1/operations/overview.csv"],
    ["GET", "/api/v1/audit-logs/export.csv"],
    ["GET", "/api/v1/notifications/company-settings"],
    ["GET", "/api/v1/integrations/deliveries"],
    ["POST", "/api/v1/audit/verify"],
  ] as const) {
    const r = method === "GET" ? await request.get(`${urls.acme}${path}`, { headers: auth }) : await request.post(`${urls.acme}${path}`, { headers: auth });
    expect(r.status(), path).toBe(403);
  }
  const incidents = await request.get(`${urls.acme}/api/v1/incidents/active`, { headers: auth });
  expect(incidents.ok()).toBeTruthy();

  await login(page, users.employee);
  await expect(page.getByRole("link", { name: "Operations" })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Notification settings" })).toHaveCount(0);
});

test("platform owner sees operations, switches and incidents; company tokens are refused there", async ({ page, request }) => {
  test.setTimeout(120_000);
  const company = { Authorization: `Bearer ${await token(request, urls.acme, users.companyAdmin)}` };
  for (const path of ["/api/v1/platform/operations", "/api/v1/platform/flags", "/api/v1/platform/incidents"]) {
    const r = await request.get(`${urls.platform}${path}`, { headers: company });
    expect([401, 403, 404], path).toContain(r.status());
  }
  const owner = { Authorization: `Bearer ${await token(request, urls.platform, users.platformOwner)}` };
  const ops = await request.get(`${urls.platform}/api/v1/platform/operations?days=7`, { headers: owner });
  expect(ops.ok(), await ops.text()).toBeTruthy();
  const body = await ops.text();
  expect(body).not.toContain("@acme.example.com"); // counts only, no employee or user records

  await login(page, users.platformOwner, urls.platform);
  for (const [path, heading] of [
    ["/operations", "Operations"],
    ["/flags", "Feature switches"],
    ["/incidents", "Incidents"],
  ] as const) {
    await page.goto(`${urls.platform}${path}`);
    await expect(page.getByRole("heading", { name: heading, exact: true })).toBeVisible();
  }
  await expect(page.getByText("email_delivery")).toHaveCount(0); // not on the incidents page
  await page.goto(`${urls.platform}/flags`);
  await expect(page.getByText("email_delivery")).toBeVisible();
});
