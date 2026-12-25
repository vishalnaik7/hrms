import { createHmac } from "node:crypto";

import { expect, test, type APIRequestContext } from "@playwright/test";

import { PASSWORD, login, urls, users, platformApiToken } from "./helpers";

/**
 * Phase 19 batch 1 on the live stack: roster planning with manager approval, comp-off access,
 * biometric ingestion (signature, unmapped scans, retry) and the public career page. Writes are
 * kept small and closed afterwards (roster cancelled, device disabled, requisition closed, career
 * page settings restored). No punches are written to demo employees: punch creation from device
 * scans is covered by the backend integration tests.
 */
async function auth(request: APIRequestContext, email: string, base = urls.acme): Promise<Record<string, string>> {
  if (base === urls.platform) return { Authorization: `Bearer ${await platformApiToken(request, email)}` };
  const r = await request.post(`${base}/api/v1/auth/login`, { data: { email, password: PASSWORD } });
  expect(r.ok(), await r.text()).toBeTruthy();
  return { Authorization: `Bearer ${(await r.json()).access_token as string}` };
}

/** Grant a paid add-on to Acme for one test (audited, self-expiring platform override). */
async function grantAddOn(request: APIRequestContext, feature: string, probe: string): Promise<() => Promise<void>> {
  const admin = await auth(request, users.companyAdmin);
  if ((await request.get(`${urls.acme}${probe}`, { headers: admin })).status() !== 403) return async () => {};
  const owner = await auth(request, users.platformOwner, urls.platform);
  const subs = await (await request.get(`${urls.platform}/api/v1/platform/subscriptions?q=acme`, { headers: owner })).json();
  const subId = subs.items.find((r: { tenant_slug: string }) => r.tenant_slug === "acme").subscription_id as string;
  const o = await request.post(`${urls.platform}/api/v1/platform/subscriptions/${subId}/overrides`, {
    headers: owner,
    data: { feature_key: feature, enabled: true, reason: "E2E Phase 19 journey", expires_at: new Date(Date.now() + 30 * 60_000).toISOString() },
  });
  expect(o.ok(), await o.text()).toBeTruthy();
  const id = (await o.json()).overrides.find((x: { feature_key: string; revoked_at: string | null }) => x.feature_key === feature && !x.revoked_at).id as string;
  return async () => {
    const r = await request.post(`${urls.platform}/api/v1/platform/subscriptions/${subId}/overrides/${id}/revoke`, { headers: owner, data: { reason: "E2E journey finished" } });
    expect(r.ok(), await r.text()).toBeTruthy();
  };
}

const stamp = () => new Date().toISOString().replace(/\D/g, "").slice(0, 14);

