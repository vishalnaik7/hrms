import { expect, test } from "@playwright/test";

import { latestEmailTo, linkFrom, login, users } from "./helpers";

// The 10,000-employee demo company makes some pages slower than the default 30 s budget.
test.describe.configure({ timeout: 120_000 });

const stamp = () => Date.now().toString(36);

function isoDays(days: number) {
  const d = new Date();
  d.setDate(d.getDate() + days);
  return d.toISOString().slice(0, 10);
}

test("workflow: build, validate and publish a version", async ({ page }) => {
  const name = `Welcome ${stamp()}`;
  await login(page, users.hrAdmin);
  await page.goto("/workflows");
  await page.getByRole("button", { name: /New workflow/ }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel(/Name/).fill(name);
  await dialog.getByLabel(/When this happens/).selectOption("employee.created");
  await dialog.getByRole("button", { name: "Create draft" }).click();
  await expect(page.getByRole("heading", { name })).toBeVisible();

  await page.getByLabel("Add a step").selectOption("audit");
  await page.getByRole("button", { name: "Add", exact: true }).click();
  await page.getByLabel("Note").fill("New joiner recorded");
  await page.getByRole("button", { name: /Save draft/ }).click();
  await page.getByRole("button", { name: /Validate saved draft/ }).click();
  await expect(page.getByText("Ready to publish.")).toBeVisible();
  await expect(page.getByText("When: Employee created")).toBeVisible();

  await page.getByRole("button", { name: /^Publish$/ }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Publish" }).click();
  await expect(page.getByText(/running version 1/)).toBeVisible();
  await page.getByRole("tab", { name: /Versions/ }).click();
  await expect(page.getByText(/Record an audit entry: “New joiner recorded”/)).toBeVisible();
  // Archive it again so other runs of the suite are not affected.
  await page.getByRole("button", { name: "Archive" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Archive" }).click();
  await expect(page.getByText("Archived").first()).toBeVisible();
});

test("custom report: group employees by department and chart them", async ({ page }) => {
  await login(page, users.hrAdmin);
  await page.goto("/reports/builder");
  await page.getByLabel("Data").selectOption("employees");
  await page.getByRole("radio", { name: "Groups and totals" }).check();
  await page.getByRole("button", { name: /Add group/ }).click();
  await page.getByLabel("Group 1", { exact: true }).selectOption("department");
  await page.getByLabel("Show as").selectOption("bar");
  await page.getByRole("button", { name: "Preview" }).click();
  await expect(page.getByRole("img", { name: /Count by Department/ })).toBeVisible();
  await page.getByRole("button", { name: "Table", exact: true }).click();
  await expect(page.getByRole("columnheader", { name: "Department" })).toBeVisible();
});

test("custom report: salary columns are restricted without salary access", async ({ page }) => {
  await login(page, users.hrExec);
  await page.goto("/reports/builder");
  await page.getByLabel("Data").selectOption("employees");
  await expect(page.getByRole("checkbox", { name: /Annual CTC/ })).toBeDisabled();
});

test("headcount: HR submits a plan, the company admin approves it", async ({ page, browser }) => {
  const name = `Plan ${stamp()}`;
  const year = new Date().getFullYear();
  await login(page, users.hrAdmin);
  await page.goto("/headcount");
  await page.getByRole("tab", { name: "Scenarios" }).click();
  await page.getByRole("button", { name: /New scenario/ }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel(/Name/).fill(name);
  await dialog.getByLabel(/^From/).fill(`${year}-01-01`);
  await dialog.getByLabel(/^To/).fill(`${year}-12-31`);
  await dialog.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("heading", { name })).toBeVisible();

  await page.getByRole("button", { name: /Add position/ }).click();
  const pos = page.getByRole("dialog");
  await pos.getByLabel(/Title/).fill("Backend engineer");
  await pos.getByLabel(/Number of people/).fill("2");
  await pos.getByLabel(/Target start/).fill(`${year}-06-01`);
  await expect(pos.getByLabel(/Budget per person/)).toHaveCount(0); // HR has no budget permission
  await pos.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("cell", { name: /^Backend engineer Planned/ })).toBeVisible();
  await page.getByRole("button", { name: /Submit for approval/ }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Submit" }).click();
  await expect(page.getByText("Waiting for approval").first()).toBeVisible();
  const url = page.url();

  const context = await browser.newContext();
  const admin = await context.newPage();
  await login(admin, users.companyAdmin);
  await admin.goto(url);
  await admin.getByRole("button", { name: "Approve" }).click();
  await admin.getByRole("dialog").getByRole("button", { name: "Approve" }).click();
  await expect(admin.getByText("Approved").first()).toBeVisible();
  await expect(admin.getByText("Baseline at approval")).toBeVisible();
  await context.close();
});

test("pre-boarding: HR sends the link, the joiner sees only their own steps", async ({ page, browser }) => {
  const s = stamp();
  const email = `joiner.${s}@example.net`;
  await login(page, users.hrAdmin);
  await page.goto("/preboarding");
  await page.getByRole("button", { name: /Add future joiner/ }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel(/First name/).fill("Jo");
  await dialog.getByLabel(/Last name/).fill(`Joiner${s}`);
  await dialog.getByLabel(/Personal e-mail/).fill(email);
  await dialog.getByLabel(/Joining date/).fill(isoDays(21));
  await dialog.getByLabel(/Internal notes/).fill("Confidential HR note");
  await dialog.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("heading", { name: `Jo Joiner${s}` })).toBeVisible();

  await page.getByRole("button", { name: /Add task/ }).click();
  const task = page.getByRole("dialog");
  await task.getByLabel(/Title/).fill("Share your T-shirt size");
  await task.getByLabel(/Type/).selectOption("information");
  await task.getByRole("button", { name: "Add" }).click();
  await page.getByRole("button", { name: /Add task/ }).click();
  const hrTask = page.getByRole("dialog");
  await hrTask.getByLabel(/Title/).fill("Order laptop");
  await hrTask.getByLabel(/Who does it/).selectOption("hr");
  await hrTask.getByRole("button", { name: "Add" }).click();
  await expect(page.getByText("Order laptop")).toBeVisible();

  await page.getByRole("button", { name: /Send pre-joining link/ }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Send" }).click();
  await expect(page.getByText("Active", { exact: true })).toBeVisible();

  const link = linkFrom((await latestEmailTo(page.request, email)).text);
  const context = await browser.newContext();
  const joiner = await context.newPage();
  await joiner.goto(link);
  await expect(joiner.getByRole("heading", { name: "Welcome, Jo" })).toBeVisible();
  expect(new URL(joiner.url()).hash).toBe("");
  await expect(joiner.getByText("Share your T-shirt size")).toBeVisible();
  await expect(joiner.getByText("Order laptop")).toHaveCount(0);
  await expect(joiner.getByText("Confidential HR note")).toHaveCount(0);
  await joiner.getByLabel("Your answer").fill("M");
  await joiner.getByRole("button", { name: "Submit" }).click();
  await expect(joiner.getByText("Your steps (1 of 1 done)")).toBeVisible();
  // The portal session cannot reach the HRMS.
  await joiner.goto("/");
  await expect(joiner).toHaveURL(/\/login/);
  await context.close();

  await page.reload();
  await expect(page.getByText("completed by the joiner")).toBeVisible();
});
