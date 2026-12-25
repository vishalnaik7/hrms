import { createHmac } from "node:crypto";

import { expect, test, type APIRequestContext } from "@playwright/test";

import { PASSWORD, login, signOut, urls, users, platformApiToken } from "./helpers";

/**
 * Phase 19 batch 4 on the live stack: two-step verification enrolled and used in the browser with a
 * real TOTP code, the bank salary file maker-checker, the GL journal preview, and receipts and
 * mileage for an employee. Everything written is undone afterwards (MFA turned off with a recovery
 * code, the bank file cancelled, the format archived, the receipt discarded).
 */

// --- RFC 6238 (SHA-1, 6 digits, 30 s), to act as the authenticator app ----------------------------

function base32(secret: string): Buffer {
  const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
  let bits = "";
  for (const ch of secret.replace(/=+$/, "").toUpperCase()) bits += alphabet.indexOf(ch).toString(2).padStart(5, "0");
  const bytes: number[] = [];
  for (let i = 0; i + 8 <= bits.length; i += 8) bytes.push(parseInt(bits.slice(i, i + 8), 2));
  return Buffer.from(bytes);
}

function totp(secret: string, step = Math.floor(Date.now() / 30_000)): string {
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(step));
  const digest = createHmac("sha1", base32(secret)).update(counter).digest();
  const offset = digest[digest.length - 1]! & 0x0f;
  return String((digest.readUInt32BE(offset) & 0x7fffffff) % 1_000_000).padStart(6, "0");
}

const nowStep = () => Math.floor(Date.now() / 30_000);

async function auth(request: APIRequestContext, email: string, base = urls.acme): Promise<Record<string, string>> {
  if (base === urls.platform) return { Authorization: `Bearer ${await platformApiToken(request, email)}` };
  const r = await request.post(`${base}/api/v1/auth/login`, { data: { email, password: PASSWORD } });
  expect(r.ok(), await r.text()).toBeTruthy();
  const body = await r.json();
  expect(body.mfa_required, `${email} unexpectedly needs a second factor`).toBeFalsy();
  return { Authorization: `Bearer ${body.access_token as string}` };
}

async function grantAddOn(request: APIRequestContext, feature: string, probe: string, email = users.companyAdmin): Promise<() => Promise<void>> {
  const who = await auth(request, email);
  if ((await request.get(`${urls.acme}${probe}`, { headers: who })).status() !== 403) return async () => {};
  const owner = await auth(request, users.platformOwner, urls.platform);
  const subs = await (await request.get(`${urls.platform}/api/v1/platform/subscriptions?q=acme`, { headers: owner })).json();
  const subId = subs.items.find((r: { tenant_slug: string }) => r.tenant_slug === "acme").subscription_id as string;
  const o = await request.post(`${urls.platform}/api/v1/platform/subscriptions/${subId}/overrides`, {
    headers: owner,
    data: { feature_key: feature, enabled: true, reason: "E2E Phase 19 batch 4", expires_at: new Date(Date.now() + 30 * 60_000).toISOString() },
  });
  expect(o.ok(), await o.text()).toBeTruthy();
  const id = (await o.json()).overrides.find((x: { feature_key: string; revoked_at: string | null }) => x.feature_key === feature && !x.revoked_at).id as string;
  return async () => {
    const r = await request.post(`${urls.platform}/api/v1/platform/subscriptions/${subId}/overrides/${id}/revoke`, { headers: owner, data: { reason: "E2E journey finished" } });
    expect(r.ok(), await r.text()).toBeTruthy();
  };
}

