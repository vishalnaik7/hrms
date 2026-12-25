import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { Toaster } from "@/components/feedback";
import { ChecklistDetailPage } from "@/features/hr/ChecklistPages";
import { NotificationsPage } from "@/features/hr/CommunicationPages";
import { DocumentsPanel } from "@/features/hr/ProfilePanels";
import { ReportsPage } from "@/features/hr/ReportsPage";
import { page, routeFetch } from "@/test/routes";
import { apiError, jsonResponse, renderWithProviders } from "@/test/utils";
import type { ChecklistDetail, EmployeeDocument } from "@/types/api";

const auth = vi.hoisted(() => ({ permissions: [] as string[] }));
vi.mock("@/features/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "u-me", tenant: { timezone: "Asia/Kolkata" }, permissions: auth.permissions },
    can: (...p: string[]) => p.every((x) => auth.permissions.includes(x)),
    canAny: (...p: string[]) => p.some((x) => auth.permissions.includes(x)),
  }),
}));

const fetchMock = vi.fn<typeof fetch>();
beforeEach(() => vi.stubGlobal("fetch", fetchMock));
afterEach(() => {
  fetchMock.mockReset();
  vi.unstubAllGlobals();
});

const category = (over = {}) => ({ id: "c1", name: "Offer letter", code: "offer_letter", description: null, is_sensitive: false, is_required: false, status: "active", ...over });
const doc = (over: Partial<EmployeeDocument> = {}): EmployeeDocument => ({
  id: "d1",
  employee_id: "e1",
  title: "Offer",
  category: category() as EmployeeDocument["category"],
  original_name: "offer.pdf",
  content_type: "application/pdf",
  size_bytes: 20480,
  status: "active",
  review_status: "submitted",
  scan_status: "not_scanned",
  notes: null,
  expires_on: null,
  uploaded_by: "Ada Admin",
  uploaded_at: "2026-10-01T00:00:00Z",
  reviewed_at: null,
  archived_at: null,
  can_manage: true,
  ...over,
});

describe("DocumentsPanel", () => {
  it("uploads with a category and archives after confirmation", async () => {
    auth.permissions = ["documents:read", "documents:upload", "documents:manage"];
    const upload = vi.fn((_init?: RequestInit) => jsonResponse(doc({ id: "d2", title: "Contract" }), 201));
    const archive = vi.fn(() => jsonResponse(doc({ status: "archived" })));
    routeFetch(fetchMock, {
      "GET /api/v1/employees/e1/documents": () => jsonResponse([doc()]),
      "GET /api/v1/documents/categories": () => jsonResponse([category(), category({ id: "c2", name: "Identity document", is_sensitive: true })]),
      "POST /api/v1/employees/e1/documents": upload,
      "POST /api/v1/documents/d1/archive": archive,
    });
    renderWithProviders(
      <>
        <DocumentsPanel employeeId="e1" isSelf={false} />
        <Toaster />
      </>,
    );
    expect(await screen.findByText("Offer")).toBeInTheDocument();
    expect(screen.getAllByText(/not scanned/).length).toBeGreaterThan(0);
    await screen.findByRole("option", { name: "Identity document (restricted)" });

    // Category first, then the file.
    const file = new File(["%PDF-1.7"], "contract.pdf", { type: "application/pdf" });
    await userEvent.upload(screen.getByLabelText(/Choose or drop a file/), file);
    expect(await screen.findByText("Choose a category first.")).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText(/Category/), "c1");
    await userEvent.upload(screen.getByLabelText(/Choose or drop a file/), file);
    await waitFor(() => expect(upload).toHaveBeenCalled());
    const form = upload.mock.calls[0]![0]!.body as FormData;
    expect(form.get("category_id")).toBe("c1");

    await userEvent.click(screen.getByRole("button", { name: "Archive" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText(/not deleted/)).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole("button", { name: "Archive" }));
    await waitFor(() => expect(archive).toHaveBeenCalled());
  });

  it("hides upload and management controls without permission", async () => {
    auth.permissions = ["documents:read"];
    routeFetch(fetchMock, {
      "GET /api/v1/employees/e1/documents": () => jsonResponse([doc({ can_manage: false })]),
      "GET /api/v1/documents/categories": () => jsonResponse([category()]),
    });
    renderWithProviders(<DocumentsPanel employeeId="e1" isSelf={false} />);
    await screen.findByText("Offer");
    expect(screen.queryByText("Upload a document")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Archive" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Download Offer" })).toBeInTheDocument();
  });
});

const record = (over: Partial<ChecklistDetail> = {}): ChecklistDetail => ({
  id: "r1",
  kind: "offboarding",
  employee: { id: "e1", employee_code: "E1", full_name: "Esha Employee" },
  department: "Engineering",
  status: "in_progress",
  exit_date: "2026-12-31",
  progress: { total: 2, completed: 1, overdue: 1 },
  created_at: "",
  completed_at: null,
  notes: null,
  reason_category: "resignation",
  reason_notes: "Private",
  finalized_at: null,
  account_deactivated: false,
  tasks: [
    { id: "t1", title: "Recover assets", description: null, assignee: { id: "u-me", full_name: "Me" }, due_date: "2026-10-01", status: "pending", overdue: true, completed_at: null, completed_by: null, can_complete: true },
    { id: "t2", title: "Handover", description: null, assignee: null, due_date: null, status: "completed", overdue: false, completed_at: "2026-10-02T00:00:00Z", completed_by: "Ada", can_complete: true },
  ],
  can_manage: true,
  can_finalize: true,
  ...over,
});

