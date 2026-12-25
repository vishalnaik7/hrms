import { screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { AppLayout } from "@/layouts/AppLayout";
import { renderWithProviders } from "@/test/utils";
import type { RoleCode } from "@/types/api";

const auth = vi.hoisted(() => ({ permissions: [] as string[], role: "employee" as RoleCode }));

vi.mock("@/features/auth/AuthProvider", () => ({
  useAuth: () => ({
    status: "authenticated",
    signedOut: false,
    user: {
      id: "u1",
      email: "x@example.com",
      full_name: "Asha Rao",
      email_verified: true,
      scope: "tenant",
      role: { code: auth.role, name: auth.role },
      permissions: auth.permissions,
      tenant: { id: "o1", name: "Acme", slug: "acme", status: "active", hostname: "acme.localhost", timezone: "Asia/Kolkata", default_currency: "INR" },
      employee: { id: "e1", employee_code: "E1", full_name: "Asha Rao", department: null, designation: null },
    },
    logout: vi.fn(),
    can: (...p: string[]) => p.every((x) => auth.permissions.includes(x)),
    canAny: (...p: string[]) => p.some((x) => auth.permissions.includes(x)),
  }),
}));

function navLabels() {
  return screen.getAllByRole("navigation", { name: "Main" })[0]!.textContent;
}

describe("AppLayout navigation", () => {
  it("shows an employee only their own pages", () => {
    auth.role = "employee";
    auth.permissions = ["employees:read:self", "employees:update:self", "org:read"];
    renderWithProviders(<AppLayout />);
    expect(navLabels()).toContain("Dashboard");
    expect(navLabels()).toContain("My profile");
    expect(navLabels()).not.toContain("Employees");
    expect(navLabels()).not.toContain("Organisation");
    expect(navLabels()).not.toContain("Administration");
  });

  it("shows HR admins the directory and organisation setup", () => {
    auth.role = "hr_admin";
    auth.permissions = ["employees:read:all", "employees:read:self", "org:read", "org:departments:manage", "users:read"];
    renderWithProviders(<AppLayout />);
    expect(navLabels()).toContain("Employees");
    expect(navLabels()).toContain("Administration");
    expect(navLabels()).toContain("Organisation");
    expect(navLabels()).toContain("Users & access");
    expect(navLabels()).not.toContain("Company profile");
    expect(screen.getByText("Asha Rao")).toBeInTheDocument();
  });

  it("gives managers the directory but not organisation setup", () => {
    auth.role = "manager";
    auth.permissions = ["employees:read:team", "employees:read:self"];
    renderWithProviders(<AppLayout />);
    expect(navLabels()).toContain("Employees");
    expect(navLabels()).not.toContain("Organisation");
  });

  it("shows administration pages to roles holding their permissions", () => {
    auth.role = "company_admin";
    auth.permissions = ["users:read", "roles:read", "audit:read", "org:settings:manage", "billing:read"];
    renderWithProviders(<AppLayout />);
    expect(navLabels()).toContain("Overview");
    expect(navLabels()).toContain("Users & access");
    expect(navLabels()).toContain("Company settings");
    expect(navLabels()).toContain("Subscription");
    expect(navLabels()).toContain("Audit log");
    expect(navLabels()).toContain("Company profile");
  });

  it("hides administration pages from finance users", () => {
    auth.role = "finance";
    auth.permissions = ["employees:read:self", "employees:update:self", "org:read"];
    renderWithProviders(<AppLayout />);
    expect(navLabels()).not.toContain("Users & access");
    expect(navLabels()).not.toContain("Administration");
    expect(navLabels()).not.toContain("Audit log");
    expect(navLabels()).not.toContain("Company profile");
  });
});
