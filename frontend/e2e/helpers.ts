import { expect, type APIRequestContext, type Page } from "@playwright/test";

import { nextCode, savedSecret, saveSecret, totpAt, withPlatformLock } from "./platformMfa";

export const PASSWORD = process.env.SEED_PASSWORD ?? "Welcome@2026";

// Hosts are resolved exactly as in production: <slug>.<origin> for companies,
// admin.<origin> for the platform console and the bare origin for the public apex.
// Browsers resolve *.localhost to the loopback address.
export const ORIGIN = process.env.E2E_ORIGIN ?? "localhost:4173";
export const urls = {
  apex: `http://${ORIGIN}`,
  platform: `http://admin.${ORIGIN}`,
  acme: `http://acme.${ORIGIN}`,
  globex: `http://globex.${ORIGIN}`,
  tenant: (slug: string) => `http://${slug}.${ORIGIN}`,
};
export const MAILPIT_URL = process.env.MAILPIT_URL ?? "http://localhost:8025";

export const users = {
  companyAdmin: "admin@acme.example.com",
  hrAdmin: "hradmin@acme.example.com",
  hrExec: "hrexec@acme.example.com",
  manager: "manager@acme.example.com",
  payroll: "payroll@acme.example.com",
  employee: "employee@acme.example.com",
  globex: "admin@globex.example.com",
  platformOwner: "owner@platform.example.com",
};

export async function login(page: Page, email: string, base: string = urls.acme, password = PASSWORD) {
  if (base === urls.platform) return withPlatformLock(() => platformLogin(page, email, password));
  await page.goto(`${base}/login`);
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toContainText(/Welcome back|Dashboard|Platform overview/);
}

/** Phase 20: the console always asks for the second factor (enrolling it on the first sign-in). */
async function platformLogin(page: Page, email: string, password: string) {
  await page.goto(`${urls.platform}/login`);
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  const code = page.getByLabel("Verification code");
  await expect(code).toBeVisible();
  const enrol = page.getByRole("button", { name: "Turn on and sign in" });
  if (await enrol.isVisible()) {
    const secret = (await page.locator("code").first().textContent())!.trim();
    saveSecret(secret);
    await code.fill(totpAt(secret, Math.floor(Date.now() / 30_000)));
    await enrol.click();
    await page.getByRole("button", { name: /I have saved them/ }).click();
  } else {
    if (!savedSecret()) throw new Error("The platform owner is enrolled but no secret is saved: see e2e/platformMfa.ts");
    await code.fill(await nextCode());
    await page.getByRole("button", { name: "Verify" }).click();
  }
  await expect(page.getByRole("heading", { level: 1 })).toContainText(/Platform overview/);
}

/**
 * Phase 20: an API access token for the platform owner (password, then the second factor;
 * enrolling it on the very first sign-in).
 */
export async function platformApiToken(request: APIRequestContext, email: string = users.platformOwner, password = PASSWORD): Promise<string> {
  return withPlatformLock(async () => {
    const r = await request.post(`${urls.platform}/api/v1/auth/login`, { data: { email, password } });
    expect(r.ok(), await r.text()).toBeTruthy();
    const challenge = await r.json();
    expect(challenge.mfa_required, "the console must ask for a second factor").toBe(true);
    const token = challenge.challenge_token as string;
    if (challenge.kind === "setup") {
      const setup = await request.post(`${urls.platform}/api/v1/auth/mfa/setup`, { data: { challenge_token: token } });
      expect(setup.ok(), await setup.text()).toBeTruthy();
      const secret = (await setup.json()).secret as string;
      saveSecret(secret);
      const done = await request.post(`${urls.platform}/api/v1/auth/mfa/setup/confirm`, {
        data: { challenge_token: token, code: totpAt(secret, Math.floor(Date.now() / 30_000)) },
      });
      expect(done.ok(), await done.text()).toBeTruthy();
      return (await done.json()).session.access_token as string;
    }
    if (!savedSecret()) throw new Error("The platform owner is enrolled but no secret is saved: see e2e/platformMfa.ts");
    const ok = await request.post(`${urls.platform}/api/v1/auth/mfa/verify`, { data: { challenge_token: token, code: await nextCode() } });
    expect(ok.ok(), await ok.text()).toBeTruthy();
    return (await ok.json()).access_token as string;
  });
}

/** The newest message Mailpit captured for an address (polls until it arrives). */
export async function latestEmailTo(request: APIRequestContext, address: string): Promise<{ subject: string; text: string }> {
  let found: { ID: string } | undefined;
  await expect
    .poll(
      async () => {
        const r = await request.get(`${MAILPIT_URL}/api/v1/search`, { params: { query: `to:"${address}"` } });
        found = (await r.json()).messages?.[0];
        return !!found;
      },
      { timeout: 15_000 },
    )
    .toBe(true);
  const message = await (await request.get(`${MAILPIT_URL}/api/v1/message/${found!.ID}`)).json();
  return { subject: message.Subject, text: message.Text };
}

export function linkFrom(text: string): string {
  const match = text.match(/https?:\/\/\S+/);
  if (!match) throw new Error(`No link in e-mail:\n${text}`);
  return match[0];
}

/** Sign out through the profile menu in the top bar. */
export async function signOut(page: Page) {
  await page.getByRole("button", { name: "Your account" }).click();
  await page.getByRole("menuitem", { name: "Sign out" }).click();
}
