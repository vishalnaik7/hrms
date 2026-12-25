import { expect, test, type APIRequestContext } from "@playwright/test";

import { PASSWORD, login, urls, users, platformApiToken } from "./helpers";

/**
 * Phase 17 on the live stack. Read-only: the only writes attempted are ones the server must
 * refuse (a backdated organisation change, a tenant status change without a reason), so the
 * demo data stays as it is.
 */
async function token(request: APIRequestContext, base: string, email: string): Promise<string> {
  if (base === urls.platform) return platformApiToken(request, email);
  const r = await request.post(`${base}/api/v1/auth/login`, { data: { email, password: PASSWORD } });
  expect(r.ok(), await r.text()).toBeTruthy();
  return (await r.json()).access_token as string;
}

test("company admin sees attrition, org changes, privacy governance and workflow insights", async ({ page, request }) => {
  test.setTimeout(150_000);
  await login(page, users.companyAdmin);

  await page.goto(`${urls.acme}/analytics`);
  await expect(page.getByRole("heading", { name: "Attrition and retention" })).toBeVisible();
  await expect(page.getByText(/Retention/).first()).toBeVisible();

  await page.goto(`${urls.acme}/admin/org-changes`);
  await expect(page.getByRole("heading", { name: "Transfers & cost centres" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Organisation change history" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Save change" })).toBeDisabled();

  await page.goto(`${urls.acme}/admin/privacy`);
  await expect(page.getByRole("heading", { name: "Privacy & data governance" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Data classification" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Legal holds" })).toBeVisible();

  await page.goto(`${urls.acme}/workflows`);
  await page.getByRole("tab", { name: "Insights" }).click();
  await expect(page.getByRole("heading", { name: "Approval bottlenecks" })).toBeVisible();

  // A backdated change is refused and nothing is stored.
  const auth = { Authorization: `Bearer ${await token(request, urls.acme, users.companyAdmin)}` };
  const emps = await (await request.get(`${urls.acme}/api/v1/employees?page_size=1`, { headers: auth })).json();
  const before = await (await request.get(`${urls.acme}/api/v1/org/changes`, { headers: auth })).json();
  const r = await request.post(`${urls.acme}/api/v1/org/changes`, {
    headers: auth,
    data: { reason: "E2E backdated check", items: [{ employee_id: emps.items[0].id, effective_date: "2020-01-01", location_id: null }] },
  });
  expect(r.status(), await r.text()).toBe(422);
  const after = await (await request.get(`${urls.acme}/api/v1/org/changes`, { headers: auth })).json();
  expect(after.total).toBe(before.total);
});

test("employees cannot use the Phase 17 admin APIs and see no links to them", async ({ page, request }) => {
  test.setTimeout(90_000);
  const auth = { Authorization: `Bearer ${await token(request, urls.acme, users.employee)}` };
  for (const path of [
    "/api/v1/org/changes",
    "/api/v1/privacy/requests",
    "/api/v1/privacy/legal-holds",
    "/api/v1/privacy/classification",
    "/api/v1/workflows/insights",
    "/api/v1/workflows/bottlenecks",
  ]) {
    const res = await request.get(`${urls.acme}${path}`, { headers: auth });
    expect(res.status(), path).toBe(403);
  }
  // Cost centres are reference data like departments (org:read); changing them is not.
  expect((await request.get(`${urls.acme}/api/v1/org/cost-centers`, { headers: auth })).status()).toBe(200);
  const create = await request.post(`${urls.acme}/api/v1/org/cost-centers`, { headers: auth, data: { code: "E2E", name: "E2E" } });
  expect(create.status()).toBe(403);
  await login(page, users.employee);
  await expect(page.getByRole("link", { name: "Privacy & data governance" })).toHaveCount(0);
  await expect(page.getByRole("link", { name: /Org changes/ })).toHaveCount(0);
});

test("one company's token never reads another company's governance data", async ({ request }) => {
  const globex = { Authorization: `Bearer ${await token(request, urls.globex, users.globex)}` };
  for (const path of ["/api/v1/privacy/requests", "/api/v1/org/changes"]) {
    const res = await request.get(`${urls.acme}${path}`, { headers: globex });
    expect([401, 403, 404], path).toContain(res.status());
  }
});

test("platform owner sees tenant usage and history; a status change needs a reason", async ({ page, request }) => {
  test.setTimeout(120_000);
  const owner = { Authorization: `Bearer ${await token(request, urls.platform, users.platformOwner)}` };
  const list = await (await request.get(`${urls.platform}/api/v1/platform/tenants?q=acme`, { headers: owner })).json();
  const acme = list.items.find((t: { slug: string }) => t.slug === "acme");
  expect(acme).toBeTruthy();

  const usage = await request.get(`${urls.platform}/api/v1/platform/tenants/${acme.id}/usage`, { headers: owner });
  expect(usage.ok(), await usage.text()).toBeTruthy();
  const body = await usage.text();
  expect(body).not.toContain("@acme.example.com"); // counts and settings only, no people
  const refused = await request.patch(`${urls.platform}/api/v1/platform/tenants/${acme.id}/status`, { headers: owner, data: { status: "inactive" } });
  expect(refused.status()).toBe(422);
  const still = await (await request.get(`${urls.platform}/api/v1/platform/tenants/${acme.id}`, { headers: owner })).json();
  expect(still.status).toBe("active");

  const company = { Authorization: `Bearer ${await token(request, urls.acme, users.companyAdmin)}` };
  const blocked = await request.get(`${urls.platform}/api/v1/platform/tenants/${acme.id}/usage`, { headers: company });
  expect([401, 403, 404]).toContain(blocked.status());

  await login(page, users.platformOwner, urls.platform);
  await page.goto(`${urls.platform}/companies/${acme.id}`);
  await expect(page.getByRole("heading", { name: "Usage" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Health" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Administrative history" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Deactivate company" })).toBeDisabled();
});