test("two-step verification: enrol in the browser, then sign-in needs a valid, unreplayed code", async ({ page, request }) => {
  test.setTimeout(180_000);
  let secret = "";
  let recovery: string[] = [];
  try {
    await login(page, users.employee);
    await page.goto(`${urls.acme}/account`);
    await page.getByRole("button", { name: "Set up", exact: true }).click();
    secret = (await page.locator("code").filter({ hasText: /^[A-Z2-7]{20,}$/ }).first().textContent())!.trim();
    expect(secret).toMatch(/^[A-Z2-7]{32}$/);
    await page.getByLabel("Code from the app").fill(totp(secret));
    await page.getByRole("button", { name: "Turn on" }).click();
    const codes = page.getByRole("list", { name: "Recovery codes" });
    await expect(codes).toBeVisible();
    recovery = (await codes.getByRole("listitem").allTextContents()).map((c) => c.trim());
    expect(recovery).toHaveLength(10);
    await page.getByRole("button", { name: "Done" }).click();
    await signOut(page);

    // Password alone is no longer enough.
    await page.goto(`${urls.acme}/login`);
    await page.getByLabel("Email").fill(users.employee);
    await page.getByLabel("Password").fill(PASSWORD);
    await page.getByRole("button", { name: "Sign in" }).click();
    await expect(page.getByRole("heading", { name: "Two-step verification" })).toBeVisible();
    // The code used for enrolment (and anything older) is refused: replay protection.
    const enrolStep = nowStep();
    await page.getByLabel("Verification code").fill(totp(secret, enrolStep - 1));
    await page.getByRole("button", { name: "Verify" }).click();
    await expect(page.getByText(/The code is not valid/)).toBeVisible();
    // Wait for a fresh time step, as a person would for the next code.
    await page.waitForTimeout(((enrolStep + 1) * 30_000 - Date.now()) + 1_000);
    await page.getByLabel("Verification code").fill(totp(secret));
    await page.getByRole("button", { name: "Verify" }).click();
    await expect(page.getByRole("heading", { level: 1 })).toContainText(/Welcome back|Dashboard/);
  } finally {
    await restoreEmployeeWithoutMfa(request, recovery);
  }
});

/**
 * Leave the demo employee without two-step verification. First the person turns it off
 * (one recovery code to sign in, another to confirm). If that is refused, for example
 * because repeated runs hit the 10-attempts-per-15-minutes limit, the company admin
 * resets it through the audited admin route.
 */
async function restoreEmployeeWithoutMfa(request: APIRequestContext, recovery: string[]): Promise<void> {
  if (recovery.length >= 2) {
    const r = await request.post(`${urls.acme}/api/v1/auth/login`, { data: { email: users.employee, password: PASSWORD } });
    const body = await r.json();
    if (!body.mfa_required) return;
    const v = await request.post(`${urls.acme}/api/v1/auth/mfa/verify`, { data: { challenge_token: body.challenge_token, code: recovery[0] } });
    if (v.ok()) {
      const headers = { Authorization: `Bearer ${(await v.json()).access_token as string}` };
      const d = await request.post(`${urls.acme}/api/v1/me/mfa/disable`, { headers, data: { password: PASSWORD, code: recovery[1] } });
      if (d.ok()) return;
    }
  }
  const admin = await auth(request, users.companyAdmin);
  const overview = await (await request.get(`${urls.acme}/api/v1/company/security/mfa`, { headers: admin })).json();
  const member = (overview.users as { user_id: string; email: string; enabled: boolean }[]).find((u) => u.email === users.employee);
  if (!member?.enabled) return;
  const reset = await request.post(`${urls.acme}/api/v1/company/security/mfa/users/${member.user_id}/reset`, {
    headers: admin,
    data: { reason: "E2E clean-up after the two-step verification journey" },
  });
  expect(reset.ok(), await reset.text()).toBeTruthy();
}

test("clean-up guard: the demo employee is left without two-step verification", async ({ request }) => {
  await restoreEmployeeWithoutMfa(request, []);
  const r = await request.post(`${urls.acme}/api/v1/auth/login`, { data: { email: users.employee, password: PASSWORD } });
  expect((await r.json()).mfa_required).toBeFalsy();
});

