import { expect, test } from "@playwright/test";

import { login, users } from "./helpers";

test("HR admin searches, creates and edits an employee", async ({ page }) => {
  const code = `E2E${Date.now().toString().slice(-8)}`;
  await login(page, users.hrAdmin);

  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Employees", exact: true }).click();
  await expect(page.getByText(/visible to you/)).toBeVisible();
  await page.getByLabel("Search employees").fill("sharma");
  await expect(page).toHaveURL(/q=sharma/);
  await expect(page.getByText(/matching/)).toBeVisible();
  const firstName = page.getByRole("row").nth(1).getByRole("link");
  await expect(firstName).toContainText("Sharma");

  await page.getByRole("link", { name: "Add employee" }).click();
  await page.getByLabel("First name").fill("Playwright");
  await page.getByLabel("Last name").fill("Tester");
  await page.getByLabel("Employee code").fill(code);
  await page.getByLabel("Work email").fill(`${code.toLowerCase()}@acme.example.com`);
  await page.getByLabel("Department").selectOption({ label: "Engineering" });
  await page.getByLabel("Reports to").fill("Shetty");
  await page.getByRole("listbox").getByRole("option").first().click();
  await expect(page.getByRole("button", { name: "Change" })).toBeVisible();
  await page.getByLabel("Annual CTC").fill("1500000");
  await page.getByRole("button", { name: "Create employee" }).click();

  await expect(page.getByRole("heading", { name: "Playwright Tester" })).toBeVisible();
  await expect(page.getByText("₹15,00,000")).toBeVisible();

  await page.getByRole("link", { name: "Edit" }).click();
  await page.getByRole("combobox", { name: "Status", exact: true }).selectOption("active");
  await page.getByRole("button", { name: "Save changes" }).click();
  await expect(page.getByRole("heading", { name: "Playwright Tester" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Playwright Tester" }).locator("..").getByText("Active")).toBeVisible();

  await page.getByRole("button", { name: "Archive" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Archive" }).click();
  await expect(page).toHaveURL(/\/employees$/);
});

test("duplicate employee codes are reported on the field", async ({ page }) => {
  await login(page, users.hrAdmin);
  await page.goto("/employees/new");
  await page.getByLabel("First name").fill("Dup");
  await page.getByLabel("Last name").fill("Code");
  await page.getByLabel("Employee code").fill("ACM00001");
  await page.getByLabel("Work email").fill(`dup${Date.now()}@acme.example.com`);
  await page.getByRole("button", { name: "Create employee" }).click();
  await expect(page.getByText("Employee code already in use")).toBeVisible();
});

test("HR executive cannot see or set salaries", async ({ page }) => {
  await login(page, users.hrExec);
  await page.goto("/employees/new");
  await expect(page.getByLabel("First name")).toBeVisible();
  await expect(page.getByText("Compensation (confidential)")).toHaveCount(0);
});
