import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { CourseDetailPage, LearningPathsPage } from "@/features/phase19/LearningExtrasPages";
import { HelpdeskPage, LettersPage, TicketPage } from "@/features/phase19/ServicePages";
import { page, routeFetch } from "@/test/routes";
import { jsonResponse, renderWithProviders } from "@/test/utils";

const auth = vi.hoisted(() => ({ permissions: [] as string[] }));
vi.mock("@/features/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "u-me", tenant: { timezone: "Asia/Kolkata" }, permissions: auth.permissions, employee: { id: "e-me" } },
    can: (...p: string[]) => p.every((x) => auth.permissions.includes(x)),
    canAny: (...p: string[]) => p.some((x) => auth.permissions.includes(x)),
  }),
}));

const fetchMock = vi.fn<typeof fetch>();
beforeEach(() => vi.stubGlobal("fetch", fetchMock));
afterEach(() => {
  fetchMock.mockReset();
  vi.unstubAllGlobals();
  auth.permissions = [];
});

const body = (init?: RequestInit) => JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;

// --- Learning paths --------------------------------------------------------------------------------

const progress = {
  id: "a1",
  path_id: "p1",
  path_title: "New manager track",
  sequential: true,
  employee_id: "e-me",
  status: "active",
  source: "assigned",
  due_date: null,
  completed_at: null,
  required_done: 0,
  required_total: 2,
  steps: [
    { step_id: "s1", course_id: "c1", course_title: "Feedback basics", required: true, state: "available", enrolment_id: null, progress: 0 },
    { step_id: "s2", course_id: "c2", course_title: "Running 1:1s", required: true, state: "locked", enrolment_id: null, progress: 0 },
  ],
};

describe("LearningPathsPage", () => {
  it("shows locked steps and starts only the available one", async () => {
    let started = "";
    routeFetch(fetchMock, {
      "GET /api/v1/learning/my-paths": () => jsonResponse([progress]),
      "GET /api/v1/learning/paths": () => jsonResponse([]),
      "POST /api/v1/learning/path-assignments/a1/steps/s1/start": (_i, url) => ((started = url!.pathname), jsonResponse({ ...progress, steps: [{ ...progress.steps[0], state: "in_progress" }, progress.steps[1]] })),
    });
    renderWithProviders(<LearningPathsPage />);
    expect(await screen.findByText("New manager track")).toBeInTheDocument();
    expect(screen.getByText("Locked")).toBeInTheDocument();
    const starts = screen.getAllByRole("button", { name: "Start" });
    expect(starts).toHaveLength(1);
    // An assigned path cannot be left by the learner.
    expect(screen.queryByRole("button", { name: "Leave path" })).not.toBeInTheDocument();
    await userEvent.click(starts[0]!);
    await waitFor(() => expect(started).toBe("/api/v1/learning/path-assignments/a1/steps/s1/start"));
  });
});

// --- Course content and assessment -----------------------------------------------------------------

const assessment = {
  id: "as1",
  course_id: "c1",
  title: "Final quiz",
  instructions: null,
  pass_mark: 70,
  max_attempts: 2,
  time_limit_minutes: null,
  required_for_completion: true,
  status: "published",
  questions_count: 1,
  total_points: 1,
  attempts: 0,
  questions: [],
};

