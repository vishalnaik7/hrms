import { expect, test, type APIRequestContext } from "@playwright/test";

import { PASSWORD, login, urls, users, platformApiToken } from "./helpers";

/**
 * Phase 18 on the live stack: one journey per feature. Writes are kept small and are cleaned up
 * or closed where the product allows it (time entries deleted, grievance withdrawn, cycle
 * cancelled); refused writes must leave nothing behind.
 */
async function auth(
  request: APIRequestContext,
  email: string,
  base = urls.acme,
): Promise<Record<string, string>> {
  if (base === urls.platform) return { Authorization: `Bearer ${await platformApiToken(request, email)}` };
  const r = await request.post(`${base}/api/v1/auth/login`, {
    data: { email, password: PASSWORD },
  });
  expect(r.ok(), await r.text()).toBeTruthy();
  return { Authorization: `Bearer ${(await r.json()).access_token as string}` };
}

/** Grant a paid add-on to Acme for one test through an audited, self-expiring platform override.
 * Returns the clean-up that revokes it (a no-op when the plan already includes the feature). */
async function grantAddOn(
  request: APIRequestContext,
  feature: string,
  probe: string,
): Promise<() => Promise<void>> {
  const emp = await auth(request, users.companyAdmin);
  if (
    (await request.get(`${urls.acme}${probe}`, { headers: emp })).status() !==
    403
  )
    return async () => {};
  const owner = await auth(request, users.platformOwner, urls.platform);
  const subs = await (
    await request.get(`${urls.platform}/api/v1/platform/subscriptions?q=acme`, {
      headers: owner,
    })
  ).json();
  const subId = subs.items.find(
    (r: { tenant_slug: string }) => r.tenant_slug === "acme",
  ).subscription_id as string;
  const o = await request.post(
    `${urls.platform}/api/v1/platform/subscriptions/${subId}/overrides`,
    {
      headers: owner,
      data: {
        feature_key: feature,
        enabled: true,
        reason: "E2E Phase 18 journey",
        expires_at: new Date(Date.now() + 30 * 60_000).toISOString(),
      },
    },
  );
  expect(o.ok(), await o.text()).toBeTruthy();
  const id = (await o.json()).overrides.find(
    (x: { feature_key: string; revoked_at: string | null }) =>
      x.feature_key === feature && !x.revoked_at,
  ).id as string;
  return async () => {
    const r = await request.post(
      `${urls.platform}/api/v1/platform/subscriptions/${subId}/overrides/${id}/revoke`,
      { headers: owner, data: { reason: "E2E journey finished" } },
    );
    expect(r.ok(), await r.text()).toBeTruthy();
  };
}

const stamp = () => new Date().toISOString().replace(/\D/g, "").slice(0, 14);

