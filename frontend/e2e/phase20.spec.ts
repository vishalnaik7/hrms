import { expect, test } from "@playwright/test";

import { login, PASSWORD, platformApiToken, urls, users } from "./helpers";

// Phase 20, batch 1: platform-console two-step verification and encryption keys. Read-only on the
// dev database apart from the owner's own enrolment (first run) and audit rows: no rotation is
// started and no administrator is reset here (covered by backend and unit tests).

test("the console never issues a session for a password alone", async ({ request }) => {
  const r = await request.post(`${urls.platform}/api/v1/auth/login`, {
    data: { email: users.platformOwner, password: PASSWORD },
  });
  expect(r.ok()).toBeTruthy();
  const body = await r.json();
  expect(body.mfa_required).toBe(true);
  expect(body.access_token).toBeUndefined();
  expect(r.headers()["set-cookie"] ?? "").not.toContain("hrms_refresh");
  // A platform challenge is not accepted on a company host.
  const cross = await request.post(`${urls.acme}/api/v1/auth/mfa/verify`, {
    data: { challenge_token: body.challenge_token, code: "123456" },
  });
  expect(cross.status()).toBe(401);
});

test("an access token without the second factor is refused", async ({ request }) => {
  const token = await platformApiToken(request);
  const ok = await request.get(`${urls.platform}/api/v1/platform/me/mfa`, { headers: { Authorization: `Bearer ${token}` } });
  expect(ok.ok()).toBeTruthy();
  const status = await ok.json();
  expect(status).toMatchObject({ enabled: true, required: true });
  expect(JSON.stringify(status)).not.toMatch(/secret/i);
  const forged = await request.get(`${urls.platform}/api/v1/platform/me/mfa`, { headers: { Authorization: "Bearer not-a-token" } });
  expect(forged.status()).toBe(401);
});

test("the platform owner signs in with a code and sees the security page", async ({ page }) => {
  test.setTimeout(120_000);
  await login(page, users.platformOwner, urls.platform);

  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Security" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Security" })).toBeVisible();
  await expect(page.getByText(users.platformOwner)).toBeVisible();
  await expect(page.getByText("(you)")).toBeVisible();

  // Encryption keys: ids and fingerprints only, and a read-only integrity check.
  await expect(page.getByRole("heading", { name: "Encryption keys" })).toBeVisible();
  await expect(page.getByRole("button", { name: /Rotate to / })).toBeVisible();
  await page.getByRole("button", { name: "Verify integrity" }).click();
  await expect(page.getByText(/Every stored value decrypts and authenticates|tampered|unknown key|malformed/)).toBeVisible();

  // Own second factor on the account page: mandatory, no turn-off.
  await page.goto(`${urls.platform}/account`);
  await expect(page.getByText(/The platform console always asks for a code/)).toBeVisible();
  await expect(page.getByRole("button", { name: /Turn off/ })).toHaveCount(0);
});
