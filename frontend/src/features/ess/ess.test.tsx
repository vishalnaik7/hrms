import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { Toaster } from "@/components/feedback";
import { EmployeeHome } from "@/features/ess/EmployeeHome";
import { MyOnboardingPage, PollsPage, RecognitionPage } from "@/features/ess/ExperiencePages";
import { MyProfilePage } from "@/features/profile/MyProfilePage";
import { page, routeFetch } from "@/test/routes";
import { jsonResponse, renderWithProviders } from "@/test/utils";
import type { MyDashboard, Poll } from "@/types/ess";

const auth = vi.hoisted(() => ({ permissions: [] as string[] }));
vi.mock("@/features/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "u-me", employee: { id: "e-me", full_name: "Esha Employee", employee_code: "E1" }, tenant: { timezone: "Asia/Kolkata" }, permissions: auth.permissions },
    can: (...p: string[]) => p.every((x) => auth.permissions.includes(x)),
    canAny: (...p: string[]) => p.some((x) => auth.permissions.includes(x)),
  }),
}));
// The profile page embeds Phase 4 panels that are covered by their own tests.
vi.mock("@/features/employees/EmployeeDetails", () => ({ EmployeeHeader: () => <div>header</div>, EmployeeDetails: () => <div>details</div> }));
vi.mock("@/features/hr/ProfileTabs", () => ({ ProfileTabs: ({ overview }: { overview: React.ReactNode }) => <div>{overview}</div> }));
vi.mock("@/features/employees/hooks", () => ({ useOrgReference: () => ({ activeDepartments: [{ id: "d2", name: "Finance" }], designations: [], activeLocations: [] }) }));

const fetchMock = vi.fn<typeof fetch>();
beforeEach(() => vi.stubGlobal("fetch", fetchMock));
afterEach(() => {
  fetchMock.mockReset();
  vi.unstubAllGlobals();
});

const section = { available: true, reason: null };
const dashboard = (over: Partial<MyDashboard> = {}): MyDashboard => ({
  has_employee_record: true,
  welcome: { full_name: "Esha Employee", employee_code: "E1", designation: "Engineer", department: "Engineering", manager: { id: "m", full_name: "Maya Manager", employee_code: "E2" }, date_of_joining: "2024-01-15", has_photo: false, profile_completion: 60, missing: ["Address", "Profile photo"] },
  attendance: { ...section, work_date: "2026-03-10", status: null, day_type: "working", first_in: null, last_out: null, worked_minutes: 0, clocked_in: false, can_clock_in: true, can_clock_out: false, time_zone: "Asia/Kolkata" },
  leave: { ...section, balances: [{ leave_type: "Annual", available: "8", pending: "2" }], pending_requests: 1, upcoming: [] },
  payroll: { available: false, reason: "not_in_plan", payslip_id: null, period_name: null, pay_date: null, net: null, currency: null, payment_status: null, payslip_count: 0 },
  documents: { ...section, total: 1, recent: [{ id: "d1", title: "Offer letter", category: "Offer", uploaded_at: "2026-03-01T00:00:00Z", review_status: "submitted" }], required_total: 2, required_done: 1, missing_required: ["ID proof"] },
  requests: { attendance_corrections: 0, leave: 1, overtime: 0, expenses: 2, profile_corrections: 0, open_tasks: 0 },
  notifications: { ...section, unread: 3, recent: [] },
  announcements: { ...section, unread: 1, recent: [{ id: "a1", title: "Welcome week", published_at: "2026-03-01T00:00:00Z", read: false }] },
  generated_at: "2026-03-10T04:00:00Z",
  ...over,
});

