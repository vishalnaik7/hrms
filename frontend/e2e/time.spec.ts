import { expect, test } from "@playwright/test";

import { login, users } from "./helpers";

const PNG = Buffer.from(
  "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d4944415478da63f8cfc0f01f0005000201a1f5e1a50000000049454e44ae426082",
  "hex",
);

test("employee clocks in or out from the attendance page", async ({ page }) => {
  await login(page, users.employee);
  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Attendance" }).click();
  await expect(page.getByRole("heading", { name: "Attendance", exact: true })).toBeVisible();
  // The demo database keeps state between runs: use whichever action is offered.
  const clockIn = page.getByRole("button", { name: "Clock in" });
  const clockOut = page.getByRole("button", { name: "Clock out" });
  await expect(clockIn.or(clockOut)).toBeVisible();
  if (await clockIn.isVisible()) {
    await clockIn.click();
    await expect(page.getByText("Clocked in.")).toBeVisible();
    await expect(clockOut).toBeVisible();
    await expect(page.getByLabel("Today's punches")).toBeVisible();
  } else {
    // May close a session from the previous day; today's card can then be empty.
    await clockOut.click();
    await expect(page.getByText("Clocked out.")).toBeVisible();
  }
});

test("leave: HR sets up a type, the employee requests and HR approves", async ({ page, browser }) => {
  const stamp = Date.now().toString().slice(-6);
  const name = `E2E leave ${stamp}`;
  await login(page, users.hrAdmin);
  await page.goto("/time-settings?tab=leave");
  await page.getByRole("button", { name: /New leave type/ }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel(/^Name/).fill(name);
  await dialog.getByLabel(/^Code/).fill(`L${stamp}`);
  await dialog.getByLabel("Days per year").fill("0");
  await dialog.getByLabel("Allow a negative balance").check();
  await dialog.getByRole("button", { name: "Create" }).click();
  await expect(page.getByText("Leave type created.")).toBeVisible();

  const context = await browser.newContext();
  const employee = await context.newPage();
  await login(employee, users.employee);
  await employee.goto("/leave");
  await employee.getByRole("button", { name: /Request leave/ }).click();
  const req = employee.getByRole("dialog");
  await req.getByLabel(/^Leave type/).selectOption({ label: name });
  // A weekday weeks ahead that differs between runs (the demo database keeps earlier requests).
  const d = new Date();
  d.setDate(d.getDate() + 30 + (Number(stamp) % 700));
  while (d.getDay() === 0 || d.getDay() === 6) d.setDate(d.getDate() + 1);
  const day = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  await req.getByLabel(/^From/).fill(day);
  await req.getByLabel(/^To/).fill(day);
  await expect(req.getByText(/1 day\(s\) of leave/)).toBeVisible();
  await req.getByRole("button", { name: "Request leave" }).click();
  await expect(employee.getByText("Leave requested.")).toBeVisible();
  await context.close();

  await page.goto("/approvals?tab=leave");
  const row = page.getByRole("row").filter({ hasText: name }).first();
  await row.getByRole("button", { name: /^Approve/ }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Approve" }).click();
  await expect(page.getByText("Leave approved.")).toBeVisible();
});

test("expenses: employee submits with a receipt, finance approves and records reimbursement", async ({ page, browser }) => {
  const stamp = Date.now().toString().slice(-6);
  const finance = await browser.newContext();
  const fin = await finance.newPage();
  await login(fin, "finance@acme.example.com");
  await fin.goto("/expenses?tab=categories");
  await fin.getByLabel(/^Name/).fill(`Travel ${stamp}`);
  await fin.getByLabel(/^Code/).fill(`T${stamp}`);
  await fin.getByRole("button", { name: "Create" }).click();
  await expect(fin.getByText("Category created.")).toBeVisible();

  await login(page, users.employee);
  await page.goto("/expenses");
  await page.getByRole("button", { name: /New claim/ }).click();
  await page.getByRole("dialog").getByLabel(/^Title/).fill(`Client visit ${stamp}`);
  await page.getByRole("dialog").getByRole("button", { name: "Create draft" }).click();
  await expect(page.getByRole("heading", { name: `Client visit ${stamp}` })).toBeVisible();
  await page.getByLabel("Category").selectOption({ label: `Travel ${stamp}` });
  await page.getByLabel("Description").fill("Taxi to client");
  await page.getByLabel(/Amount/).fill("420.50");
  await page.getByRole("button", { name: "Add", exact: true }).click();
  await expect(page.getByText("“Taxi to client” needs a receipt")).toBeVisible();
  await page.getByLabel(/Attach receipt/).setInputFiles({ name: "taxi.png", mimeType: "image/png", buffer: PNG });
  await expect(page.getByText("Receipt attached.")).toBeVisible();
  await page.getByRole("button", { name: "Submit" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Submit" }).click();
  await expect(page.getByText("Claim submitted for approval.")).toBeVisible();
  const url = page.url();

  await fin.goto("/approvals?tab=expenses");
  const row = fin.getByRole("row").filter({ hasText: `Client visit ${stamp}` });
  await row.getByRole("button", { name: /^Approve/ }).click();
  await fin.getByRole("dialog").getByRole("button", { name: "Approve" }).click();
  await expect(fin.getByText(/Claim approved/)).toBeVisible();
  await fin.goto(new URL(new URL(url).pathname, fin.url()).toString());
  await expect(fin.getByRole("button", { name: "Record reimbursement" })).toBeVisible();
  await fin.getByRole("button", { name: "Record reimbursement" }).click();
  await fin.getByRole("dialog").getByLabel("Payment reference").fill(`NEFT-${stamp}`);
  await fin.getByRole("dialog").getByRole("button", { name: "Record" }).click();
  await expect(fin.getByText(`reference NEFT-${stamp}`)).toBeVisible();
  await finance.close();
});

test("payroll is restricted and explains the statutory rule", async ({ page, browser }) => {
  await login(page, users.payroll);
  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Payroll" }).click();
  await expect(page.getByRole("heading", { name: "Payroll", exact: true })).toBeVisible();
  await expect(page.getByText(/does not calculate statutory deductions/).first()).toBeVisible();
  await expect(page.getByRole("heading", { name: "Pay periods" })).toBeVisible();

  const context = await browser.newContext();
  const employee = await context.newPage();
  await login(employee, users.employee);
  const nav = employee.getByRole("navigation", { name: "Main" });
  await expect(nav.getByRole("link", { name: "Payroll" })).toHaveCount(0);
  await expect(nav.getByRole("link", { name: "Payslips" })).toBeVisible();
  await employee.goto("/payroll");
  await expect(employee.getByRole("heading", { name: "Access restricted" })).toBeVisible();
  await context.close();
});
