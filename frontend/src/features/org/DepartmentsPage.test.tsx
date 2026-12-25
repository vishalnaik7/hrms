import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { DepartmentsPage } from "@/features/org/DepartmentsPage";
import { routeFetch } from "@/test/routes";
import { apiError, jsonResponse, renderWithProviders } from "@/test/utils";
import type { Department } from "@/types/api";

const perms = ["org:read", "org:departments:manage"];
vi.mock("@/features/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { permissions: perms },
    can: (...p: string[]) => p.every((x) => perms.includes(x)),
    canAny: (...p: string[]) => p.some((x) => perms.includes(x)),
  }),
}));

const fetchMock = vi.fn<typeof fetch>();
const dept = (over: Partial<Department>): Department => ({
  id: "d1",
  name: "Engineering",
  code: "ENG",
  description: null,
  parent_department_id: null,
  parent: null,
  head: null,
  status: "active",
  employee_count: 4,
  child_count: 1,
  created_at: "",
  updated_at: "",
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

describe("DepartmentsPage", () => {
  it("loads sub-departments only when expanded and explains refusals", async () => {
    const levels: string[] = [];
    routeFetch(fetchMock, {
      "GET /api/v1/org/departments": (_init, url) => {
        levels.push(url!.search);
        if (url!.searchParams.get("parent_id") === "d1") return jsonResponse([dept({ id: "d2", name: "Platform", code: "PLT", child_count: 0, parent_department_id: "d1" })]);
        return jsonResponse([dept({})]);
      },
      "PATCH /api/v1/org/departments/d1": () =>
        apiError(409, "department_in_use", "This department has 4 employee(s). Move them before deactivating it."),
    });
    renderWithProviders(<DepartmentsPage />);
    expect(await screen.findByText("Engineering")).toBeInTheDocument();
    expect(levels).toEqual(["?roots=true"]);
    await userEvent.click(screen.getByRole("button", { name: "Expand Engineering" }));
    expect(await screen.findByText("Platform")).toBeInTheDocument();
    expect(levels).toContain("?parent_id=d1");

    await userEvent.click(screen.getAllByRole("button", { name: "Deactivate" })[0]!);
    await userEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Deactivate" }));
    expect(await screen.findByText(/Move them before deactivating/)).toBeInTheDocument();
  });

  it("creates a department", async () => {
    const post = vi.fn((_init?: RequestInit) => jsonResponse(dept({ id: "d9", name: "Ops", code: "OPS", child_count: 0 }), 201));
    routeFetch(fetchMock, {
      "GET /api/v1/org/departments": () => jsonResponse([]),
      "GET /api/v1/org/designations": () => jsonResponse([]),
      "GET /api/v1/org/locations": () => jsonResponse([]),
      "POST /api/v1/org/departments": post,
    });
    renderWithProviders(<DepartmentsPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Add department" }));
    await userEvent.type(screen.getByLabelText(/^Name/), "Ops");
    await userEvent.type(screen.getByLabelText(/^Code/), "OPS");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(post).toHaveBeenCalled());
    expect(JSON.parse(String(post.mock.calls[0]![0]!.body))).toMatchObject({ name: "Ops", code: "OPS", parent_department_id: null });
    expect(await screen.findByText("Ops created.")).toBeInTheDocument();
  });
});