test("roster: HR plans, manager approves and publishes, employee sees it, cancel withdraws it", async ({ page, request }) => {
  test.setTimeout(180_000);
  const hr = await auth(request, users.hrAdmin);
  const mgr = await auth(request, users.manager);
  const emp = await auth(request, users.employee);
  const me = await (await request.get(`${urls.acme}/api/v1/employees/me`, { headers: emp })).json();

  // Employees cannot plan; approvers cannot plan either.
  const body = { name: `E2E roster ${stamp()}`, period_start: "2031-03-03", period_end: "2031-03-09" };
  expect((await request.post(`${urls.acme}/api/v1/rosters`, { headers: emp, data: body })).status()).toBe(403);
  expect((await request.post(`${urls.acme}/api/v1/rosters`, { headers: mgr, data: body })).status()).toBe(403);
  const created = await request.post(`${urls.acme}/api/v1/rosters`, { headers: hr, data: body });
  expect(created.status(), await created.text()).toBe(201);
  const roster = await created.json();
  const day = "2031-03-05";
  const put = await request.put(`${urls.acme}/api/v1/rosters/${roster.id}/entries`, {
    headers: hr,
    // A rostered day off on a weekday: needs no shift template and is visible once published.
    data: { items: [{ employee_id: me.id, work_date: day, kind: "off" }], remove: [] },
  });
  expect(put.ok(), await put.text()).toBeTruthy();
  // Drafts never reach the employee's schedule.
  const before = await (await request.get(`${urls.acme}/api/v1/rosters/me?start=${day}&end=${day}`, { headers: emp })).json();
  expect(before[0].source).not.toBe("roster");
  const submitted = await request.post(`${urls.acme}/api/v1/rosters/${roster.id}/submit`, { headers: hr, data: {} });
  expect(submitted.ok(), await submitted.text()).toBeTruthy();

  // The manager approves in the UI.
  await login(page, users.manager);
  await page.goto(`${urls.acme}/rosters/${roster.id}`);
  await expect(page.getByRole("heading", { name: roster.name })).toBeVisible();
  await page.getByRole("button", { name: "Approve", exact: true }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Approve and publish" }).click();
  await expect(page.getByText("approved").first()).toBeVisible();

  const after = await (await request.get(`${urls.acme}/api/v1/rosters/me?start=${day}&end=${day}`, { headers: emp })).json();
  expect(after[0].source).toBe("roster");
  expect(after[0].is_working_day).toBe(false);
  // Clean up: cancelling withdraws the published shift.
  const cancel = await request.post(`${urls.acme}/api/v1/rosters/${roster.id}/cancel`, { headers: hr, data: { reason: "E2E clean-up" } });
  expect(cancel.ok(), await cancel.text()).toBeTruthy();
  const gone = await (await request.get(`${urls.acme}/api/v1/rosters/me?start=${day}&end=${day}`, { headers: emp })).json();
  expect(gone[0].source).not.toBe("roster");
  // Another company never sees it.
  const globex = await auth(request, users.globex, urls.globex);
  expect((await request.get(`${urls.globex}/api/v1/rosters/${roster.id}`, { headers: globex })).status()).toBe(404);
});

test("comp-off: employees cannot configure; claims follow the company switch", async ({ page, request }) => {
  test.setTimeout(120_000);
  const emp = await auth(request, users.employee);
  const settings = await (await request.get(`${urls.acme}/api/v1/comp-off/settings`, { headers: emp })).json();
  const put = await request.put(`${urls.acme}/api/v1/comp-off/settings`, {
    headers: emp,
    data: { enabled: true, validity_days: 90, half_day_minutes: 240, full_day_minutes: 480, request_window_days: 30 },
  });
  expect(put.status()).toBe(403);
  const claim = await request.post(`${urls.acme}/api/v1/comp-off/requests`, { headers: emp, data: { work_date: "2020-01-04", days: "1.0", reason: "E2E claim" } });
  if (!settings.enabled) expect((await claim.json()).error.code).toBe("comp_off_disabled");
  else expect(claim.status()).toBe(422); // outside the claim window: never credited
  await login(page, users.employee);
  await page.goto(`${urls.acme}/comp-off`);
  await expect(page.getByRole("heading", { name: "Compensatory off" })).toBeVisible();
  await expect(page.getByText(settings.enabled ? "Days you can claim" : "Comp-off is not enabled").first()).toBeVisible();
  await expect(page.getByRole("tab", { name: "Settings" })).toHaveCount(0);
});

test("biometric: signed ingestion, refused signatures, unmapped scans and retry", async ({ page, request }) => {
  test.setTimeout(150_000);
  const hr = await auth(request, users.hrAdmin);
  const emp = await auth(request, users.employee);
  expect((await request.get(`${urls.acme}/api/v1/biometric/devices`, { headers: emp })).status()).toBe(403);
  const providers = (await (await request.get(`${urls.acme}/api/v1/biometric/providers`, { headers: hr })).json()) as { key: string; live: boolean }[];
  const notConnected = providers.find((p) => !p.live);
  if (notConnected) {
    const refused = await request.post(`${urls.acme}/api/v1/biometric/devices`, { headers: hr, data: { name: "Vendor device", serial_number: `V-${stamp()}`, provider: notConnected.key } });
    expect((await refused.json()).error.code).toBe("provider_not_connected");
  }
  const serial = `E2E-${stamp()}`;
  const created = await request.post(`${urls.acme}/api/v1/biometric/devices`, { headers: hr, data: { name: "E2E gate", serial_number: serial, provider: "generic_push" } });
  expect(created.status(), await created.text()).toBe(201);
  const device = await created.json();
  const send = async (payload: unknown, secret = device.secret as string, ts = String(Math.floor(Date.now() / 1000))) => {
    const raw = JSON.stringify(payload);
    return request.post(`${urls.acme}/api/v1/biometric/ingest`, {
      headers: { "Content-Type": "application/json", "X-Device-Serial": serial, "X-CHCRM-Timestamp": ts, "X-CHCRM-Signature": `v1=${createHmac("sha256", secret).update(`${ts}.${raw}`).digest("hex")}` },
      data: raw,
    });
  };
  const code = `E2E${stamp().slice(-8)}`;
  const event = { events: [{ id: `log-${stamp()}`, user_code: code, time: new Date(Date.now() - 60_000).toISOString(), direction: "in" }] };
  // A wrong secret or a stale timestamp is refused without saying which.
  const bad = await send(event, "not-the-secret");
  expect(bad.status()).toBe(401);
  const stale = await send(event, device.secret, String(Math.floor(Date.now() / 1000) - 3600));
  expect(stale.status()).toBe(401);
  const ok = await send(event);
  expect(ok.ok(), await ok.text()).toBeTruthy();
  expect((await ok.json()).accepted).toBe(1);
  // The same event again is a duplicate, never a second scan.
  expect((await (await send(event)).json()).duplicates).toBe(1);
  const events = await (await request.get(`${urls.acme}/api/v1/biometric/events?device_id=${device.id}`, { headers: hr })).json();
  expect(events.items[0].status).toBe("unmapped");
  const retry = await request.post(`${urls.acme}/api/v1/biometric/events/retry`, { headers: hr, data: { event_ids: [events.items[0].id] } });
  expect(retry.ok(), await retry.text()).toBeTruthy();
  const again = await (await request.get(`${urls.acme}/api/v1/biometric/events?device_id=${device.id}`, { headers: hr })).json();
  expect(again.items[0].status).toBe("unmapped"); // still no mapping: no punch is invented

  await login(page, users.hrAdmin);
  await page.goto(`${urls.acme}/attendance/biometric`);
  await expect(page.getByRole("heading", { name: "Biometric devices" })).toBeVisible();
  await expect(page.getByText(serial, { exact: false })).toBeVisible();
  await page.getByRole("tab", { name: "Scan events" }).click();
  await expect(page.getByText(code).first()).toBeVisible();
  // Clean up: disable the device; a disabled device cannot send.
  const off = await request.patch(`${urls.acme}/api/v1/biometric/devices/${device.id}`, { headers: hr, data: { status: "disabled" } });
  expect(off.ok(), await off.text()).toBeTruthy();
  expect((await send({ events: [{ ...event.events[0], id: `log-x-${stamp()}` }] })).status()).toBe(401);
});

test("career page: public listing, application with consent and status check; no cross-company access", async ({ page, request }) => {
  test.setTimeout(240_000);
  const revoke = await grantAddOn(request, "recruitment.candidate_management", "/api/v1/recruitment/careers/settings");
  const hr = await auth(request, users.hrAdmin);
  const exec = await auth(request, users.hrExec);
  const previous = await (await request.get(`${urls.acme}/api/v1/recruitment/careers/settings`, { headers: hr })).json();
  let reqId: string | null = null;
  try {
    const emp = await auth(request, users.employee);
    expect((await request.put(`${urls.acme}/api/v1/recruitment/careers/settings`, { headers: emp, data: { enabled: true } })).status()).toBe(403);
    const saved = await request.put(`${urls.acme}/api/v1/recruitment/careers/settings`, {
      headers: hr,
      data: { enabled: true, headline: previous.headline ?? "Work at Acme", intro: previous.intro, privacy_notice: previous.privacy_notice ?? "E2E: applications are kept for 12 months.", min_fill_seconds: 2 },
    });
    expect(saved.ok(), await saved.text()).toBeTruthy();
    const title = `E2E Careers Role ${stamp()}`;
    const r = await request.post(`${urls.acme}/api/v1/recruitment/requisitions`, { headers: exec, data: { title, description: "Public E2E role", vacancies: 1 } });
    expect(r.status(), await r.text()).toBe(201);
    reqId = (await r.json()).id as string;
    for (const [who, action] of [[exec, "submit"], [hr, "approve"], [exec, "publish"]] as const) {
      const a = await request.post(`${urls.acme}/api/v1/recruitment/requisitions/${reqId}/${action}`, { headers: who, data: {} });
      expect(a.ok(), `${action}: ${await a.text()}`).toBeTruthy();
    }
    // Another company's host never shows this job.
    expect((await request.get(`${urls.globex}/api/v1/careers/jobs/${reqId}`)).status()).toBe(404);
    const listed = await (await request.get(`${urls.acme}/api/v1/careers/jobs?q=${encodeURIComponent(title)}`)).json();
    expect(listed.items).toHaveLength(1);
    expect(Object.keys(listed.items[0])).not.toContain("hiring_manager_id");

    await page.goto(`${urls.acme}/careers`);
    await page.getByRole("link", { name: title }).click();
    await expect(page.getByRole("heading", { name: title })).toBeVisible();
    const email = `e2e.applicant.${stamp()}@example.org`;
    await page.getByLabel(/^First name/).fill("Asha");
    await page.getByLabel(/^Last name/).fill("Applicant");
    await page.getByLabel(/^E-mail/).fill(email);
    await page.getByLabel(/^Resume/).setInputFiles({ name: "cv.pdf", mimeType: "application/pdf", buffer: Buffer.from("%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF") });
    await expect(page.getByRole("button", { name: "Send application" })).toBeDisabled();
    await page.getByLabel(/I have read the privacy notice/).check();
    await page.waitForTimeout(2_500); // the minimum fill time
    await page.getByRole("button", { name: "Send application" }).click();
    const ref = page.getByText(/^CH-[0-9A-F]{10}$/);
    await expect(ref).toBeVisible();
    const reference = (await ref.textContent())!.trim();
    const tokenText = (await page.locator("p.font-mono").last().textContent())!.trim();
    const status = await request.post(`${urls.acme}/api/v1/careers/status`, { data: { reference, token: tokenText } });
    expect(status.ok(), await status.text()).toBeTruthy();
    expect((await status.json()).status).toBe("received");
    expect((await request.post(`${urls.acme}/api/v1/careers/status`, { data: { reference, token: "x".repeat(24) } })).status()).toBe(404);
  } finally {
    if (reqId) await request.post(`${urls.acme}/api/v1/recruitment/requisitions/${reqId}/close`, { headers: hr, data: {} });
    await request.put(`${urls.acme}/api/v1/recruitment/careers/settings`, {
      headers: hr,
      data: { enabled: previous.enabled, headline: previous.headline, intro: previous.intro, privacy_notice: previous.privacy_notice ?? (previous.enabled ? "" : null), min_fill_seconds: previous.min_fill_seconds },
    });
    await revoke();
  }
});
