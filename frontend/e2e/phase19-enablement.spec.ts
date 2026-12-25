import { expect, test, type APIRequestContext } from "@playwright/test";

import { PASSWORD, login, urls, users, platformApiToken } from "./helpers";

/**
 * Phase 19 batch 3 on the live stack: a learning path with a graded assessment taken in the UI,
 * the HR helpdesk with a confidential topic and internal notes, and an HR letter that needs
 * independent approval before it is issued and downloaded. Writes are small and closed afterwards
 * (path and course archived, ticket withdrawn, topic deactivated, template archived); issued
 * letters are records and are kept.
 */
async function auth(request: APIRequestContext, email: string, base = urls.acme): Promise<Record<string, string>> {
  if (base === urls.platform) return { Authorization: `Bearer ${await platformApiToken(request, email)}` };
  const r = await request.post(`${base}/api/v1/auth/login`, { data: { email, password: PASSWORD } });
  expect(r.ok(), await r.text()).toBeTruthy();
  return { Authorization: `Bearer ${(await r.json()).access_token as string}` };
}

async function grantAddOn(request: APIRequestContext, feature: string, probe: string): Promise<() => Promise<void>> {
  const admin = await auth(request, users.companyAdmin);
  if ((await request.get(`${urls.acme}${probe}`, { headers: admin })).status() !== 403) return async () => {};
  const owner = await auth(request, users.platformOwner, urls.platform);
  const subs = await (await request.get(`${urls.platform}/api/v1/platform/subscriptions?q=acme`, { headers: owner })).json();
  const subId = subs.items.find((r: { tenant_slug: string }) => r.tenant_slug === "acme").subscription_id as string;
  const o = await request.post(`${urls.platform}/api/v1/platform/subscriptions/${subId}/overrides`, {
    headers: owner,
    data: { feature_key: feature, enabled: true, reason: "E2E Phase 19 batch 3", expires_at: new Date(Date.now() + 30 * 60_000).toISOString() },
  });
  expect(o.ok(), await o.text()).toBeTruthy();
  const id = (await o.json()).overrides.find((x: { feature_key: string; revoked_at: string | null }) => x.feature_key === feature && !x.revoked_at).id as string;
  return async () => {
    const r = await request.post(`${urls.platform}/api/v1/platform/subscriptions/${subId}/overrides/${id}/revoke`, { headers: owner, data: { reason: "E2E journey finished" } });
    expect(r.ok(), await r.text()).toBeTruthy();
  };
}

const stamp = () => new Date().toISOString().replace(/\D/g, "").slice(0, 14);