describe("ChecklistDetailPage", () => {
  it("shows overdue tasks, completes them and finalises with explicit confirmation", async () => {
    auth.permissions = ["offboarding:read", "offboarding:manage", "users:deactivate"];
    const patch = vi.fn((_init?: RequestInit) => jsonResponse(record()));
    const finalize = vi.fn((_init?: RequestInit) => jsonResponse(record({ finalized_at: "x", can_finalize: false, status: "completed" })));
    routeFetch(fetchMock, {
      "GET /api/v1/offboarding/r1": () => jsonResponse(record()),
      "PATCH /api/v1/offboarding/tasks/t1": patch,
      "POST /api/v1/offboarding/r1/finalize": finalize,
    });
    renderWithProviders(<ChecklistDetailPage kind="offboarding" />, { path: "/offboarding/:id", url: "/offboarding/r1" });
    expect(await screen.findByText(/Overdue ·/)).toBeInTheDocument();
    expect(screen.getByText("Resignation")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Mark “Recover assets” done" }));
    await waitFor(() => expect(patch).toHaveBeenCalled());
    expect(JSON.parse(String(patch.mock.calls[0]![0]!.body))).toEqual({ status: "completed" });

    await userEvent.click(screen.getByLabelText(/Also deactivate/));
    await userEvent.click(screen.getByRole("button", { name: "Finalise…" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText(/account is deactivated immediately/)).toBeInTheDocument();
    expect(finalize).not.toHaveBeenCalled();
    await userEvent.click(within(dialog).getByRole("button", { name: "Finalise" }));
    await waitFor(() => expect(finalize).toHaveBeenCalled());
    expect(JSON.parse(String(finalize.mock.calls[0]![0]!.body))).toEqual({ confirm: true, deactivate_account: true });
  });

  it("does not offer account deactivation without that permission", async () => {
    auth.permissions = ["offboarding:read", "offboarding:manage"];
    routeFetch(fetchMock, { "GET /api/v1/offboarding/r1": () => jsonResponse(record()) });
    renderWithProviders(<ChecklistDetailPage kind="offboarding" />, { path: "/offboarding/:id", url: "/offboarding/r1" });
    await screen.findByRole("button", { name: "Finalise…" });
    expect(screen.queryByLabelText(/Also deactivate/)).not.toBeInTheDocument();
  });

  it("shows not found for records outside the caller's reach", async () => {
    auth.permissions = [];
    routeFetch(fetchMock, { "GET /api/v1/offboarding/r1": () => apiError(404, "not_found", "Offboarding record not found") });
    renderWithProviders(<ChecklistDetailPage kind="offboarding" />, { path: "/offboarding/:id", url: "/offboarding/r1" });
    expect(await screen.findByText(/Page not found|not found/i)).toBeInTheDocument();
  });
});

describe("NotificationsPage", () => {
  it("lists, opens (marking read) and marks all read", async () => {
    auth.permissions = [];
    const read = vi.fn(() => jsonResponse({}));
    const readAll = vi.fn(() => jsonResponse({ unread: 0 }));
    routeFetch(fetchMock, {
      "GET /api/v1/notifications": () =>
        jsonResponse(
          page([
            { id: 2, type: "onboarding.task_assigned", title: "Onboarding: 2 tasks assigned to you", body: null, resource_type: "onboarding", resource_id: "r1", link: "/onboarding/r1", read_at: null, created_at: "2026-10-25T10:00:00Z" },
            { id: 1, type: "document.uploaded", title: "A document was added", body: null, resource_type: null, resource_id: null, link: null, read_at: "2026-10-25T09:00:00Z", created_at: "2026-10-25T08:00:00Z" },
          ]),
        ),
      "POST /api/v1/notifications/2/read": read,
      "POST /api/v1/notifications/read-all": readAll,
    });
    renderWithProviders(<NotificationsPage />, { path: "/notifications", routes: [{ path: "/onboarding/:id", element: <p>Checklist page</p> }] });
    expect(await screen.findByText("(unread)")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Mark all as read" }));
    await waitFor(() => expect(readAll).toHaveBeenCalled());
    await userEvent.click(screen.getByText(/2 tasks assigned/));
    await waitFor(() => expect(read).toHaveBeenCalled());
    expect(await screen.findByText("Checklist page")).toBeInTheDocument();
  });
});

describe("ReportsPage", () => {
  it("shows server figures and offers export only with permission", async () => {
    auth.permissions = ["reports:read"];
    routeFetch(fetchMock, {
      "GET /api/v1/reports/headcount": () =>
        jsonResponse({
          total: 42,
          by_status: [{ label: "active", count: 40 }, { label: "probation", count: 2 }],
          by_employment_type: [{ label: "full_time", count: 42 }],
          accounts: [{ label: "active", count: 10 }],
          joined_in_period: 3,
          exited_in_period: 1,
          period_from: null,
          period_to: null,
        }),
      "GET /api/v1/reports/departments": () => jsonResponse(page([{ id: "d1", name: "Engineering", employees: 30, active: 29, probation: 1, on_notice: 0 }])),
    });
    renderWithProviders(<ReportsPage />);
    expect((await screen.findAllByText("42")).length).toBeGreaterThan(0);
    expect(screen.getByText("Joined in period").nextSibling).toHaveTextContent("3");
    expect(screen.getByText("Full-time")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("tab", { name: "Departments" }));
    expect(await screen.findByText("Engineering")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Export CSV/ })).not.toBeInTheDocument();
  });
});