describe("CourseDetailPage", () => {
  it("shows the outline only until the learner enrols", async () => {
    routeFetch(fetchMock, {
      "GET /api/v1/learning/courses/c1/modules": () =>
        jsonResponse({
          course_id: "c1",
          enrolment_id: null,
          enrolment_status: null,
          can_open: false,
          modules: [{ id: "m1", title: "Read me", kind: "text", url: null, body: null, duration_minutes: null, required: true, status: "active", position: 1, file: null, external: false, done: null }],
        }),
    });
    renderWithProviders(<CourseDetailPage />, { path: "/learning/courses/:courseId", url: "/learning/courses/c1" });
    expect(await screen.findByText("Read me")).toBeInTheDocument();
    expect(screen.getByText(/Enrol in this course to open its content/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Mark as done" })).not.toBeInTheDocument();
  });

  it("takes an assessment without seeing the answers and shows the server's result", async () => {
    const sent: Record<string, unknown>[] = [];
    routeFetch(fetchMock, {
      "GET /api/v1/learning/courses/c1/modules": () => jsonResponse({ course_id: "c1", enrolment_id: "en1", enrolment_status: "enrolled", can_open: true, modules: [] }),
      "GET /api/v1/learning/courses/c1/assessment/me": () => jsonResponse({ ...assessment, my_attempts: [] }),
      "POST /api/v1/learning/courses/c1/assessment/attempts": () =>
        jsonResponse({
          id: "t1",
          attempt_no: 1,
          status: "in_progress",
          started_at: "2026-12-13T10:00:00Z",
          deadline_at: null,
          submitted_at: null,
          score_pct: null,
          score_points: null,
          max_points: null,
          passed: null,
          pass_mark: 70,
          attempts_left: null,
          questions: [{ id: "q1", kind: "single", prompt: "Which port does HTTPS use?", options: [{ id: "a", text: "80" }, { id: "b", text: "443" }], points: 1 }],
          answers: {},
        }, 201),
      "POST /api/v1/learning/courses/c1/assessment/attempts/t1/submit": (init) => (
        sent.push(body(init)),
        jsonResponse({ id: "t1", attempt_no: 1, status: "submitted", score_pct: "100.00", score_points: 1, max_points: 1, passed: true, pass_mark: 70, attempts_left: 1, review: [{ question_id: "q1", correct: true, correct_options: ["b"], explanation: null }], enrolment_status: "completed" })
      ),
    });
    renderWithProviders(<CourseDetailPage />, { path: "/learning/courses/:courseId", url: "/learning/courses/c1" });
    await userEvent.click(await screen.findByRole("tab", { name: "Assessment" }));
    await userEvent.click(await screen.findByRole("button", { name: "Start attempt" }));
    await userEvent.click(await screen.findByRole("radio", { name: "443" }));
    await userEvent.click(screen.getByRole("button", { name: "Submit answers" }));
    expect(await screen.findByText(/Passed: 100.00%/)).toBeInTheDocument();
    expect(screen.getByText(/The course is complete/)).toBeInTheDocument();
    expect(sent).toEqual([{ answers: { q1: ["b"] } }]);
  });
});

// --- Helpdesk --------------------------------------------------------------------------------------

const ticket = {
  id: "t1",
  number: "HD-2026-00001",
  subject: "Payslip shows wrong bank",
  category_id: "cat1",
  category: "Payroll",
  priority: "normal",
  status: "open",
  confidential: false,
  requester: "Esha Employee",
  assignee_user_id: null,
  assignee: null,
  created_at: "2026-12-13T10:00:00Z",
  updated_at: "2026-12-13T10:00:00Z",
  first_responded_at: null,
  resolved_at: null,
  closed_at: null,
  satisfaction: null,
  first_response_due_at: "2026-12-13T14:00:00Z",
  resolution_due_at: "2026-12-14T10:00:00Z",
  first_response_breached: false,
  resolution_breached: false,
  description: "Please check.",
  satisfaction_comment: null,
  can_reopen: false,
  messages: [],
};

describe("HelpdeskPage", () => {
  it("warns about confidential topics and raises a ticket", async () => {
    const created: Record<string, unknown>[] = [];
    routeFetch(fetchMock, {
      "GET /api/v1/helpdesk/tickets/mine": () => jsonResponse(page([])),
      "GET /api/v1/helpdesk/categories": () =>
        jsonResponse([{ id: "cat2", name: "Harassment", description: null, confidential: true, first_response_hours: 4, resolution_hours: 48, active: true }]),
      "POST /api/v1/helpdesk/tickets": (init) => (created.push(body(init)), jsonResponse({ ...ticket, id: "t9", confidential: true, role: "requester" }, 201)),
    });
    renderWithProviders(<HelpdeskPage />);
    expect(screen.queryByRole("tab", { name: "Queue" })).not.toBeInTheDocument();
    await userEvent.click(await screen.findByRole("button", { name: "Ask HR" }));
    await userEvent.selectOptions(screen.getByLabelText(/^Topic/), "cat2");
    expect(screen.getByText(/seen only by the HR staff authorised for confidential matters/)).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText(/^Subject/), "A concern");
    await userEvent.type(screen.getByLabelText(/^Details/), "Details of the concern");
    await userEvent.click(screen.getByRole("button", { name: "Raise ticket" }));
    await waitFor(() => expect(created).toEqual([{ category_id: "cat2", subject: "A concern", description: "Details of the concern", priority: "normal" }]));
  });
});

describe("TicketPage", () => {
  it("lets agents write internal notes and requires a note to resolve", async () => {
    auth.permissions = ["helpdesk:agent"];
    const replies: Record<string, unknown>[] = [];
    let moved = false;
    routeFetch(fetchMock, {
      "GET /api/v1/helpdesk/tickets/t1": () => jsonResponse({ ...ticket, role: "agent" }),
      "GET /api/v1/helpdesk/tickets/t1/assignable": () => jsonResponse([]),
      "POST /api/v1/helpdesk/tickets/t1/messages": (init) => (replies.push(body(init)), jsonResponse({ ...ticket, role: "agent" }, 201)),
      "POST /api/v1/helpdesk/tickets/t1/transition": () => ((moved = true), jsonResponse({ ...ticket, role: "agent", status: "resolved" })),
    });
    renderWithProviders(<TicketPage />, { path: "/helpdesk/:ticketId", url: "/helpdesk/t1" });
    await userEvent.type(await screen.findByLabelText("Reply"), "Checking with payroll");
    await userEvent.click(screen.getByLabelText(/Internal note/));
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(replies).toEqual([{ body: "Checking with payroll", internal: true }]));
    await userEvent.click(screen.getByRole("button", { name: "Resolve" }));
    const dialog = screen.getByRole("dialog");
    await userEvent.click(within(dialog).getByRole("button", { name: "Confirm" }));
    // No note: nothing is sent and the dialog stays open.
    expect(moved).toBe(false);
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    await userEvent.type(within(dialog).getByLabelText(/Note/), "Bank details corrected");
    await userEvent.click(within(dialog).getByRole("button", { name: "Confirm" }));
    await waitFor(() => expect(moved).toBe(true));
  });

  it("never offers internal notes to the requester", async () => {
    routeFetch(fetchMock, { "GET /api/v1/helpdesk/tickets/t1": () => jsonResponse({ ...ticket, role: "requester" }) });
    renderWithProviders(<TicketPage />, { path: "/helpdesk/:ticketId", url: "/helpdesk/t1" });
    expect(await screen.findByLabelText("Reply")).toBeInTheDocument();
    expect(screen.queryByLabelText(/Internal note/)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Withdraw" })).toBeInTheDocument();
  });
});

// --- Letters ---------------------------------------------------------------------------------------

const letter = {
  id: "l1",
  number: "LTR-2026-00001",
  template_id: "tp1",
  template: "Salary certificate",
  kind: "salary_certificate",
  employee_id: "e2",
  employee_name: "Esha Employee",
  purpose: "Bank loan",
  addressee: null,
  sensitive: true,
  status: "pending_approval",
  subject: "To whom it may concern",
  body: "Esha draws an annual CTC of INR 900,000.00.",
  requested_by: "Hari Exec",
  prepared_by: "Hari Exec",
  approver: null,
  decided_at: null,
  decision_comment: null,
  issued_at: null,
  issued_by: null,
  sha256: null,
  created_at: "2026-12-13T10:00:00Z",
  can_approve: true,
  can_issue: false,
};

describe("LettersPage", () => {
  it("approves a sensitive letter from the requests tab", async () => {
    auth.permissions = ["letters:approve"];
    const decisions: Record<string, unknown>[] = [];
    routeFetch(fetchMock, {
      "GET /api/v1/letters": (_i, url) => jsonResponse(page(url!.searchParams.get("scope") === "all" ? [letter, { ...letter, id: "l2", number: "LTR-2026-00002", can_approve: false }] : [])),
      "POST /api/v1/letters/l1/decision": (init) => (decisions.push(body(init)), jsonResponse({ ...letter, status: "approved", can_approve: false })),
    });
    renderWithProviders(<LettersPage />);
    expect(screen.queryByRole("tab", { name: "Templates" })).not.toBeInTheDocument();
    await userEvent.click(await screen.findByRole("tab", { name: "All requests" }));
    expect(await screen.findByText("LTR-2026-00002")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Approve" })).toHaveLength(1); // not the one this user may not approve
    await userEvent.click(screen.getByRole("button", { name: "Approve" }));
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Approve" }));
    await waitFor(() => expect(decisions).toEqual([{ approve: true, comment: null }]));
  });

  it("lets an employee download an issued letter and withdraw a pending request", async () => {
    routeFetch(fetchMock, {
      "GET /api/v1/letters": () =>
        jsonResponse(page([{ ...letter, status: "issued", can_approve: false, sha256: "a".repeat(64) }, { ...letter, id: "l3", number: "LTR-2026-00003", status: "requested", body: null, can_approve: false }])),
    });
    renderWithProviders(<LettersPage />);
    expect(await screen.findByRole("button", { name: "Download PDF" })).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Withdraw" })).toHaveLength(1);
    expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Prepare a letter" })).not.toBeInTheDocument();
  });
});