test("learning path: the learner takes a graded assessment that completes the course", async ({ page, request }) => {
  test.setTimeout(180_000);
  const revoke = await grantAddOn(request, "learning.training_management", "/api/v1/learning/paths");
  const hr = await auth(request, users.hrAdmin);
  const s = stamp();
  let courseId: string | null = null;
  let pathId: string | null = null;
  try {
    const c = await request.post(`${urls.acme}/api/v1/learning/courses`, { headers: hr, data: { title: `E2E Security basics ${s}`, status: "published" } });
    expect(c.status(), await c.text()).toBe(201);
    courseId = (await c.json()).id as string;
    const a = await request.put(`${urls.acme}/api/v1/learning/courses/${courseId}/assessment`, {
      headers: hr,
      data: {
        title: "Check",
        pass_mark: 100,
        max_attempts: 2,
        status: "published",
        questions: [{ kind: "single", prompt: "Which port does HTTPS use by default?", options: [{ id: "a", text: "80" }, { id: "b", text: "443" }], correct: ["b"] }],
      },
    });
    expect(a.ok(), await a.text()).toBeTruthy();
    const p = await request.post(`${urls.acme}/api/v1/learning/paths`, { headers: hr, data: { title: `E2E Path ${s}`, sequential: true } });
    pathId = (await p.json()).id as string;
    expect((await request.put(`${urls.acme}/api/v1/learning/paths/${pathId}/steps`, { headers: hr, data: { steps: [{ course_id: courseId }] } })).ok()).toBeTruthy();
    const pub = await request.put(`${urls.acme}/api/v1/learning/paths/${pathId}`, { headers: hr, data: { title: `E2E Path ${s}`, sequential: true, status: "published" } });
    expect(pub.ok(), await pub.text()).toBeTruthy();
    // The answer key never reaches learners.
    const emp = await auth(request, users.employee);
    expect((await request.get(`${urls.acme}/api/v1/learning/courses/${courseId}/assessment`, { headers: emp })).status()).toBe(403);

    await login(page, users.employee);
    await page.goto(`${urls.acme}/learning/paths`);
    await page.getByRole("tab", { name: "Browse paths" }).click();
    const card = page.locator("section, div").filter({ has: page.getByText(`E2E Path ${s}`, { exact: true }) }).last();
    await card.getByRole("button", { name: "Join" }).click();
    await expect(page.getByText("Ready to start")).toBeVisible();
    await page.getByRole("button", { name: "Start" }).click();
    await expect(page.getByText("In progress", { exact: true })).toBeVisible();
    await page.getByRole("link", { name: `E2E Security basics ${s}` }).click();
    await page.getByRole("tab", { name: "Assessment" }).click();
    await page.getByRole("button", { name: "Start attempt" }).click();
    await page.getByRole("radio", { name: "443" }).check();
    await page.getByRole("button", { name: "Submit answers" }).click();
    await expect(page.getByText(/Passed: 100/)).toBeVisible();
    await expect(page.getByText(/The course is complete/)).toBeVisible();
    await page.goto(`${urls.acme}/learning/paths`);
    await expect(page.getByText("completed", { exact: true }).first()).toBeVisible();
  } finally {
    if (pathId) await request.put(`${urls.acme}/api/v1/learning/paths/${pathId}`, { headers: hr, data: { title: `E2E Path ${s}`, sequential: true, status: "archived" } });
    if (courseId) await request.patch(`${urls.acme}/api/v1/learning/courses/${courseId}`, { headers: hr, data: { status: "archived" } });
    await revoke();
  }
});

test("helpdesk: confidential topic, internal notes hidden from the requester", async ({ page, browser, request }) => {
  test.setTimeout(180_000);
  const hr = await auth(request, users.hrAdmin);
  const exec = await auth(request, users.hrExec);
  const emp = await auth(request, users.employee);
  const s = stamp();
  const cat = await request.post(`${urls.acme}/api/v1/helpdesk/categories`, {
    headers: hr,
    data: { name: `E2E Confidential ${s}`, confidential: true, first_response_hours: 4, resolution_hours: 48 },
  });
  expect(cat.status(), await cat.text()).toBe(201);
  const catId = (await cat.json()).id as string;
  let ticketId: string | null = null;
  try {
    await login(page, users.employee);
    await page.goto(`${urls.acme}/helpdesk`);
    await page.getByRole("button", { name: "Ask HR" }).click();
    await page.getByLabel(/^Topic/).selectOption(catId);
    await expect(page.getByText(/authorised for confidential matters/)).toBeVisible();
    await page.getByLabel(/^Subject/).fill(`E2E concern ${s}`);
    await page.getByLabel(/^Details/).fill("A confidential E2E concern.");
    await page.getByRole("button", { name: "Raise ticket" }).click();
    await expect(page).toHaveURL(/\/helpdesk\/[0-9a-f-]{36}$/);
    ticketId = page.url().split("/").pop()!;
    // A helpdesk agent without confidential access cannot see it.
    expect((await request.get(`${urls.acme}/api/v1/helpdesk/tickets/${ticketId}`, { headers: exec })).status()).toBe(404);
    // The confidential agent adds an internal note in the UI.
    const ctx = await browser.newContext();
    const agent = await ctx.newPage();
    await login(agent, users.hrAdmin);
    await agent.goto(`${urls.acme}/helpdesk/${ticketId}`);
    await agent.getByLabel("Reply").fill(`Internal E2E note ${s}`);
    await agent.getByLabel(/Internal note/).check();
    await agent.getByRole("button", { name: "Send" }).click();
    await expect(agent.getByText(`Internal E2E note ${s}`)).toBeVisible();
    await agent.getByLabel("Reply").fill("We are looking into it.");
    await agent.getByLabel(/Internal note/).uncheck();
    await agent.getByRole("button", { name: "Send" }).click();
    await expect(agent.getByText("We are looking into it.")).toBeVisible();
    await ctx.close();
    // The requester sees the reply, never the note.
    await page.reload();
    await expect(page.getByText("We are looking into it.")).toBeVisible();
    await expect(page.getByText(`Internal E2E note ${s}`)).toHaveCount(0);
    const raw = await (await request.get(`${urls.acme}/api/v1/helpdesk/tickets/${ticketId}`, { headers: emp })).text();
    expect(raw).not.toContain("Internal E2E note");
  } finally {
    if (ticketId) await request.post(`${urls.acme}/api/v1/helpdesk/tickets/${ticketId}/transition`, { headers: emp, data: { to: "closed", note: "E2E finished" } });
    await request.put(`${urls.acme}/api/v1/helpdesk/categories/${catId}`, {
      headers: hr,
      data: { name: `E2E Confidential ${s}`, confidential: true, first_response_hours: 4, resolution_hours: 48, active: false },
    });
  }
});

