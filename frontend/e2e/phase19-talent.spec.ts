import { createHmac } from "node:crypto";

import { expect, test, type APIRequestContext } from "@playwright/test";

import { PASSWORD, login, urls, users, platformApiToken } from "./helpers";

/**
 * Phase 19 batch 2 on the live stack: job board feed with tracked apply links, signed ATS
 * import, succession maker-checker in the UI, and access to the 9-box and career path pages.
 * Writes are kept small and closed afterwards (channel and connection disabled, requisition
 * closed, career page settings restored, nomination withdrawn and role archived). No vendor job
 * board or ATS is contacted: only the live feed and the signed webhook are exercised.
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
    data: { feature_key: feature, enabled: true, reason: "E2E Phase 19 batch 2", expires_at: new Date(Date.now() + 30 * 60_000).toISOString() },
  });
  expect(o.ok(), await o.text()).toBeTruthy();
  const id = (await o.json()).overrides.find((x: { feature_key: string; revoked_at: string | null }) => x.feature_key === feature && !x.revoked_at).id as string;
  return async () => {
    const r = await request.post(`${urls.platform}/api/v1/platform/subscriptions/${subId}/overrides/${id}/revoke`, { headers: owner, data: { reason: "E2E journey finished" } });
    expect(r.ok(), await r.text()).toBeTruthy();
  };
}

const stamp = () => new Date().toISOString().replace(/\D/g, "").slice(0, 14);

test("job boards and ATS: private feed with tracked links, signed ATS import, no cross-company access", async ({ page, browser, request }) => {
  test.setTimeout(240_000);
  const revoke = await grantAddOn(request, "recruitment.candidate_management", "/api/v1/recruitment/careers/settings");
  const hr = await auth(request, users.hrAdmin);
  const exec = await auth(request, users.hrExec);
  const previous = await (await request.get(`${urls.acme}/api/v1/recruitment/careers/settings`, { headers: hr })).json();
  let reqId: string | null = null;
  let channelId: string | null = null;
  let connectionId: string | null = null;
  try {
    const saved = await request.put(`${urls.acme}/api/v1/recruitment/careers/settings`, {
      headers: hr,
      data: { enabled: true, headline: previous.headline ?? "Work at Acme", intro: previous.intro, privacy_notice: previous.privacy_notice ?? "E2E: applications are kept for 12 months.", min_fill_seconds: previous.min_fill_seconds ?? 3 },
    });
    expect(saved.ok(), await saved.text()).toBeTruthy();
    const title = `E2E Feed Role ${stamp()}`;
    const r = await request.post(`${urls.acme}/api/v1/recruitment/requisitions`, { headers: exec, data: { title, description: "Feed E2E role", vacancies: 1 } });
    expect(r.status(), await r.text()).toBe(201);
    reqId = (await r.json()).id as string;
    for (const [who, action] of [[exec, "submit"], [hr, "approve"], [exec, "publish"]] as const) {
      const a = await request.post(`${urls.acme}/api/v1/recruitment/requisitions/${reqId}/${action}`, { headers: who, data: {} });
      expect(a.ok(), `${action}: ${await a.text()}`).toBeTruthy();
    }

    // A recruiter adds the feed channel in the UI; named boards are offered as not connected.
    await login(page, users.hrExec);
    await page.goto(`${urls.acme}/recruitment/job-boards`);
    await expect(page.getByRole("heading", { name: "Job boards" })).toBeVisible();
    await page.getByRole("button", { name: "Add channel" }).click();
    await expect(page.getByRole("option", { name: /LinkedIn Jobs \(not connected\)/ })).toBeDisabled();
    const channelName = `E2E feed ${stamp()}`;
    await page.getByLabel(/^Name/).fill(channelName);
    await page.getByRole("dialog").getByRole("button", { name: "Add channel" }).click();
    const feedUrl = await page.getByLabel("XML feed URL").inputValue();
    const token = feedUrl.split("/").pop()!.replace(/\.xml$/, "");
    await page.getByRole("button", { name: "I have saved it" }).click();
    const channels = await (await request.get(`${urls.acme}/api/v1/recruitment/job-boards/channels`, { headers: exec })).json();
    channelId = channels.find((c: { name: string }) => c.name === channelName).id as string;
    expect(JSON.stringify(channels)).not.toContain(token); // the token is never listed again

    const feed = async (host = urls.acme) => request.get(`${host}/api/v1/job-feeds/${token}.json`);
    expect(((await (await feed()).json()).jobs as { title: string }[]).map((j) => j.title)).not.toContain(title);
    const posted = await request.post(`${urls.acme}/api/v1/recruitment/job-boards/requisitions/${reqId}/postings`, { headers: exec, data: { channel_ids: [channelId] } });
    expect(posted.ok(), await posted.text()).toBeTruthy();
    const job = ((await (await feed()).json()).jobs as { title: string; url: string }[]).find((j) => j.title === title)!;
    expect(job.url).toContain(`/careers/jobs/${reqId}?ch=${channelId}`);
    expect(Object.keys(job)).not.toContain("hiring_manager_id");
    const xml = await request.get(`${urls.acme}/api/v1/job-feeds/${token}.xml`);
    expect(xml.headers()["content-type"]).toContain("application/xml");
    expect(await xml.text()).toContain(title);
    expect((await feed(urls.globex)).status()).toBe(404);
    expect((await request.get(`${urls.acme}/api/v1/job-feeds/${"x".repeat(32)}.json`)).status()).toBe(404);

    // ATS: the signed webhook imports a candidate; bad signatures and other hosts are refused.
    const emp = await auth(request, users.employee);
    expect((await request.get(`${urls.acme}/api/v1/recruitment/ats/connections`, { headers: emp })).status()).toBe(403);
    expect((await request.get(`${urls.acme}/api/v1/recruitment/ats/connections`, { headers: exec })).status()).toBe(403);
    const created = await request.post(`${urls.acme}/api/v1/recruitment/ats/connections`, { headers: hr, data: { provider: "generic_webhook", name: `E2E ATS ${stamp()}`, source_label: null } });
    expect(created.status(), await created.text()).toBe(201);
    const conn = await created.json();
    connectionId = conn.id as string;
    const email = `e2e.ats.${stamp()}@example.org`;
    const deliver = async (eventId: string, secret = conn.secret as string, host = urls.acme) => {
      const raw = JSON.stringify({ event_id: eventId, event: "candidate.upserted", data: { candidate: { first_name: "Ats", last_name: "Import", email } } });
      const ts = String(Math.floor(Date.now() / 1000));
      return request.post(`${host}/api/v1/ats/inbound/${connectionId}`, {
        headers: { "Content-Type": "application/json", "X-CHCRM-Timestamp": ts, "X-CHCRM-Signature": `v1=${createHmac("sha256", secret).update(`${ts}.${raw}`).digest("hex")}` },
        data: raw,
      });
    };
    expect((await deliver("e2e-1", "wrong-secret")).status()).toBe(401);
    // Another company's host: refused (401, or 403 when that company has no recruitment add-on).
    expect([401, 403]).toContain((await deliver("e2e-1", conn.secret, urls.globex)).status());
    const ok = await deliver("e2e-1");
    expect(ok.ok(), await ok.text()).toBeTruthy();
    expect((await ok.json()).status).toBe("processed");
    expect(await (await deliver("e2e-1")).json()).toEqual({ status: "duplicate" });

    const hrPage = await (await browser.newContext()).newPage();
    await login(hrPage, users.hrAdmin);
    await hrPage.goto(`${urls.acme}/recruitment/ats`);
    await expect(hrPage.getByRole("heading", { name: "ATS integrations" })).toBeVisible();
    await hrPage.getByRole("button", { name: new RegExp(conn.name) }).click();
    await expect(hrPage.getByText(email)).toBeVisible();
    await hrPage.context().close();
  } finally {
    if (connectionId) await request.patch(`${urls.acme}/api/v1/recruitment/ats/connections/${connectionId}`, { headers: hr, data: { status: "disabled" } });
    if (channelId) await request.patch(`${urls.acme}/api/v1/recruitment/job-boards/channels/${channelId}`, { headers: hr, data: { status: "disabled" } });
    if (reqId) await request.post(`${urls.acme}/api/v1/recruitment/requisitions/${reqId}/close`, { headers: hr, data: {} });
    await request.put(`${urls.acme}/api/v1/recruitment/careers/settings`, {
      headers: hr,
      data: { enabled: previous.enabled, headline: previous.headline, intro: previous.intro, privacy_notice: previous.privacy_notice ?? (previous.enabled ? "" : null), min_fill_seconds: previous.min_fill_seconds },
    });
    await revoke();
  }
});

test("succession: HR nominates, another admin approves in the UI, nobody approves their own", async ({ page, request }) => {
  test.setTimeout(180_000);
  const hr = await auth(request, users.hrAdmin);
  const admin = await auth(request, users.companyAdmin);
  const emp = await auth(request, users.employee);
  const mgr = await auth(request, users.manager);
  for (const who of [emp, mgr]) expect((await request.get(`${urls.acme}/api/v1/succession/roles`, { headers: who })).status()).toBe(403);
  const me = await (await request.get(`${urls.acme}/api/v1/employees/me`, { headers: emp })).json();
  const title = `E2E Critical Role ${stamp()}`;
  const created = await request.post(`${urls.acme}/api/v1/succession/roles`, { headers: hr, data: { title, criticality: "high", vacancy_risk: "high", notes: "E2E" } });
  expect(created.status(), await created.text()).toBe(201);
  const role = await created.json();
  let nominationId: string | null = null;
  try {
    expect(role.at_risk).toBe(true);
    const nominated = await request.post(`${urls.acme}/api/v1/succession/roles/${role.id}/nominations`, {
      headers: hr,
      data: { employee_id: me.id, readiness: "one_to_two_years", rationale: "E2E: leads the weekly release", development_plan: null },
    });
    expect(nominated.status(), await nominated.text()).toBe(201);
    nominationId = (await nominated.json()).nominations[0].id as string;
    const own = await request.post(`${urls.acme}/api/v1/succession/nominations/${nominationId}/decide`, { headers: hr, data: { approve: true } });
    expect(own.status()).toBe(403);
    expect((await own.json()).error.code).toBe("self_approval");

    await login(page, users.companyAdmin);
    await page.goto(`${urls.acme}/succession`);
    await expect(page.getByRole("heading", { name: "Succession planning" })).toBeVisible();
    await page.getByRole("button", { name: new RegExp(title) }).click();
    await page.getByRole("button", { name: "Approve", exact: true }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Approve" }).click();
    await expect(page.getByText("approved", { exact: true })).toBeVisible();
    const detail = await (await request.get(`${urls.acme}/api/v1/succession/roles/${role.id}`, { headers: admin })).json();
    expect(detail.nominations[0].status).toBe("approved");
    // The plan changes nothing about the employee.
    const after = await (await request.get(`${urls.acme}/api/v1/employees/me`, { headers: emp })).json();
    expect(after.designation_id ?? null).toBe(me.designation_id ?? null);
  } finally {
    if (nominationId) await request.post(`${urls.acme}/api/v1/succession/nominations/${nominationId}/withdraw`, { headers: hr, data: { reason: "E2E clean-up" } });
    await request.put(`${urls.acme}/api/v1/succession/roles/${role.id}`, { headers: hr, data: { title, criticality: "high", vacancy_risk: "high", notes: "E2E", status: "archived" } });
  }
});

test("9-box and career paths: who can see what", async ({ page, browser, request }) => {
  test.setTimeout(120_000);
  const emp = await auth(request, users.employee);
  const mgr = await auth(request, users.manager);
  const globex = await auth(request, users.globex, urls.globex);
  expect((await request.get(`${urls.acme}/api/v1/talent/cycles`, { headers: emp })).status()).toBe(403);
  const cycles = await request.get(`${urls.acme}/api/v1/talent/cycles`, { headers: mgr });
  expect(cycles.ok(), await cycles.text()).toBeTruthy();
  for (const c of (await cycles.json()) as { id: string }[]) {
    // Another company never reaches this company's grid; the manager never sees themselves.
    expect((await request.get(`${urls.globex}/api/v1/talent/cycles/${c.id}/grid`, { headers: globex })).status()).toBe(404);
    const grid = await (await request.get(`${urls.acme}/api/v1/talent/cycles/${c.id}/grid`, { headers: mgr })).json();
    const me = await (await request.get(`${urls.acme}/api/v1/employees/me`, { headers: mgr })).json();
    expect([...grid.placed, ...grid.not_placed].map((p: { employee_id: string }) => p.employee_id)).not.toContain(me.id);
  }
  const mine = await request.get(`${urls.acme}/api/v1/career-paths/me`, { headers: emp });
  expect(mine.ok(), await mine.text()).toBeTruthy();
  expect((await mine.json()).note).toContain("Guidance only");
  expect((await request.get(`${urls.acme}/api/v1/career-paths`, { headers: emp })).status()).toBe(403);

  await login(page, users.employee);
  await page.goto(`${urls.acme}/career-paths`);
  await expect(page.getByRole("heading", { name: "Career paths" })).toBeVisible();
  await expect(page.getByRole("tab", { name: "My next steps" })).toBeVisible();
  await expect(page.getByRole("tab", { name: "Manage paths" })).toHaveCount(0);
  const managerPage = await (await browser.newContext()).newPage();
  await login(managerPage, users.manager);
  await managerPage.goto(`${urls.acme}/talent`);
  await expect(managerPage.getByRole("heading", { name: "9-box talent review" })).toBeVisible();
  await managerPage.context().close();
});
