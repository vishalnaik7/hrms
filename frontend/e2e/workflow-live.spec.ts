import { expect, test, type APIRequestContext } from "@playwright/test";

import { PASSWORD, urls, users } from "./helpers";

/**
 * Live workflow run on the Docker stack (Phase 9): a real committed change raises an event, the
 * separate worker container dispatches it and executes the steps (if/otherwise branch, in-app
 * notification, audit entry). Nothing here calls the engine directly; the test only uses the API
 * and waits for the worker.
 */

async function token(request: APIRequestContext, email: string): Promise<string> {
  const r = await request.post(`${urls.acme}/api/v1/auth/login`, { data: { email, password: PASSWORD } });
  expect(r.ok(), await r.text()).toBeTruthy();
  return (await r.json()).access_token as string;
}

test("worker runs a published workflow end to end", async ({ request }) => {
  test.setTimeout(120_000);
  const hr = { Authorization: `Bearer ${await token(request, users.hrAdmin)}` };
  const api = (path: string) => `${urls.acme}/api/v1${path}`;
  const me = await (await request.get(api("/auth/me"), { headers: hr })).json();
  const departments = (await (await request.get(api("/org/departments"), { headers: hr })).json()) as { id: string; name: string }[];
  const dept = departments[0];
  const stamp = Date.now().toString(36).toUpperCase();

  // If the employee is in this department: notify HR; otherwise skip to the audit step.
  const definition = {
    conditions: [],
    steps: [
      { type: "branch", conditions: [{ field: "department_id", op: "eq", value: dept.id }], else_step: 2 },
      { type: "notify", recipient: { kind: "user", user_id: me.id }, title: `Live e2e ${stamp} {employee}` },
      { type: "audit", note: `Live e2e ${stamp} finished` },
    ],
  };
  const created = await request.post(api("/workflows"), { headers: hr, data: { name: `Live e2e ${stamp}`, trigger: "employee.created", definition } });
  expect(created.status(), await created.text()).toBe(201);
  const wf = await created.json();
  const published = await request.post(api(`/workflows/${wf.id}/publish`), { headers: hr });
  expect(published.status(), await published.text()).toBe(200);

  try {
    const emp = await request.post(api("/employees"), {
      headers: hr,
      data: {
        employee_code: `LIVE${stamp}`.slice(0, 20),
        first_name: "Live",
        last_name: stamp,
        work_email: `live-${stamp.toLowerCase()}@acme.example.com`,
        date_of_joining: new Date().toISOString().slice(0, 10),
        employment_type: "full_time",
        department_id: dept.id,
      },
    });
    expect(emp.status(), await emp.text()).toBe(201);

    // The worker container picks the event up on its own poll loop.
    let run: { status: string; id: string } | undefined;
    await expect
      .poll(
        async () => {
          const runs = await (await request.get(api(`/workflows/runs?workflow_id=${wf.id}`), { headers: hr })).json();
          run = runs.items[0];
          return run?.status ?? "none";
        },
        { timeout: 90_000, intervals: [1_000, 2_000, 3_000] },
      )
      .toBe("succeeded");

    const detail = await (await request.get(api(`/workflows/runs/${run!.id}`), { headers: hr })).json();
    expect(detail.steps.map((s: { step_type: string; status: string }) => `${s.step_type}:${s.status}`)).toEqual(["branch:succeeded", "notify:succeeded", "audit:succeeded"]);

    const notes = await (await request.get(api("/notifications?page_size=50"), { headers: hr })).json();
    expect(notes.items.some((n: { title: string }) => n.title === `Live e2e ${stamp} Live ${stamp}`)).toBeTruthy();
  } finally {
    await request.post(api(`/workflows/${wf.id}/archive`), { headers: hr });
  }
});
