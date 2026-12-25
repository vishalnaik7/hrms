import { expect, test, type APIRequestContext } from "@playwright/test";

import { PASSWORD, login, urls, users } from "./helpers";

/**
 * Phase 10 on the live stack: HR adds an approved policy document; an employee asks the assistant in
 * the browser. No AI provider is configured in this environment, so the employee sees the matching
 * cited passage and a "not enabled" notice — never a generated answer.
 */
async function token(request: APIRequestContext, email: string): Promise<string> {
  const r = await request.post(`${urls.acme}/api/v1/auth/login`, { data: { email, password: PASSWORD } });
  expect(r.ok(), await r.text()).toBeTruthy();
  return (await r.json()).access_token as string;
}

test("employee gets cited policy passages without a configured AI provider", async ({ page, request }) => {
  test.setTimeout(60_000);
  const stamp = Date.now().toString(36);
  const hr = { Authorization: `Bearer ${await token(request, users.hrAdmin)}` };
  const doc = await request.post(`${urls.acme}/api/v1/assistant/knowledge`, {
    headers: hr,
    data: { title: `Sabbatical policy ${stamp}`, text: `Sabbatical leave\n\nEmployees with five years of service may request an unpaid sabbatical of up to three months. Reference ${stamp}.` },
  });
  expect(doc.status(), await doc.text()).toBe(201);
  const { id } = await doc.json();
  try {
    await login(page, users.employee);
    await page.goto(`${urls.acme}/assistant`);
    await expect(page.getByText(/No AI provider is configured/)).toBeVisible();
    await page.getByLabel("Question").fill("How long can an unpaid sabbatical be after five years of service?");
    await page.getByRole("button", { name: "Ask" }).click();
    await expect(page.getByText(/Matching passages/)).toBeVisible();
    await expect(page.getByText(`[1] Sabbatical policy ${stamp}`)).toBeVisible();
  } finally {
    await request.delete(`${urls.acme}/api/v1/assistant/knowledge/${id}`, { headers: hr });
  }
});