describe("EmployeeHome", () => {
  it("shows real figures, unavailable modules and clocks in", async () => {
    const clockIn = vi.fn(() => jsonResponse({}));
    routeFetch(fetchMock, {
      "GET /api/v1/me/dashboard": () => jsonResponse(dashboard()),
      "POST /api/v1/attendance/clock-in": clockIn,
    });
    renderWithProviders(
      <>
        <EmployeeHome />
        <Toaster />
      </>,
    );
    expect(await screen.findByText("Esha Employee")).toBeInTheDocument();
    expect(screen.getByText(/reports to Maya Manager/)).toBeInTheDocument();
    expect(screen.getByRole("progressbar", { name: "Profile completion" })).toHaveAttribute("aria-valuenow", "60");
    expect(within(screen.getByRole("region", { name: "Leave" })).getByText("8 days")).toBeInTheDocument();
    expect(within(screen.getByRole("region", { name: "Pay" })).getByText("Not included in your company's plan.")).toBeInTheDocument();
    expect(screen.getByText(/1 of 2 required documents · missing ID proof/)).toBeInTheDocument();
    expect(screen.getByText("3 unread notifications")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Expense claims in progress/ })).toHaveTextContent("2");
    await userEvent.click(screen.getByRole("button", { name: /Clock in/ }));
    await waitFor(() => expect(clockIn).toHaveBeenCalled());
    expect(await screen.findByText("Clocked in.")).toBeInTheDocument();
  });
});

