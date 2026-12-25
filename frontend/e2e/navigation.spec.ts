import { expect, test } from "@playwright/test";

import { login, users } from "./helpers";

test("dashboard renders charts with a table view", async ({ page }) => {
  await login(page, users.hrAdmin);
  await expect(page.getByText("Headcount", { exact: true })).toBeVisible();
  const card = page.getByRole("group", { name: "Headcount by department view" });
  await card.getByRole("button", { name: "table" }).click();
  const section = page.locator("section", { has: card }).last();
  await expect(section.getByRole("cell", { name: "Engineering" })).toBeVisible();
});

test("navigation works on small screens", async ({ page }) => {
  await login(page, users.hrAdmin);
  const openMenu = page.getByRole("button", { name: "Open menu" });
  if (await openMenu.isVisible()) {
    await openMenu.click();
    await page.getByRole("dialog", { name: "Navigation" }).getByRole("link", { name: "Employees" }).click();
  } else {
    await page.getByRole("link", { name: "Employees" }).first().click();
  }
  await expect(page.getByRole("heading", { name: "Employees" })).toBeVisible();
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow).toBeLessThanOrEqual(0);
});
