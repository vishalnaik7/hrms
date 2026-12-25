import { expect, test, type APIRequestContext } from "@playwright/test";

import { PASSWORD, login, urls, users } from "./helpers";

/**
 * Phase 11 on the live stack: the enterprise dashboard shows live sections with drill-down links;
 * a company admin adds an inbound integration (secret shown once), a correctly signed delivery is
 * accepted and a forged one rejected; an employee cannot open either page.
 */
async function token(request: APIRequestContext, email: string): Promise<string> {
  const r = await request.post(`${urls.acme}/api/v1/auth/login`, { data: { email, password: PASSWORD } });
  expect(r.ok(), await r.text()).toBeTruthy();
  return (await r.json()).access_token as string;
}

async function hmacHex(secret: string, message: string): Promise<string> {
  const key = await crypto.subtle.importKey("raw", new TextEncoder().encode(secret), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const sig = await crypto.subtle.sign("HMAC", key, new TextEncoder().encode(message));
  return [...new Uint8Array(sig)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

test("enterprise dashboard shows live sections with drill-down links", async ({ page }) => {
  test.setTimeout(60_000);
  await login(page, users.hrAdmin);
  await page.goto(`${urls.acme}/enterprise-dashboard`);
  await expect(page.getByRole("heading", { name: "Enterprise dashboard" })).toBeVisible();
  const headcount = page.getByRole("link", { name: /Current headcount: [\d,]+ — open records/ });
  await expect(headcount).toBeVisible();
  // Performance was "not available yet" in Phase 11; Phase 14 built it, so the section is live now.
  await expect(page.getByRole("heading", { name: "Performance", exact: true })).toBeVisible();
  await expect(page.getByText("This module is not available yet.")).toHaveCount(0);
  await headcount.click();
  await expect(page).toHaveURL(/\/employees/);
});

test("inbound integration: secret once, signed delivery accepted, forged rejected", async ({ page, request }) => {
  test.setTimeout(60_000);
  const name = `ATS ${Date.now().toString(36)}`;
  await login(page, users.companyAdmin);
  await page.goto(`${urls.acme}/admin/integrations`);
  await page.getByLabel("Provider").selectOption("inbound");
  await page.getByLabel("Name").fill(name);
  await page.getByRole("button", { name: "Add connection" }).click();
  const secretText = page.locator("code").first();
  await expect(secretText).toBeVisible();
  const secret = (await secretText.textContent())!.trim();
  const auth = { Authorization: `Bearer ${await token(request, users.companyAdmin)}` };
  const overview = await (await request.get(`${urls.acme}/api/v1/integrations`, { headers: auth })).json();
  const conn = overview.connections.find((c: { name: string }) => c.name === name);
  expect(JSON.stringify(overview)).not.toContain(secret);
  try {
    const body = JSON.stringify({ event_id: `e2e-${Date.now()}`, event: "candidate.synced" });
    const ts = Math.floor(Date.now() / 1000).toString();
    const sig = await hmacHex(secret, `${ts}.${body}`);
    const ok = await request.post(`${urls.acme}${conn.endpoint}`, {
      data: body,
      headers: { "Content-Type": "application/json", "X-CHCRM-Timestamp": ts, "X-CHCRM-Signature": `v1=${sig}` },
    });
    expect(ok.status()).toBe(202);
    const forged = await request.post(`${urls.acme}${conn.endpoint}`, {
      data: body,
      headers: { "Content-Type": "application/json", "X-CHCRM-Timestamp": ts, "X-CHCRM-Signature": `v1=${"0".repeat(64)}` },
    });
    expect(forged.status()).toBe(400);
    await page.reload();
    await expect(page.getByText(name)).toBeVisible();
  } finally {
    await request.delete(`${urls.acme}/api/v1/integrations/connections/${conn.id}`, { headers: auth });
  }
});

test("an employee cannot open the enterprise dashboard or integrations", async ({ page }) => {
  await login(page, users.employee);
  for (const path of ["/enterprise-dashboard", "/admin/integrations"]) {
    await page.goto(`${urls.acme}${path}`);
    await expect(page.getByRole("heading", { name: /Enterprise dashboard|Integrations/ })).toHaveCount(0);
  }
});