describe("MyProfilePage", () => {
  it("edits permitted fields and requests a correction for official ones", async () => {
    auth.permissions = ["employees:read:self", "employees:update:self", "profile:correction:request"];
    const patch = vi.fn((init?: RequestInit) => jsonResponse({ ...employee, ...JSON.parse(String(init!.body)), version: 3 }));
    const correction = vi.fn((_init?: RequestInit) => jsonResponse({}, 201));
    const employee = { id: "e-me", version: 2, display_name: null, preferred_language: null, phone: null, personal_email: null, address: null };
    routeFetch(fetchMock, {
      "GET /api/v1/me/profile": () => jsonResponse(employee),
      "GET /api/v1/me/profile/policy": () => jsonResponse({ can_edit_display_name: true, editable_fields: [], correctable_fields: ["last_name", "department_id"] }),
      "GET /api/v1/me/profile/correction-requests": () => jsonResponse([]),
      "PATCH /api/v1/me/profile": patch,
      "POST /api/v1/me/profile/correction-requests": correction,
    });
    renderWithProviders(
      <>
        <MyProfilePage />
        <Toaster />
      </>,
    );
    await userEvent.type(await screen.findByLabelText("Display name"), "Esh");
    await userEvent.type(screen.getByLabelText("Phone"), "abc");
    await userEvent.click(screen.getByRole("button", { name: "Save details" }));
    expect(await screen.findByText("Enter a valid phone number")).toBeInTheDocument();
    expect(patch).not.toHaveBeenCalled();
    await userEvent.clear(screen.getByLabelText("Phone"));
    await userEvent.type(screen.getByLabelText("Phone"), "+91 98765 43210");
    await userEvent.click(screen.getByRole("button", { name: "Save details" }));
    await waitFor(() => expect(patch).toHaveBeenCalled());
    expect(JSON.parse(String(patch.mock.calls[0]![0]!.body))).toMatchObject({ version: 2, display_name: "Esh", phone: "+91 98765 43210" });

    await userEvent.click(screen.getByRole("button", { name: "Request a correction" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.selectOptions(within(dialog).getByLabelText("Field"), "department_id");
    await userEvent.selectOptions(within(dialog).getByLabelText("Correct value"), "d2");
    await userEvent.type(within(dialog).getByLabelText(/Reason/), "I moved teams");
    await userEvent.click(within(dialog).getByRole("button", { name: "Send request" }));
    await waitFor(() => expect(correction).toHaveBeenCalled());
    expect(JSON.parse(String(correction.mock.calls[0]![0]!.body))).toEqual({ field: "department_id", requested_value: "d2", reason: "I moved teams" });
  });
});

describe("MyOnboardingPage", () => {
  it("lets the employee complete only their own tasks", async () => {
    const update = vi.fn(() => jsonResponse([]));
    routeFetch(fetchMock, {
      "GET /api/v1/me/onboarding": () =>
        jsonResponse([
          {
            kind: "onboarding",
            id: "r1",
            status: "in_progress",
            start_date: "2026-03-02",
            exit_date: null,
            total_tasks: 5,
            completed_tasks: 1,
            tasks: [
              { id: "t1", title: "Upload ID proof", description: null, due_date: "2026-03-01", status: "pending", overdue: true, assigned_to_me: true, owner_label: "You" },
              { id: "t2", title: "Laptop handover", description: null, due_date: null, status: "pending", overdue: false, assigned_to_me: false, owner_label: "IT" },
            ],
          },
        ]),
      "PATCH /api/v1/me/onboarding/onboarding/tasks/t1": update,
    });
    renderWithProviders(<MyOnboardingPage />);
    expect(await screen.findByText("Upload ID proof")).toBeInTheDocument();
    expect(screen.getByText(/overdue/)).toBeInTheDocument();
    expect(screen.getByText(/Handled by IT/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Laptop handover/ })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Mark “Upload ID proof” done" }));
    await waitFor(() => expect(update).toHaveBeenCalled());
  });
});

const poll = (over: Partial<Poll> = {}): Poll => ({
  id: "p1",
  question: "Offsite location?",
  description: null,
  status: "published",
  anonymous: true,
  results_visibility: "after_vote",
  audience: { all: true },
  starts_at: null,
  ends_at: null,
  published_at: "2026-03-01T00:00:00Z",
  closed_at: null,
  open_for_voting: true,
  has_voted: false,
  my_option_id: null,
  results_visible: false,
  total_votes: null,
  options: [
    { id: "o1", label: "Goa", votes: null },
    { id: "o2", label: "Coorg", votes: null },
  ],
  can_manage: false,
  created_at: "2026-03-01T00:00:00Z",
  ...over,
});

describe("PollsPage", () => {
  it("votes once and then shows results", async () => {
    auth.permissions = ["polls:vote"];
    let current = poll();
    const vote = vi.fn((_init?: RequestInit) => {
      current = poll({ has_voted: true, results_visible: true, total_votes: 3, options: [{ id: "o1", label: "Goa", votes: 1 }, { id: "o2", label: "Coorg", votes: 2 }] });
      return jsonResponse(current);
    });
    routeFetch(fetchMock, {
      "GET /api/v1/company/polls": () => jsonResponse(page([current])),
      "POST /api/v1/company/polls/p1/responses": vote,
    });
    renderWithProviders(
      <>
        <PollsPage />
        <Toaster />
      </>,
    );
    expect(await screen.findByText(/Anonymous: individual answers are not stored/)).toBeInTheDocument();
    expect(screen.getByText("Results are not visible yet.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /New poll/ })).not.toBeInTheDocument();
    const submit = screen.getByRole("button", { name: /Submit answer/ });
    expect(submit).toBeDisabled();
    await userEvent.click(screen.getByRole("radio", { name: "Coorg" }));
    await userEvent.click(submit);
    await waitFor(() => expect(vote).toHaveBeenCalled());
    expect(JSON.parse(String(vote.mock.calls[0]![0]!.body))).toEqual({ option_id: "o2" });
    expect(await screen.findByText("You answered this poll.")).toBeInTheDocument();
    expect(screen.getByText("2 · 67%")).toBeInTheDocument();
  });
});

describe("RecognitionPage", () => {
  it("shows the feed with report but no moderation for employees", async () => {
    auth.permissions = ["recognition:create"];
    routeFetch(fetchMock, {
      "GET /api/v1/company/recognition": () =>
        jsonResponse(
          page([
            {
              id: "r1",
              author: { id: "a", full_name: "Ravi Report", employee_code: "E3" },
              recipient: { id: "b", full_name: "Maya Manager", employee_code: "E2" },
              category: "Teamwork",
              message: "Thanks for the help",
              status: "published",
              open_reports: null,
              created_at: "2026-03-01T00:00:00Z",
              can_report: true,
              reported_by_me: false,
            },
          ]),
        ),
    });
    renderWithProviders(<RecognitionPage />);
    expect(await screen.findByText("Thanks for the help")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Report/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Remove" })).not.toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "To review" })).not.toBeInTheDocument();
  });
});
