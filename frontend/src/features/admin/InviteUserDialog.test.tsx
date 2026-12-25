import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AdminOverviewPage } from "@/features/admin/AdminOverviewPage";
import { CompanySettingsPage } from "@/features/admin/CompanySettingsPage";
import { InviteUserDialog } from "@/features/admin/InviteUserDialog";
import { routeFetch } from "@/test/routes";
import { apiError, jsonResponse, renderWithProviders } from "@/test/utils";

const auth = vi.hoisted(() => ({ permissions: ["users:invite", "users:read", "employees:create", "audit:read"] as string[] }));
vi.mock("@/features/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { tenant: { name: "Acme", timezone: "Asia/Kolkata" }, permissions: auth.permissions },
    can: (...p: string[]) => p.every((x) => auth.permissions.includes(x)),
    canAny: (...p: string[]) => p.some((x) => auth.permissions.includes(x)),
  }),
}));

const fetchMock = vi.fn<typeof fetch>();
const reference = {
  "GET /api/v1/company/users/assignable-roles": () =>
    jsonResponse([{ id: 7, code: "employee", name: "Employee", description: "", is_system: true, status: "active", permission_count: 3, member_count: 0, can_assign: true, can_edit: false }]),
  "GET /api/v1/org/departments": () => jsonResponse([]),
  "GET /api/v1/org/designations": () => jsonResponse([]),
  "GET /api/v1/org/locations": () => jsonResponse([]),
};

beforeEach(() => vi.stubGlobal("fetch", fetchMock));
afterEach(() => {
  fetchMock.mockReset();
  vi.unstubAllGlobals();
});

describe("InviteUserDialog", () => {
  it("invites with a new minimal employee record", async () => {
    const post = vi.fn((_init?: RequestInit) => jsonResponse({ id: "i1" }, 201));
    routeFetch(fetchMock, { ...reference, "POST /api/v1/company/invitations": post });
    renderWithProviders(<InviteUserDialog onClose={() => {}} />);
    await userEvent.type(screen.getByLabelText(/E-mail/), "nina@example.com");
    await userEvent.click(screen.getByRole("button", { name: "Send invitation" }));
    expect(await screen.findAllByText("Required")).toHaveLength(2);
    expect(post).not.toHaveBeenCalled();

    await userEvent.type(screen.getByLabelText(/First name/), "Nina");
    await userEvent.type(screen.getByLabelText(/Last name/), "New");
    await screen.findByRole("option", { name: "Employee" });
    await userEvent.click(screen.getByRole("button", { name: "Send invitation" }));
    await waitFor(() => expect(post).toHaveBeenCalled());
    expect(JSON.parse(String(post.mock.calls[0]![0]!.body))).toMatchObject({
      email: "nina@example.com",
      role_id: 7,
      new_employee: { first_name: "Nina", last_name: "New" },
    });
    expect(await screen.findByText("Invitation sent")).toBeInTheDocument();
  });

  it("does not offer creating employees without that permission and shows API errors", async () => {
    auth.permissions = ["users:invite", "users:read"];
    routeFetch(fetchMock, {
      ...reference,
      "POST /api/v1/company/invitations": () => apiError(409, "already_member", "This person is already a user of this company"),
    });
    renderWithProviders(<InviteUserDialog onClose={() => {}} />);
    expect(screen.queryByLabelText(/Create a new employee record/)).not.toBeInTheDocument();
    await userEvent.type(screen.getByLabelText(/E-mail/), "x@example.com");
    await screen.findByRole("option", { name: "Employee" });
    await userEvent.click(screen.getByRole("button", { name: "Send invitation" }));
    expect(await screen.findByText("This person is already a user of this company")).toBeInTheDocument();
    auth.permissions = ["users:invite", "users:read", "employees:create", "audit:read"];
  });
});

describe("CompanySettingsPage", () => {
  it("saves only changed settings and validates the code prefix", async () => {
    const settings = { default_language: "en-IN", date_format: "DD/MM/YYYY", time_format: "24h", week_starts_on: "monday", employee_code_prefix: "EMP" };
    const patch = vi.fn((init?: RequestInit) => jsonResponse({ ...settings, ...JSON.parse(String(init!.body)) }));
    routeFetch(fetchMock, { "GET /api/v1/company/settings": () => jsonResponse(settings), "PATCH /api/v1/company/settings": patch });
    renderWithProviders(<CompanySettingsPage />);
    const prefix = await screen.findByLabelText(/Employee code prefix/);
    await userEvent.clear(prefix);
    await userEvent.type(prefix, "acme1");
    expect(screen.getByText("1 to 6 capital letters")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save settings" })).toBeDisabled();
    await userEvent.clear(prefix);
    await userEvent.type(prefix, "acm");
    await userEvent.selectOptions(screen.getByLabelText("Time format"), "12h");
    await userEvent.click(screen.getByRole("button", { name: "Save settings" }));
    await waitFor(() => expect(patch).toHaveBeenCalled());
    expect(JSON.parse(String(patch.mock.calls[0]![0]!.body))).toEqual({ time_format: "12h", employee_code_prefix: "ACM" });
    expect(await screen.findByText("Settings saved.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save settings" })).toBeDisabled();
  });
});

describe("AdminOverviewPage", () => {
  it("shows the sections the API returns", async () => {
    routeFetch(fetchMock, {
      "GET /api/v1/company/overview": () =>
        jsonResponse({
          users_by_status: { active: 5, invited: 2, pending_verification: 0, locked: 1, deactivated: 0 },
          pending_invitations: 2,
          departments: { active: 3, inactive: 1 },
          locations: { active: 2, inactive: 0 },
          teams: { active: 1, inactive: 0 },
          employees: 40,
          employees_without_manager: 3,
          employees_without_department: 0,
          employees_without_location: 1,
          usage: null,
          recent_activity: [{ action: "user.invited", actor: "Ada Admin", resource_type: "user", created_at: "2026-10-25T00:00:00Z" }],
          recent_imports: 0,
        }),
    });
    renderWithProviders(<AdminOverviewPage />);
    expect(await screen.findByText("Locked users")).toBeInTheDocument();
    expect(screen.getByText(/3 active · 1 inactive/)).toBeInTheDocument();
    expect(screen.getByText("invited a user")).toBeInTheDocument();
    expect(screen.queryByText("Plan usage")).not.toBeInTheDocument();
  });
});
