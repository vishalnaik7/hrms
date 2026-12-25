import { expect, test } from "@playwright/test";

import { latestEmailTo, linkFrom, login, users } from "./helpers";

test("company admin changes company settings and finds the change in the audit log", async ({ page }) => {
  await login(page, users.companyAdmin);
  const nav = page.getByRole("navigation", { name: "Main" });
  await nav.getByRole("link", { name: "Company profile" }).click();

  const legalName = `Acme Corporation Pvt Ltd ${Date.now()}`;
  await page.getByLabel("Legal name").fill(legalName);
  await page.getByLabel("City").fill("Mumbai");
  await page.getByRole("button", { name: "Save settings" }).click();
  await expect(page.getByText("Company profile saved.")).toBeVisible();
  await page.reload();
  await expect(page.getByLabel("Legal name")).toHaveValue(legalName);

  await nav.getByRole("link", { name: "Audit log" }).click();
  await page.getByLabel("Action").fill("company.updated");
  const row = page.getByRole("row").filter({ hasText: "company.updated" }).first();
  await expect(row).toContainText(users.companyAdmin);
  await row.getByText(/field/).click();
  await expect(row).toContainText(legalName);
});

test("invited user accepts by e-mail and signs in with the invited role", async ({ page, browser, request }) => {
  const email = `invitee.${Date.now()}@example.com`;
  await login(page, users.companyAdmin);
  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Users & access" }).click();
  await page.getByRole("button", { name: "Invite user" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("E-mail").fill(email);
  await dialog.getByLabel("Role").selectOption({ label: "Manager" });
  await dialog.getByLabel("First name").fill("Ivy");
  await dialog.getByLabel("Last name").fill("Invitee");
  await dialog.getByRole("button", { name: "Send invitation" }).click();
  await expect(dialog.getByText("Invitation sent")).toBeVisible();
  await dialog.getByRole("button", { name: "Done" }).click();

  await page.getByRole("link", { name: "Invitations" }).click();
  await expect(page.getByRole("row").filter({ hasText: email })).toContainText("Pending");

  const message = await latestEmailTo(request, email);
  expect(message.subject).toContain("invited to join");
  const link = linkFrom(message.text);

  // Accept in a fresh browser session (no admin cookies).
  const context = await browser.newContext();
  const invitee = await context.newPage();
  await invitee.goto(link);
  await expect(invitee.getByRole("heading", { name: /Join/ })).toBeVisible();
  await expect(invitee).not.toHaveURL(/token=/);
  await invitee.getByLabel("Choose a password").fill("Inv1tee-Passw0rd");
  await invitee.getByLabel("Confirm password").fill("Inv1tee-Passw0rd");
  await invitee.getByRole("button", { name: "Accept invitation" }).click();
  await expect(invitee.getByRole("heading", { level: 1 })).toContainText(/Welcome|Dashboard/);
  await expect(invitee.getByText("Manager", { exact: true }).first()).toBeVisible();

  // The link cannot be used twice.
  const again = await context.newPage();
  await again.goto(link);
  await expect(again.getByText(/invalid or has expired/)).toBeVisible();
  await context.close();

  await page.getByRole("link", { name: "Users", exact: true }).click();
  await page.getByLabel("Search users").fill(email);
  await expect(page.getByRole("row").filter({ hasText: email })).toContainText("Active");
});

test("company admin creates a custom role", async ({ page }) => {
  const name = `Viewer ${Date.now()}`;
  await login(page, users.companyAdmin);
  await page.goto("/admin/roles/new");
  await page.getByRole("textbox", { name: "Name" }).fill(name);
  await page.getByLabel(/View the company profile and organisation structure/).check();
  await page.getByLabel(/View every employee in the company/).check();
  await page.getByRole("button", { name: "Create role" }).click();
  await expect(page.getByRole("heading", { name })).toBeVisible();
  await expect(page.getByText("Custom role", { exact: true }).first()).toBeVisible();

  await page.getByRole("link", { name: "← All roles" }).click();
  await expect(page.getByRole("link", { name })).toBeVisible();
});

test("HR admin can read roles but not create or change them", async ({ page }) => {
  await login(page, users.hrAdmin);
  await page.goto("/admin/roles");
  await expect(page.getByRole("link", { name: "Create role" })).toHaveCount(0);
  await page.getByRole("link", { name: "Company Admin" }).click();
  await expect(page.getByText(/System roles cannot be changed/)).toBeVisible();
});

test("departments form a tree and in-use departments cannot be deactivated", async ({ page }) => {
  const code = `D${Date.now().toString().slice(-6)}`;
  await login(page, users.companyAdmin);
  await page.goto("/admin/departments");
  const engineering = page.getByRole("treeitem").filter({ hasText: "Engineering" }).first();
  await engineering.getByRole("button", { name: "Add sub-department" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel(/^Name/).fill(`Platform ${code}`);
  await dialog.getByLabel(/^Code/).fill(code);
  await dialog.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText(`Platform ${code} created.`)).toBeVisible();

  await page.getByRole("button", { name: "Expand Engineering" }).first().click();
  await expect(page.getByRole("tree").getByText(`Platform ${code}`)).toBeVisible();

  await engineering.getByRole("button", { name: "Deactivate" }).first().click();
  await page.getByRole("dialog").getByRole("button", { name: "Deactivate" }).click();
  await expect(page.getByText(/Move them before deactivating/)).toBeVisible();
});

test("bulk import validates, previews and is processed by the worker", async ({ page }) => {
  const stamp = Date.now();
  const csv = [
    "email,first_name,last_name,role,department_code",
    `bulk.${stamp}@example.com,Bulk,Person,Employee,ENG`,
    "not-an-email,Bad,Row,,",
  ].join("\n");
  await login(page, users.companyAdmin);
  await page.goto("/admin/imports");
  await page.getByLabel(/CSV file/).setInputFiles({ name: "users.csv", mimeType: "text/csv", buffer: Buffer.from(csv) });
  await page.getByRole("button", { name: "Upload and validate" }).click();
  await expect(page.getByText("Not a valid e-mail address")).toBeVisible();
  await page.getByLabel(/E-mail the invitations/).uncheck();
  await page.getByRole("button", { name: "Import 1 valid row(s)" }).click();
  // The worker polls every 5 seconds.
  await expect(page.getByText(/1 of 1 processed · 1 invited · 0 failed/)).toBeVisible({ timeout: 30_000 });

  await page.goto("/admin/invitations");
  await expect(page.getByRole("row").filter({ hasText: `bulk.${stamp}@example.com` })).toContainText("Pending");
});

test("HR admin manages users but cannot open company settings", async ({ page }) => {
  await login(page, users.hrAdmin);
  const nav = page.getByRole("navigation", { name: "Main" });
  await expect(nav.getByRole("link", { name: "Users & access" })).toBeVisible();
  await expect(nav.getByRole("link", { name: "Company profile" })).toHaveCount(0);
  await page.goto("/admin/settings");
  await expect(page.getByRole("heading", { name: "Access restricted" })).toBeVisible();
});

test("employee cannot open administration pages", async ({ page }) => {
  await login(page, users.employee);
  for (const path of ["/admin", "/admin/users", "/admin/roles", "/admin/imports", "/admin/audit", "/admin/settings"]) {
    await page.goto(path);
    await expect(page.getByRole("heading", { name: "Access restricted" })).toBeVisible();
  }
});