test("bank salary file: maker prepares, a different approver generates; GL preview checks balance", async ({ browser, request }) => {
  test.setTimeout(180_000);
  const revoke = await grantAddOn(request, "payroll.payroll_processing", "/api/v1/payroll/runs");
  const maker = await auth(request, users.payroll);
  let formatId: string | null = null;
  let fileId: string | null = null;
  try {
    const runs = (await (await request.get(`${urls.acme}/api/v1/payroll/runs`, { headers: maker })).json()).items as { id: string; status: string; period: { name: string } }[];
    const run = runs.find((r) => ["approved", "payment_processing", "paid"].includes(r.status));
    test.skip(!run, "The demo company has no approved payroll run to export");
    const f = await request.post(`${urls.acme}/api/v1/payroll/bank-file-formats`, {
      headers: maker,
      data: { name: `E2E bank ${Date.now()}`, columns: ["employee_code", "account_number", "routing_code", "amount", "value_date"], delimiter: ",", header: true, date_format: "%d/%m/%Y", decimals: 2 },
    });
    expect(f.status(), await f.text()).toBe(201);
    formatId = (await f.json()).id as string;

    const makerCtx = await browser.newContext();
    const mp = await makerCtx.newPage();
    await login(mp, users.payroll);
    await mp.goto(`${urls.acme}/payroll/bank-files`);
    await expect(mp.getByRole("heading", { name: "Bank salary files" })).toBeVisible();
    await mp.getByLabel("Approved payroll run").selectOption(run!.id);
    await mp.getByLabel("Format").selectOption(formatId);
    const tomorrow = new Date(Date.now() + 86_400_000).toISOString().slice(0, 10);
    await mp.getByLabel("Value date").fill(tomorrow);
    const prepared = mp.waitForResponse((r) => r.url().endsWith("/api/v1/payroll/bank-files") && r.request().method() === "POST");
    await mp.getByRole("button", { name: "Prepare for approval" }).click();
    const res = await prepared;
    if (res.status() === 409) {
      // Nobody in the run has a verified account or everyone is paid: shown, not forced.
      test.info().annotations.push({ type: "note", description: `prepare refused: ${(await res.json()).error.code}` });
      await makerCtx.close();
      return;
    }
    expect(res.status()).toBe(201);
    fileId = (await res.json()).id as string;
    const dialog = mp.getByRole("dialog");
    await expect(dialog.getByText(/This system does not send money/)).toBeVisible();
    await expect(dialog.getByText(/^••••\d{4}$/).first()).toBeVisible();
    await expect(dialog.getByRole("button", { name: "Approve and generate" })).toHaveCount(0);
    await makerCtx.close();

    const checkerCtx = await browser.newContext();
    const cp = await checkerCtx.newPage();
    await login(cp, users.companyAdmin);
    await cp.goto(`${urls.acme}/payroll/bank-files`);
    await cp.getByRole("button", { name: new RegExp((await res.json()).number as string) }).click();
    await cp.getByRole("dialog").getByRole("button", { name: "Approve and generate" }).click();
    await expect(cp.getByRole("dialog").getByText(/File validated/)).toBeVisible();

    await cp.goto(`${urls.acme}/payroll/gl`);
    await cp.getByLabel("Approved payroll run").selectOption(run!.id);
    await expect(cp.getByText(/Balanced|Not ready/).first()).toBeVisible();
    await checkerCtx.close();
  } finally {
    if (fileId) {
      const c = await request.post(`${urls.acme}/api/v1/payroll/bank-files/${fileId}/cancel`, { headers: maker, data: { reason: "E2E journey finished" } });
      expect(c.ok(), await c.text()).toBeTruthy();
    }
    if (formatId) {
      await request.put(`${urls.acme}/api/v1/payroll/bank-file-formats/${formatId}`, {
        headers: maker,
        data: { name: `E2E archived ${formatId.slice(0, 8)}`, columns: ["account_number", "routing_code", "amount"], delimiter: ",", header: true, date_format: "%Y-%m-%d", decimals: 2, status: "archived" },
      });
    }
    await revoke();
  }
});

test("receipts and mileage: a photo receipt is stored unverified and never read by a fake OCR", async ({ page, request }) => {
  test.setTimeout(120_000);
  const revoke = await grantAddOn(request, "expenses.expense_management", "/api/v1/expenses/claims", users.employee);
  try {
    await login(page, users.employee);
    await page.goto(`${urls.acme}/expenses/receipts`);
    await expect(page.getByRole("heading", { name: "Receipts", exact: true })).toBeVisible();
    // A 1x1 PNG: images need an OCR provider, and none is connected.
    const png = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC", "base64");
    await page.getByLabel("Receipt file").setInputFiles({ name: "taxi.png", mimeType: "image/png", buffer: png });
    const dialog = page.getByRole("dialog");
    await expect(dialog.getByText(/Photo receipts are not read automatically/)).toBeVisible();
    await expect(dialog.getByLabel("Amount")).toHaveValue("");
    await dialog.getByRole("button", { name: "Close", exact: true }).click();
    await expect(page.getByText("Unverified").first()).toBeVisible();
    await page.getByRole("button", { name: "Discard" }).first().click();

    await page.goto(`${urls.acme}/expenses/mileage`);
    await expect(page.getByRole("heading", { name: "Mileage", exact: true })).toBeVisible();
    await expect(page.getByText(/Your location is never tracked/)).toBeVisible();
  } finally {
    await revoke();
  }
});
