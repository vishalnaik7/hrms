import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { UserDetailPage } from "@/features/admin/UserDetailPage";
import { UsersPage } from "@/features/admin/UsersPage";
import { page, routeFetch } from "@/test/routes";
import { apiError, jsonResponse, renderWithProviders } from "@/test/utils";
import type { UserDetail, UserListItem } from "@/types/api";

const auth = vi.hoisted(() => ({ permissions: ["users:read", "users:invite", "users:update", "users:deactivate"] as string[] }));
vi.mock("@/features/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "me", tenant: { timezone: "Asia/Kolkata" }, permissions: auth.permissions },
    can: (...p: string[]) => p.every((x) => auth.permissions.includes(x)),
    canAny: (...p: string[]) => p.some((x) => auth.permissions.includes(x)),
  }),
}));

const fetchMock = vi.fn<typeof fetch>();

const role = (code: string, name: string, id = 7) => ({ id, code, name, is_system: true });

const user = (over: Partial<UserListItem> = {}): UserListItem => ({
  id: "u1",
  email: "esha@acme.example.com",
  full_name: "Esha Employee",
  email_verified: true,
  role: role("employee", "Employee"),
  status: "active",
  employee: { id: "e1", employee_code: "E1", full_name: "Esha Employee" },
  department: { id: "d1", name: "Engineering" },
  location: null,
  last_login_at: null,
  created_at: "2026-01-01T00:00:00Z",
  can_manage: true,
  ...over,
});

const detail = (over: Partial<UserDetail> = {}): UserDetail => ({
  ...user(),
  designation: "Engineer",
  locked_until: null,
  deactivated_at: null,
  invitation: null,
  teams: [{ id: "t1", name: "Payments" }],
  activity: [{ action: "user.role_changed", actor: "Ada Admin", created_at: "2026-10-01T10:00:00Z", metadata: null }],
  ...over,
});

const reference = {
  "GET /api/v1/company/roles": () => jsonResponse([{ ...role("employee", "Employee"), description: "", status: "active", permission_count: 3, member_count: 1, can_assign: true, can_edit: false }]),
  "GET /api/v1/org/departments": () => jsonResponse([]),
  "GET /api/v1/org/designations": () => jsonResponse([]),
  "GET /api/v1/org/locations": () => jsonResponse([]),
};

beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
  vi.spyOn(window, "confirm").mockReturnValue(true);
});
afterEach(() => {
  fetchMock.mockReset();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("UsersPage", () => {
  it("lists users with status badges and sends filters to the API", async () => {
    const boss = user({ id: "u2", email: "boss@acme.example.com", role: role("company_admin", "Company Admin", 1), status: "locked" });
    const seen: URL[] = [];
    routeFetch(fetchMock, {
      ...reference,
      "GET /api/v1/company/users": (_init, url) => {
        seen.push(url!);
        return jsonResponse(page([user(), boss]));
      },
    });
    renderWithProviders(<UsersPage />);
    const row = (await screen.findByText("boss@acme.example.com")).closest("tr")!;
    expect(within(row).getByText("Locked")).toBeInTheDocument();
    expect(within(row).getByRole("link", { name: "Esha Employee" })).toHaveAttribute("href", "/admin/users/u2");

    await userEvent.selectOptions(screen.getByLabelText("Filter by status"), "invited");
    await waitFor(() => expect(seen.at(-1)!.searchParams.get("status")).toBe("invited"));
    await userEvent.selectOptions(screen.getByLabelText("Sort by"), "last_login");
    await waitFor(() => expect(seen.at(-1)!.searchParams.get("order")).toBe("desc"));
  });

  it("offers invitations only to users who may invite", async () => {
    auth.permissions = ["users:read"];
    routeFetch(fetchMock, { ...reference, "GET /api/v1/company/users": () => jsonResponse(page([user()])) });
    renderWithProviders(<UsersPage />);
    await screen.findByText("esha@acme.example.com");
    expect(screen.queryByRole("button", { name: "Invite user" })).not.toBeInTheDocument();
    auth.permissions = ["users:read", "users:invite", "users:update", "users:deactivate"];
  });

  it("shows empty and error states", async () => {
    routeFetch(fetchMock, { ...reference, "GET /api/v1/company/users": () => jsonResponse(page([])) });
    const { unmount } = renderWithProviders(<UsersPage />);
    expect(await screen.findByText("No users found")).toBeInTheDocument();
    unmount();
    routeFetch(fetchMock, { ...reference, "GET /api/v1/company/users": () => apiError(500, "internal_error", "Boom") });
    renderWithProviders(<UsersPage />);
    expect(await screen.findByText("Could not load this data")).toBeInTheDocument();
  });
});

describe("UserDetailPage", () => {
  const assignable = () => jsonResponse([{ ...role("employee", "Employee"), description: "", status: "active", permission_count: 3, member_count: 1, can_assign: true, can_edit: false }, { ...role("manager", "Manager", 9), description: "", status: "active", permission_count: 5, member_count: 1, can_assign: true, can_edit: false }]);

  it("changes the role after confirmation", async () => {
    const put = vi.fn((_init?: RequestInit) => jsonResponse(detail({ role: role("manager", "Manager", 9) })));
    routeFetch(fetchMock, {
      "GET /api/v1/company/users/u1": () => jsonResponse(detail()),
      "GET /api/v1/company/users/assignable-roles": assignable,
      "PUT /api/v1/company/users/u1/role": put,
    });
    renderWithProviders(<UserDetailPage />, { path: "/admin/users/:id", url: "/admin/users/u1" });
    expect(await screen.findByText("Payments")).toBeInTheDocument();
    expect(screen.getByText(/Role changed/)).toBeInTheDocument();
    await userEvent.selectOptions(await screen.findByLabelText("Assign role"), "9");
    await userEvent.click(screen.getByRole("button", { name: "Save role" }));
    await waitFor(() => expect(put).toHaveBeenCalled());
    expect(JSON.parse(String(put.mock.calls[0]![0]!.body))).toEqual({ role_id: 9 });
    expect(await screen.findByText("Role changed.")).toBeInTheDocument();
  });

  it("deactivates with a reason and shows refusals", async () => {
    const post = vi.fn((_init?: RequestInit) => apiError(409, "last_admin", "The company must keep at least one active Company Admin"));
    routeFetch(fetchMock, {
      "GET /api/v1/company/users/u1": () => jsonResponse(detail()),
      "GET /api/v1/company/users/assignable-roles": assignable,
      "POST /api/v1/company/users/u1/deactivate": post,
    });
    renderWithProviders(<UserDetailPage />, { path: "/admin/users/:id", url: "/admin/users/u1" });
    await userEvent.type(await screen.findByLabelText(/Reason/), "Left");
    await userEvent.click(screen.getByRole("button", { name: "Deactivate" }));
    expect(await screen.findByText(/at least one active Company Admin/)).toBeInTheDocument();
    expect(JSON.parse(String(post.mock.calls[0]![0]!.body))).toEqual({ reason: "Left" });
  });

  it("offers unlock for locked users and hides controls when not manageable", async () => {
    routeFetch(fetchMock, {
      "GET /api/v1/company/users/u1": () => jsonResponse(detail({ status: "locked", locked_until: "2099-01-01T00:00:00Z" })),
      "GET /api/v1/company/users/assignable-roles": assignable,
    });
    const { unmount } = renderWithProviders(<UserDetailPage />, { path: "/admin/users/:id", url: "/admin/users/u1" });
    expect(await screen.findByRole("button", { name: "Unlock account" })).toBeInTheDocument();
    unmount();
    routeFetch(fetchMock, { "GET /api/v1/company/users/u1": () => jsonResponse(detail({ can_manage: false })) });
    renderWithProviders(<UserDetailPage />, { path: "/admin/users/:id", url: "/admin/users/u1" });
    expect(await screen.findByText(/permissions you do not hold/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Deactivate" })).not.toBeInTheDocument();
  });
});
