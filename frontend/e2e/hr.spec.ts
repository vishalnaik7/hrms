import { expect, test } from "@playwright/test";

import { login, users } from "./helpers";

const PDF = Buffer.from("%PDF-1.7\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n");

test("HR admin uploads a document and the employee downloads it from their profile", async ({ page, browser }) => {
  test.setTimeout(60_000); // two browser contexts: slow on a loaded single machine
  const title = `Contract ${Date.now()}`;
  await login(page, users.hrAdmin);
  await page.goto("/employees?q=employee%40acme");
  await page.getByRole("table").getByRole("link").first().click();
  await page.getByRole("tab", { name: "Documents" }).click();
  await page.getByLabel("Category").selectOption({ label: "Employment agreement" });
  await page.getByLabel("Title (optional)").fill(title);
  await page.getByLabel(/Choose or drop a file/).setInputFiles({ name: "contract.pdf", mimeType: "application/pdf", buffer: PDF });
  await expect(page.getByText(title)).toBeVisible();

  const context = await browser.newContext();
  const employee = await context.newPage();
  await login(employee, users.employee);
  await employee.goto("/profile?tab=documents");
  await expect(employee.getByText(title)).toBeVisible();
  const download = employee.waitForEvent("download");
  await employee.getByRole("button", { name: `Download ${title}` }).click();
  expect((await download).suggestedFilename()).toMatch(/\.pdf$/);
  await context.close();
});

test("onboarding: HR starts a checklist and the assignee completes their task", async ({ page, browser }) => {
  test.setTimeout(60_000); // two browser contexts: slow on a loaded single machine
  await login(page, users.hrAdmin);
  await page.goto("/onboarding");
  await page.getByRole("button", { name: /Start onboarding/ }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Employee").fill("hrexec");
  await dialog.getByRole("listbox").getByRole("option").first().click();
  await dialog.getByRole("button", { name: "Start" }).click();
  // The employee may already have an open onboarding from an earlier run.
  const opened = page.getByRole("heading", { name: /Onboarding:/ });
  const alreadyOpen = dialog.getByText(/already has an open onboarding/);
  await expect(opened.or(alreadyOpen)).toBeVisible();
  if (await alreadyOpen.isVisible()) {
    await dialog.getByRole("button", { name: "Cancel" }).click();
    await page.getByLabel("Search by employee").fill("hrexec@acme");
    await page.getByRole("table").getByRole("link").first().click();
  }
  // A task of its own makes the test independent of earlier runs.
  const task = `E2E task ${Date.now()}`;
  await page.getByLabel("New task").fill(task);
  await page.getByLabel("Search task owners").fill("hrexec");
  const owner = page.getByLabel("Task owner", { exact: true }).locator("option", { hasText: "hrexec@acme" });
  await expect(owner).toHaveCount(1);
  await page.getByLabel("Task owner", { exact: true }).selectOption((await owner.getAttribute("value"))!);
  await page.getByRole("button", { name: "Add task" }).click();
  await expect(page.getByText(task)).toBeVisible();

  const context = await browser.newContext();
  const assignee = await context.newPage();
  await login(assignee, users.hrExec);
  await expect(assignee.getByRole("heading", { name: /My tasks/ })).toBeVisible();
  await assignee.getByRole("button", { name: `Mark “${task}” done` }).click();
  await expect(assignee.getByText("Task completed.")).toBeVisible();
  await context.close();
});

test("reports show live headcount and notifications open from the bell", async ({ page }) => {
  await login(page, users.companyAdmin);
  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Reports", exact: true }).click();
  await expect(page.getByText("Employees", { exact: true }).first()).toBeVisible();
  await page.getByRole("tab", { name: "Departments" }).click();
  await expect(page.getByRole("cell", { name: "Engineering" })).toBeVisible();
  await page.getByRole("link", { name: /Notifications/ }).first().click();
  await expect(page.getByRole("heading", { name: "Notifications" })).toBeVisible();
});

test("employees cannot open HR modules they lack", async ({ page }) => {
  await login(page, users.employee);
  const nav = page.getByRole("navigation", { name: "Main" });
  await expect(nav.getByRole("link", { name: "Reports", exact: true })).toHaveCount(0);
  await expect(nav.getByRole("link", { name: "Onboarding" })).toHaveCount(0);
  for (const path of ["/reports", "/onboarding", "/offboarding"]) {
    await page.goto(path);
    await expect(page.getByRole("heading", { name: "Access restricted" })).toBeVisible();
  }
});