test("leave year and accruals: overview, refused bad config, idempotent manual run", async ({
  page,
  request,
}) => {
  test.setTimeout(120_000);
  const hr = await auth(request, users.hrAdmin);
  const bad = await request.post(`${urls.acme}/api/v1/leave/year/configs`, {
    headers: hr,
    data: { start_month: 4, effective_from: "2030-04-15" },
  });
  expect(bad.status(), await bad.text()).toBe(422);
  const first = await request.post(`${urls.acme}/api/v1/leave/accruals/run`, {
    headers: hr,
  });
  expect(first.ok(), await first.text()).toBeTruthy();
  const second = await (
    await request.post(`${urls.acme}/api/v1/leave/accruals/run`, {
      headers: hr,
    })
  ).json();
  expect(second.credited).toBe(0); // a retry never credits the same period twice
  const emp = await auth(request, users.employee);
  expect(
    (
      await request.post(`${urls.acme}/api/v1/leave/accruals/run`, {
        headers: emp,
      })
    ).status(),
  ).toBe(403);

  await login(page, users.hrAdmin);
  await page.goto(`${urls.acme}/leave/year`);
  await expect(
    page.getByRole("heading", { name: "Leave year & accruals" }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Accrual runs" }),
  ).toBeVisible();
});

test("statutory validation: disclaimer shown, production cannot be enabled without validations", async ({
  page,
  request,
}) => {
  test.setTimeout(120_000);
  const admin = await auth(request, users.companyAdmin);
  const status = await (
    await request.get(`${urls.acme}/api/v1/payroll/compliance/validation`, {
      headers: admin,
    })
  ).json();
  expect(status.disclaimer).toMatch(/not a certification of legal compliance/);
  if (!status.ready_for_production && !status.production_enabled) {
    const r = await request.post(
      `${urls.acme}/api/v1/payroll/compliance/validation/production`,
      { headers: admin, data: { enable: true, note: "E2E must be refused" } },
    );
    expect(r.status(), await r.text()).toBe(409);
  }
  const emp = await auth(request, users.employee);
  expect(
    (
      await request.get(`${urls.acme}/api/v1/payroll/compliance/validation`, {
        headers: emp,
      })
    ).status(),
  ).toBe(403);

  await login(page, users.companyAdmin);
  await page.goto(`${urls.acme}/payroll/statutory/validation`);
  await expect(
    page.getByRole("heading", { name: "Statutory validation" }),
  ).toBeVisible();
  await expect(
    page.getByText(/not a certification of legal compliance/),
  ).toBeVisible();
});

test("compensation: cycle lifecycle, approval separation and employee isolation", async ({
  page,
  request,
}) => {
  test.setTimeout(150_000);
  const hr = await auth(request, users.hrAdmin);
  const cycle = await request.post(`${urls.acme}/api/v1/compensation/cycles`, {
    headers: hr,
    data: {
      name: `E2E cycle ${stamp()}`,
      effective_date: "2031-04-01",
      budget_percent: "5",
    },
  });
  expect(cycle.status(), await cycle.text()).toBe(201);
  const c = await cycle.json();
  const emp = await auth(request, users.employee);
  expect(
    (
      await request.get(`${urls.acme}/api/v1/compensation/cycles`, {
        headers: emp,
      })
    ).status(),
  ).toBe(403);
  expect(
    (
      await request.get(`${urls.acme}/api/v1/compensation/my-letters`, {
        headers: emp,
      })
    ).status(),
  ).toBe(200);

  await login(page, users.hrAdmin);
  await page.goto(`${urls.acme}/compensation/cycles/${c.id}`);
  await expect(page.getByRole("heading", { name: c.name })).toBeVisible();
  await page.getByRole("button", { name: "Open for proposals" }).click();
  await expect(
    page.getByRole("button", { name: "Close proposals" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Cancel cycle" }).click();
  await expect(page.getByText("cancelled").first()).toBeVisible();
});

test("timesheets: employee logs and submits, HR approves, billable report counts only approved time", async ({
  page,
  browser,
  request,
}) => {
  test.setTimeout(240_000);
  // Acme's plan has no Projects add-on; grant it for this test only.
  const emp = await auth(request, users.employee);
  const revoke = await grantAddOn(
    request,
    "projects.project_management",
    "/api/v1/timesheets/settings",
  );
  const hr = await auth(request, users.hrAdmin);
  const me = await (
    await request.get(`${urls.acme}/api/v1/auth/me`, { headers: emp })
  ).json();
  let sheetId: string | null = null;
  let entryId: string | null = null;
  try {
    const found = await (
      await request.get(`${urls.acme}/api/v1/projects?q=ETS18`, { headers: hr })
    ).json();
    let project = found.items.find((x: { key: string }) => x.key === "ETS18");
    if (!project) {
      const c = await request.post(`${urls.acme}/api/v1/projects`, {
        headers: hr,
        data: {
          key: "ETS18",
          name: "E2E timesheets",
          status: "active",
          track_time: true,
          billable_default: true,
          client_name: "E2E Client",
        },
      });
      expect(c.status(), await c.text()).toBe(201);
      project = await c.json();
    }
    expect(
      (
        await request.put(
          `${urls.acme}/api/v1/projects/${project.id}/members`,
          { headers: hr, data: { user_id: me.id, role: "member" } },
        )
      ).ok(),
    ).toBeTruthy();
    const task = await request.post(
      `${urls.acme}/api/v1/projects/${project.id}/tasks`,
      {
        headers: hr,
        data: { title: `E2E work ${stamp()}`, assignee_id: me.id },
      },
    );
    expect(task.status(), await task.text()).toBe(201);
    const taskId = (await task.json()).id as string;

    // Employee: log 2 hours today in the UI and submit the week.
    await login(page, users.employee);
    await page.goto(`${urls.acme}/timesheets`);
    await expect(
      page.getByRole("heading", { name: "Timesheets" }),
    ).toBeVisible();
    await expect(page.getByRole("tab", { name: "Billing rates" })).toHaveCount(
      0,
    );
    await page.locator("#ts-task").selectOption(taskId);
    await page.getByLabel("Hours").fill("2");
    await page.getByRole("button", { name: "Log time" }).click();
    await expect(page.getByText(/E2E work/).first()).toBeVisible();
    await page.getByRole("button", { name: "Submit week" }).click();
    await expect(page.getByText("submitted", { exact: true })).toBeVisible();
    const week = await (
      await request.get(
        `${urls.acme}/api/v1/timesheets/week?week_start=${await page.evaluate(
          () => {
            const d = new Date();
            d.setDate(d.getDate() - ((d.getDay() + 6) % 7));
            return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
          },
        )}`,
        { headers: emp },
      )
    ).json();
    sheetId = week.id;
    entryId = week.entries.find(
      (e: { task_id: string }) => e.task_id === taskId,
    ).id;
    // Not approved yet: not billable.
    const exec = await auth(request, users.companyAdmin);
    const q = `from=${week.week_start}&to=${week.week_end}&project_id=${project.id}`;
    const beforeRes = await request.get(
      `${urls.acme}/api/v1/timesheets/billable?${q}`,
      { headers: exec },
    );
    expect(beforeRes.ok(), await beforeRes.text()).toBeTruthy();
    const before = await beforeRes.json();
    expect(before.not_yet_billable_minutes).toBeGreaterThanOrEqual(120);
    // The employee cannot approve their own week.
    expect(
      (
        await request.post(
          `${urls.acme}/api/v1/timesheets/${sheetId}/decision`,
          { headers: emp, data: { approve: true } },
        )
      ).status(),
    ).toBe(403);

    // HR approves in the UI.
    const hrPage = await browser.newPage();
    await login(hrPage, users.hrAdmin);
    await hrPage.goto(`${urls.acme}/timesheets`);
    await hrPage.getByRole("tab", { name: "Approvals" }).click();
    const row = hrPage
      .getByRole("listitem")
      .filter({ hasText: me.full_name })
      .filter({ hasText: "submitted" })
      .first();
    await row.getByRole("button", { name: "Review" }).click();
    await hrPage
      .getByRole("dialog")
      .getByRole("button", { name: "Approve" })
      .click();
    await expect(hrPage.getByRole("dialog")).toHaveCount(0);
    const after = await (
      await request.get(`${urls.acme}/api/v1/timesheets/billable?${q}`, {
        headers: exec,
      })
    ).json();
    expect(after.approved_billable_minutes).toBeGreaterThanOrEqual(120);
    expect(after.items[0].label).toBe("E2E timesheets");
    await hrPage.close();
  } finally {
    // Leave the week as it was: reopen, remove the test entry, and withdraw the add-on.
    if (sheetId)
      await request.post(`${urls.acme}/api/v1/timesheets/${sheetId}/reopen`, {
        headers: hr,
        data: { reason: "E2E clean-up" },
      });
    if (entryId)
      await request.delete(
        `${urls.acme}/api/v1/timesheets/entries/${entryId}`,
        { headers: emp },
      );
    await revoke();
  }
});

test("feedback: give, see it as given, notice shown; HR-only scopes refused", async ({
  page,
  request,
}) => {
  test.setTimeout(150_000);
  const emp = await auth(request, users.employee);
  expect(
    (
      await request.get(`${urls.acme}/api/v1/feedback?scope=all`, {
        headers: emp,
      })
    ).status(),
  ).toBe(403);
  const colleagues = await (
    await request.get(`${urls.acme}/api/v1/feedback/colleagues?q=a`, {
      headers: emp,
    })
  ).json();
  expect(colleagues.length).toBeGreaterThan(0);
  const text = `E2E thanks ${stamp()}`;
  const given = await request.post(`${urls.acme}/api/v1/feedback`, {
    headers: emp,
    data: {
      recipient_employee_id: colleagues[0].employee_id,
      kind: "praise",
      visibility: "shared",
      body: text,
    },
  });
  expect(given.status(), await given.text()).toBe(201);

  await login(page, users.employee);
  await page.goto(`${urls.acme}/feedback`);
  await expect(
    page.getByText(/not used to decide pay, promotion or employment/).first(),
  ).toBeVisible();
  await page.getByRole("tab", { name: "Given" }).click();
  await expect(page.getByText(text)).toBeVisible();
  await expect(page.getByRole("tab", { name: "Company" })).toHaveCount(0);
});

test("1:1s: employee schedules with their manager; private notes stay private; HR sees no notes", async ({ page, request }) => {
  test.setTimeout(150_000);
  const emp = await auth(request, users.employee);
  const me = await (await request.get(`${urls.acme}/api/v1/auth/me`, { headers: emp })).json();
  const record = await (await request.get(`${urls.acme}/api/v1/employees/${me.employee.id}`, { headers: emp })).json();
  test.skip(!record.manager, "the demo employee has no manager");
  const when = new Date(Date.now() + 7 * 86400_000).toISOString();
  const made = await request.post(`${urls.acme}/api/v1/one-on-ones`, {
    headers: emp,
    data: { with_employee_id: record.manager.id, scheduled_at: when, title: `E2E 1:1 ${stamp()}` },
  });
  expect(made.status(), await made.text()).toBe(201);
  const m = await made.json();
  const secret = `E2E private ${stamp()}`;
  try {
    await login(page, users.employee);
    await page.goto(`${urls.acme}/one-on-ones/${m.id}`);
    await expect(page.getByRole("heading", { name: m.title })).toBeVisible();
    await page.getByLabel("Private note").fill(secret);
    await page.getByRole("button", { name: "Save private note" }).click();
    await expect(page.getByLabel("Private note")).toHaveValue(secret);
    // The manager is a participant but never sees the employee's private note.
    const mgr = await auth(request, users.manager);
    const asManager = await (await request.get(`${urls.acme}/api/v1/one-on-ones/${m.id}`, { headers: mgr })).json();
    expect(asManager.my_role).toBe("manager");
    expect(JSON.stringify(asManager)).not.toContain(secret);
    // HR sees that the meeting exists, not what is in it.
    const hr = await auth(request, users.hrAdmin);
    const asHr = await (await request.get(`${urls.acme}/api/v1/one-on-ones/${m.id}`, { headers: hr })).json();
    expect(asHr.my_private_note).toBeUndefined();
    expect(asHr.shared_notes).toBeUndefined();
    expect(JSON.stringify(asHr)).not.toContain(secret);
    // Another company cannot open it.
    const globex = await auth(request, users.globex, urls.globex);
    expect([401, 403, 404]).toContain((await request.get(`${urls.acme}/api/v1/one-on-ones/${m.id}`, { headers: globex })).status());
  } finally {
    await request.post(`${urls.acme}/api/v1/one-on-ones/${m.id}/cancel`, { headers: emp, data: { series: true } });
  }
});

test("recruitment analytics: page figures equal the API's real data; employees refused", async ({
  page,
  request,
}) => {
  test.setTimeout(120_000);
  const revoke = await grantAddOn(
    request,
    "recruitment.candidate_management",
    "/api/v1/recruitment/requisitions",
  );
  try {
    const admin = await auth(request, users.companyAdmin);
    const from = new Date(Date.now() - 700 * 86400_000)
      .toISOString()
      .slice(0, 10);
    const today = new Date().toISOString().slice(0, 10);
    const data = await (
      await request.get(
        `${urls.acme}/api/v1/recruitment/analytics?from=${from}&to=${today}`,
        { headers: admin },
      )
    ).json();
    expect(data.scope).toBe("company");
    const emp = await auth(request, users.employee);
    expect([403, 404]).toContain(
      (
        await request.get(
          `${urls.acme}/api/v1/recruitment/analytics?from=${from}&to=${today}`,
          { headers: emp },
        )
      ).status(),
    );

    await login(page, users.companyAdmin);
    await page.goto(`${urls.acme}/recruitment/analytics`);
    await expect(
      page.getByRole("heading", { name: "Recruitment analytics" }),
    ).toBeVisible();
    await page.getByLabel("Applications from").fill(from);
    const n = (v: number) => new Intl.NumberFormat("en-IN").format(v);
    await expect(
      page
        .getByText("Hiring funnel")
        .or(page.getByText("No applications in this range")),
    ).toBeVisible();
    await expect(
      page.getByText(n(data.applications.total), { exact: true }).first(),
    ).toBeVisible();
  } finally {
    await revoke();
  }
});

test("grievances: employee raises and withdraws; handler sees it; manager and other tenant cannot", async ({
  page,
  request,
}) => {
  test.setTimeout(180_000);
  const hr = await auth(request, users.hrAdmin);
  let cats = await (
    await request.get(`${urls.acme}/api/v1/grievances/categories`, {
      headers: hr,
    })
  ).json();
  if (!cats.length) {
    const made = await request.post(
      `${urls.acme}/api/v1/grievances/categories`,
      { headers: hr, data: { name: "Workplace conduct", sla_days: 15 } },
    );
    expect(made.status(), await made.text()).toBe(201);
    cats = [await made.json()];
  }
  const emp = await auth(request, users.employee);
  const subject = `E2E concern ${stamp()}`;
  const raised = await request.post(`${urls.acme}/api/v1/grievances/cases`, {
    headers: emp,
    data: {
      category_id: cats[0].id,
      subject,
      description: "An end-to-end test grievance that will be withdrawn.",
    },
  });
  expect(raised.status(), await raised.text()).toBe(201);
  const g = await raised.json();
  // A manager without grievance permissions cannot read it; nor can another company.
  const mgr = await auth(request, users.manager);
  expect([403, 404]).toContain(
    (
      await request.get(`${urls.acme}/api/v1/grievances/cases/${g.id}`, {
        headers: mgr,
      })
    ).status(),
  );
  const globex = await auth(request, users.globex, urls.globex);
  expect([401, 403, 404]).toContain(
    (
      await request.get(`${urls.acme}/api/v1/grievances/cases/${g.id}`, {
        headers: globex,
      })
    ).status(),
  );
  // The handler sees it in the queue.
  const queue = await (
    await request.get(`${urls.acme}/api/v1/grievances/cases?status=submitted`, {
      headers: hr,
    })
  ).json();
  expect(queue.items.some((c: { id: string }) => c.id === g.id)).toBe(true);

  await login(page, users.employee);
  await page.goto(`${urls.acme}/grievances/${g.id}`);
  await expect(
    page.getByRole("heading", { name: new RegExp(subject) }),
  ).toBeVisible();
  await expect(page.getByText("Handling")).toHaveCount(0);
  await page.getByRole("button", { name: "Withdraw grievance" }).click();
  await expect(page.getByText("withdrawn").first()).toBeVisible();
});