test("HR letters: a sensitive letter is approved by someone else, issued and downloaded", async ({ page, browser, request }) => {
  test.setTimeout(180_000);
  const revoke = await grantAddOn(request, "core.employee_documents", "/api/v1/letters/fields");
  const hr = await auth(request, users.hrAdmin);
  const exec = await auth(request, users.hrExec);
  const s = stamp();
  let templateId: string | null = null;
  const body = "This is to certify that {{employee.full_name}} ({{employee.employee_code}}) is employed with {{company.name}}.";
  try {
    const t = await request.post(`${urls.acme}/api/v1/letters/templates`, {
      headers: hr,
      data: { name: `E2E Verification ${s}`, kind: "employment_verification", subject: "To whom it may concern", body, sensitive: true, employee_requestable: false },
    });
    expect(t.status(), await t.text()).toBe(201);
    templateId = (await t.json()).id as string;
    const me = await (await request.get(`${urls.acme}/api/v1/auth/me`, { headers: await auth(request, users.employee) })).json();
    const employeeId = (me.employee?.id ?? me.employee_id) as string;
    const prep = await request.post(`${urls.acme}/api/v1/letters/prepare`, { headers: exec, data: { template_id: templateId, employee_id: employeeId, purpose: `E2E ${s}` } });
    expect(prep.status(), await prep.text()).toBe(201);
    const letter = await prep.json();
    expect(letter.status).toBe("pending_approval");
    // Not issuable before approval.
    expect((await request.post(`${urls.acme}/api/v1/letters/${letter.id}/issue`, { headers: exec })).status()).toBe(409);
    // A different approver approves it in the UI.
    await login(page, users.hrAdmin);
    await page.goto(`${urls.acme}/letters`);
    await page.getByRole("tab", { name: "All requests" }).click();
    const row = page.getByRole("row").filter({ hasText: letter.number as string });
    await row.getByRole("button", { name: "Approve" }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Approve" }).click();
    await expect(row.getByText("Ready to issue")).toBeVisible();
    const issued = await request.post(`${urls.acme}/api/v1/letters/${letter.id}/issue`, { headers: exec });
    expect(issued.ok(), await issued.text()).toBeTruthy();
    // The employee downloads it.
    const ctx = await browser.newContext();
    const empPage = await ctx.newPage();
    await login(empPage, users.employee);
    await empPage.goto(`${urls.acme}/letters`);
    const mine = empPage.getByRole("row").filter({ hasText: letter.number as string });
    const download = empPage.waitForEvent("download");
    await mine.getByRole("button", { name: "Download PDF" }).click();
    expect((await download).suggestedFilename()).toBe(`${letter.number as string}.pdf`);
    await ctx.close();
    // Another company cannot see it.
    const globex = await auth(request, users.globex, urls.globex);
    expect([403, 404]).toContain((await request.get(`${urls.globex}/api/v1/letters/${letter.id}`, { headers: globex })).status());
  } finally {
    if (templateId)
      await request.put(`${urls.acme}/api/v1/letters/templates/${templateId}`, {
        headers: hr,
        data: { name: `E2E Verification ${s}`, kind: "employment_verification", subject: "To whom it may concern", body, sensitive: true, employee_requestable: false, status: "archived" },
      });
    await revoke();
  }
});
