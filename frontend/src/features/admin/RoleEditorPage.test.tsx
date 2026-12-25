import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { RoleEditorPage } from "@/features/admin/RoleEditorPage";
import { RolesPage } from "@/features/admin/RolesPage";
import { routeFetch } from "@/test/routes";
import { apiError, jsonResponse, renderWithProviders } from "@/test/utils";
import type { RoleDetail } from "@/types/api";

const auth = vi.hoisted(() => ({ permissions: ["roles:read", "roles:manage", "org:read", "users:read"] as string[] }));
vi.mock("@/features/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "me", permissions: auth.permissions },
    can: (...p: string[]) => p.every((x) => auth.permissions.includes(x)),
    canAny: (...p: string[]) => p.some((x) => auth.permissions.includes(x)),
  }),
}));

const fetchMock = vi.fn<typeof fetch>();
const catalogue = [
  {
    module: "org",
    label: "Organisation",
    permissions: [{ code: "org:read", description: "View the organisation", module: "org" }],
  },
  {
    module: "users",
    label: "Users",
    permissions: [{ code: "users:read", description: "View users", module: "users" }],
  },
  {
    module: "billing",
    label: "Billing",
    permissions: [{ code: "billing:manage", description: "Manage the subscription", module: "billing" }],
  },
];

const role = (over: Partial<RoleDetail> = {}): RoleDetail => ({
  id: 42,
  code: "c_viewer",
  name: "Viewer",
  description: "",
  is_system: false,
  status: "active",
  permission_count: 1,
  member_count: 0,
  can_assign: true,
  can_edit: true,
  permissions: ["org:read"],
  created_at: "",
  updated_at: "1",
  ...over,
});

beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
  vi.spyOn(window, "confirm").mockReturnValue(true);
});
afterEach(() => {
  fetchMock.mockReset();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("RoleEditorPage", () => {
  it("creates a role from held permissions only", async () => {
    const post = vi.fn((_init?: RequestInit) => jsonResponse(role({ id: 50 })));
    routeFetch(fetchMock, { "GET /api/v1/company/permissions": () => jsonResponse(catalogue), "POST /api/v1/company/roles": post, "GET /api/v1/company/roles/50": () => jsonResponse(role({ id: 50 })) });
    renderWithProviders(<RoleEditorPage />, { path: "/admin/roles/:id", url: "/admin/roles/new", routes: [{ path: "/admin/roles/50", element: <p>saved</p> }] });

    // A permission the editor does not hold cannot be ticked.
    const billing = await screen.findByLabelText(/Manage the subscription/);
    expect(billing).toBeDisabled();
    expect(screen.getByText("You do not hold this permission")).toBeInTheDocument();

    await userEvent.type(screen.getByLabelText(/Name/), "Auditor");
    await userEvent.click(screen.getByLabelText(/View users/));
    await userEvent.click(screen.getByRole("button", { name: "Create role" }));
    await waitFor(() => expect(post).toHaveBeenCalled());
    expect(JSON.parse(String(post.mock.calls[0]![0]!.body))).toEqual({ name: "Auditor", description: "", permissions: ["users:read"] });
  });

  it("shows system roles read-only with a clone option", async () => {
    routeFetch(fetchMock, {
      "GET /api/v1/company/permissions": () => jsonResponse(catalogue),
      "GET /api/v1/company/roles/3": () => jsonResponse(role({ id: 3, name: "Manager", is_system: true, can_edit: false })),
    });
    renderWithProviders(<RoleEditorPage />, { path: "/admin/roles/:id", url: "/admin/roles/3" });
    expect(await screen.findByText(/System roles cannot be changed/)).toBeInTheDocument();
    expect(screen.getByLabelText(/View the organisation/)).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Save changes" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Clone role" })).toBeEnabled();
  });

  it("reports why a role cannot be deactivated", async () => {
    routeFetch(fetchMock, {
      "GET /api/v1/company/permissions": () => jsonResponse(catalogue),
      "GET /api/v1/company/roles/42": () => jsonResponse(role({ member_count: 2 })),
      "PUT /api/v1/company/roles/42/status": () => apiError(409, "conflict", "This role is assigned to 2 user(s)"),
    });
    renderWithProviders(<RoleEditorPage />, { path: "/admin/roles/:id", url: "/admin/roles/42" });
    await userEvent.click(await screen.findByRole("button", { name: "Deactivate role" }));
    expect(await screen.findByText(/assigned to 2 user/)).toBeInTheDocument();
  });
});

describe("RolesPage", () => {
  it("separates system and custom roles", async () => {
    routeFetch(fetchMock, {
      "GET /api/v1/company/roles": () =>
        jsonResponse([role({ id: 1, name: "Employee", is_system: true }), role({ id: 42, name: "Viewer", member_count: 3 })]),
    });
    renderWithProviders(<RolesPage />);
    expect(await screen.findByRole("link", { name: "Viewer" })).toHaveAttribute("href", "/admin/roles/42");
    expect(screen.getByText("System")).toBeInTheDocument();
    expect(screen.getByText("Custom")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Create role" })).toBeInTheDocument();
  });
});
