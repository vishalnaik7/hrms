import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ImportsPage } from "@/features/admin/ImportsPage";
import { page, routeFetch } from "@/test/routes";
import { apiError, jsonResponse, renderWithProviders } from "@/test/utils";
import type { UserImport } from "@/types/api";

const perms = ["users:read", "users:invite", "roles:read"];
vi.mock("@/features/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { tenant: { timezone: "Asia/Kolkata" }, permissions: perms },
    can: (...p: string[]) => p.every((x) => perms.includes(x)),
    canAny: (...p: string[]) => p.some((x) => perms.includes(x)),
  }),
}));

const fetchMock = vi.fn<typeof fetch>();

const imp = (over: Partial<UserImport> = {}): UserImport => ({
  id: "i1",
  status: "validated",
  original_name: "users.csv",
  send_invitations: true,
  total_rows: 3,
  valid_rows: 2,
  invalid_rows: 1,
  processed_rows: 0,
  succeeded_rows: 0,
  failed_rows: 0,
  new_employees: 2,
  employee_slots_left: 1,
  user_seats_left: null,
  ignored_columns: ["tenant_id"],
  last_error: null,
  created_by: "Ada Admin",
  created_at: "2026-10-25T00:00:00Z",
  confirmed_at: null,
  started_at: null,
  finished_at: null,
  ...over,
});

const rows = page([
  { row_number: 2, status: "invalid", email: "bad", full_name: "Bad Row", role: null, department: null, location: null, manager_email: null, action: null, errors: [{ field: "email", message: "Not a valid e-mail address" }] },
]);

beforeEach(() => vi.stubGlobal("fetch", fetchMock));
afterEach(() => {
  fetchMock.mockReset();
  vi.unstubAllGlobals();
});

describe("ImportsPage", () => {
  it("uploads, previews errors and limits, then confirms", async () => {
    let current = imp();
    const upload = vi.fn((_init?: RequestInit) => jsonResponse(current, 201));
    const confirm = vi.fn((_init?: RequestInit) => {
      current = imp({ status: "queued", confirmed_at: "x" });
      return jsonResponse(current);
    });
    routeFetch(fetchMock, {
      "GET /api/v1/company/imports": () => jsonResponse(page([])),
      "POST /api/v1/company/imports": upload,
      "GET /api/v1/company/imports/i1": () => jsonResponse(current),
      "GET /api/v1/company/imports/i1/rows": () => jsonResponse(rows),
      "POST /api/v1/company/imports/i1/confirm": confirm,
    });
    renderWithProviders(<ImportsPage />, { path: "/admin/imports" });

    const file = new File(["email,first_name,last_name\n"], "users.csv", { type: "text/csv" });
    await userEvent.upload(await screen.findByLabelText(/CSV file/), file);
    await userEvent.click(screen.getByRole("button", { name: "Upload and validate" }));
    await waitFor(() => expect(upload).toHaveBeenCalled());
    expect(upload.mock.calls[0]![0]!.body).toBeInstanceOf(FormData);

    expect(await screen.findByText("Not a valid e-mail address")).toBeInTheDocument();
    expect(screen.getByText(/Ignored columns.*tenant_id/)).toBeInTheDocument();
    expect(screen.getByText(/room for 1 more employee record/)).toBeInTheDocument();

    await userEvent.click(screen.getByLabelText(/E-mail the invitations/));
    await userEvent.click(screen.getByRole("button", { name: "Import 2 valid row(s)" }));
    await waitFor(() => expect(confirm).toHaveBeenCalled());
    expect(JSON.parse(String(confirm.mock.calls[0]![0]!.body))).toEqual({ send_invitations: false });
    expect(await screen.findByRole("progressbar", { name: "Import progress" })).toBeInTheDocument();
  });

  it("rejects oversized files before uploading and shows server errors", async () => {
    routeFetch(fetchMock, {
      "GET /api/v1/company/imports": () => jsonResponse(page([])),
      "POST /api/v1/company/imports": () => apiError(422, "validation_failed", "Missing required column(s): email"),
    });
    renderWithProviders(<ImportsPage />, { path: "/admin/imports" });
    const big = new File(["x"], "big.csv", { type: "text/csv" });
    Object.defineProperty(big, "size", { value: 6 * 1024 * 1024 });
    await userEvent.upload(await screen.findByLabelText(/CSV file/), big);
    await userEvent.click(screen.getByRole("button", { name: "Upload and validate" }));
    expect(await screen.findByText("The file must be at most 5 MB.")).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([, init]) => init?.method === "POST")).toBe(false);

    await userEvent.upload(screen.getByLabelText(/CSV file/), new File(["a"], "a.csv", { type: "text/csv" }));
    await userEvent.click(screen.getByRole("button", { name: "Upload and validate" }));
    expect(await screen.findByText(/Missing required column/)).toBeInTheDocument();
  });

  it("shows results with retry for failed rows", async () => {
    const retry = vi.fn(() => jsonResponse(imp({ status: "queued" })));
    routeFetch(fetchMock, {
      "GET /api/v1/company/imports": () => jsonResponse(page([imp({ status: "completed" })])),
      "GET /api/v1/company/imports/i1": () =>
        jsonResponse(imp({ status: "completed", processed_rows: 2, succeeded_rows: 1, failed_rows: 1, finished_at: "x" })),
      "GET /api/v1/company/imports/i1/rows": () => jsonResponse(rows),
      "POST /api/v1/company/imports/i1/retry": retry,
    });
    renderWithProviders(<ImportsPage />, { path: "/admin/imports", url: "/admin/imports?id=i1" });
    expect(await screen.findByText(/1 invited · 1 failed/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Retry failed rows" }));
    await waitFor(() => expect(retry).toHaveBeenCalled());
  });
});
