import { expect, test } from "@playwright/test";

import { login, signOut, urls, users } from "./helpers";

test("unauthenticated visitors are sent to the login page", async ({ page }) => {
  await page.goto("/employees");
  await expect(page).toHaveURL(/\/login$/);
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
  await expect(page.getByText("Acme Corporation")).toBeVisible();
});

test("wrong password shows a generic error", async ({ page }) => {
  await page.goto("/login");
  await page.getByLabel("Email").fill(users.payroll);
  await page.getByLabel("Password").fill("definitely-wrong");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("alert")).toHaveText("Invalid email or password");
});

test("employee sees only their own record and can update contact details", async ({ page }) => {
  await login(page, users.employee);
  const nav = page.getByRole("navigation", { name: "Main" });
  await expect(nav.getByRole("link", { name: "Employees" })).toHaveCount(0);

  await page.goto("/employees");
  await expect(page.getByRole("heading", { name: "Access restricted" })).toBeVisible();

  await page.goto("/profile");
  // The self-service profile never shows salary (Phase 6); pay is on the employee's payslips.
  await expect(page.getByRole("heading", { name: "Details you can change" })).toBeVisible();
  await expect(page.getByText("Compensation (confidential)")).toHaveCount(0);
  const phone = `+91 98${Date.now().toString().slice(-8)}`;
  await page.getByLabel("Phone").fill(phone);
  await page.getByRole("button", { name: "Save details" }).click();
  await expect(page.getByText("Your details were saved.")).toBeVisible();
  await page.reload();
  await expect(page.getByLabel("Phone")).toHaveValue(phone);
});

test("manager sees their team only", async ({ page }) => {
  await login(page, users.manager);
  await expect(page.getByRole("heading", { name: "My team" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Company overview" })).toHaveCount(0);
  await page.getByRole("link", { name: "Employees" }).first().click();
  // The manager's reporting line, plus themselves - far fewer than the 10,000 in the company.
  const summary = await page.getByText(/visible to you/).textContent();
  expect(Number(summary!.replace(/\D/g, ""))).toBeLessThan(50);
});

test("another tenant cannot open Acme records", async ({ page }) => {
  await login(page, users.hrAdmin);
  await page.goto("/employees?q=ACM00001");
  await page.getByRole("row").nth(1).getByRole("link").click();
  const acmeUrl = page.url();

  await signOut(page);

  // Signed in at Globex, the same record path on Globex's host finds nothing.
  await login(page, users.globex, urls.globex);
  await page.goto(`${urls.globex}${new URL(acmeUrl).pathname}`);
  await expect(page.getByRole("heading", { name: "Page not found" })).toBeVisible();

  // Sessions are per company address: the Globex session does not open Acme.
  await page.goto(`${urls.acme}/`);
  await expect(page).toHaveURL(/acme\..*\/login$/);
});

test("session survives a reload and ends on sign out", async ({ page }) => {
  await login(page, users.payroll);
  await page.reload();
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Welcome back");
  await signOut(page);
  await expect(page).toHaveURL(/\/login$/);
  await page.goto("/");
  await expect(page).toHaveURL(/\/login$/);
});
