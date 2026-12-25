import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { RosterDetail } from "@/api/phase19";
import { addDays, mondayOf } from "@/api/phase19";
import { BiometricPage } from "@/features/phase19/BiometricPage";
import { CareersSettingsPage, PublicCareersPage, PublicJobPage } from "@/features/phase19/CareersPages";
import { CompOffPage } from "@/features/phase19/CompOffPage";
import { MySchedulePage, RosterDetailPage, RostersPage } from "@/features/phase19/RosterPages";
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
const err = (status: number, code: string, message: string) => jsonResponse({ error: { code, message, details: [] } }, status);
const shift = { id: "s-day", name: "Day", code: "DAY", start_time: "09:00:00", end_time: "17:00:00", color: null, status: "active" };

// --- Rosters ---------------------------------------------------------------------------------------

describe("MySchedulePage", () => {
  it("shows published days with their source and validates availability before sending", async () => {
    const week = mondayOf(new Date());
    const posted: Record<string, unknown>[] = [];
    routeFetch(fetchMock, {
      "GET /api/v1/rosters/me": () =>
        jsonResponse(
          Array.from({ length: 14 }, (_, i) => ({
            work_date: addDays(week, i),
            is_working_day: i === 0,
            day_type: i === 0 ? "working" : "weekly_off",
            holiday_name: null,
            shift_id: i === 0 ? "s-day" : null,
            shift_name: i === 0 ? "Day" : null,
            scheduled_start: null,
            scheduled_end: null,
            scheduled_minutes: i === 0 ? 480 : 0,
            source: i === 0 ? "roster" : "calendar",
          })),
        ),
      "GET /api/v1/rosters/availability": () => jsonResponse([]),
      "GET /api/v1/shifts": () => jsonResponse([shift]),
      "POST /api/v1/rosters/availability": (init) => (posted.push(body(init)), jsonResponse({ id: "a1" }, 201)),
    });
    renderWithProviders(<MySchedulePage />);
    expect(await screen.findByText("Roster")).toBeInTheDocument();
    expect(screen.getByText("8h")).toBeInTheDocument();
    expect(screen.getByText("No availability entered")).toBeInTheDocument();
    const add = screen.getByRole("button", { name: "Add" });
    expect(add).toBeDisabled();
    await userEvent.type(screen.getByLabelText(/^From/), "2020-01-01");
    expect(screen.getByText("Choose today or later")).toBeInTheDocument();
    expect(add).toBeDisabled();
    const future = addDays(week, 21);
    await userEvent.clear(screen.getByLabelText(/^From/));
    await userEvent.type(screen.getByLabelText(/^From/), future);
    await userEvent.selectOptions(screen.getByLabelText("Type"), "preferred_shift");
    expect(add).toBeDisabled(); // a preferred shift needs the shift
    await userEvent.selectOptions(screen.getByLabelText(/^Shift/), "s-day");
    await userEvent.click(add);
    await waitFor(() => expect(posted).toEqual([{ start_date: future, end_date: future, kind: "preferred_shift", shift_template_id: "s-day", note: null }]));
  });
});

describe("RostersPage", () => {
  it("refuses people who cannot plan or approve", () => {
    auth.permissions = ["attendance:punch"];
    renderWithProviders(<RostersPage />);
    expect(screen.getByText("You cannot plan or approve rosters")).toBeInTheDocument();
  });

  it("gives approvers no planning controls", async () => {
    auth.permissions = ["rosters:approve"];
    routeFetch(fetchMock, { "GET /api/v1/rosters": () => jsonResponse(page([])) });
    renderWithProviders(<RostersPage />);
    expect(await screen.findByText("No rosters")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "New roster" })).not.toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Rotation" })).not.toBeInTheDocument();
  });

  it("validates the period when a planner creates a roster", async () => {
    auth.permissions = ["rosters:manage"];
    const posted: Record<string, unknown>[] = [];
    routeFetch(fetchMock, {
      "GET /api/v1/rosters": () => jsonResponse(page([])),
      "GET /api/v1/org/departments": () => jsonResponse([{ id: "d1", name: "Support" }]),
      "POST /api/v1/rosters": (init) => (posted.push(body(init)), jsonResponse({ id: "r1" }, 201)),
    });
    renderWithProviders(<RostersPage />);
    await userEvent.click(await screen.findByRole("button", { name: "New roster" }));
    await userEvent.type(screen.getByLabelText(/^Name/), "January support");
    const end = screen.getByLabelText(/^To/);
    await userEvent.clear(end);
    await userEvent.type(end, "2030-12-31");
    expect(screen.getByText("At most 62 days")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Create" })).toBeDisabled();
    await userEvent.clear(end);
    await userEvent.type(end, addDays((screen.getByLabelText(/^From/) as HTMLInputElement).value, 6));
    await userEvent.selectOptions(screen.getByLabelText("Department"), "d1");
    await userEvent.click(screen.getByRole("button", { name: "Create" }));
    await waitFor(() => expect(posted[0]).toMatchObject({ name: "January support", department_id: "d1" }));
  });
});

const detail = (over: Partial<RosterDetail> = {}): RosterDetail => ({
  id: "r1",
  name: "Week 1",
  department_id: null,
  department: "Support",
  period_start: "2030-01-07",
  period_end: "2030-01-08",
  status: "draft",
  employees: 1,
  entries: 1,
  submitted_at: null,
  decided_at: null,
  published_at: null,
  version: 1,
  note: null,
  decision_comment: null,
  employees_total: 1,
  page: 1,
  page_size: 100,
  rows: [
    {
      employee_id: "e1",
      employee_name: "Asha Rao",
      employee_code: "E1",
      entries: [{ work_date: "2030-01-07", kind: "shift", shift_template_id: "s-day", source: "manual", note: null, published_kind: null, published_shift_id: null }],
    },
  ],
  shifts: [shift],
  can_edit: true,
  can_submit: true,
  can_decide: false,
  can_revise: false,
  can_cancel: true,
  can_override: false,
  ...over,
});

describe("RosterDetailPage", () => {
  it("blocks submission while rule errors exist and saves a cell", async () => {
    auth.permissions = ["rosters:manage"];
    const puts: Record<string, unknown>[] = [];
    routeFetch(fetchMock, {
      "GET /api/v1/rosters/r1": () => jsonResponse(detail()),
      "GET /api/v1/rosters/r1/conflicts": () =>
        jsonResponse({ items: [{ employee_id: "e1", employee_name: "Asha Rao", work_date: "2030-01-07", code: "rest", severity: "error", message: "Only 8 h rest before this shift (minimum 11 h)" }], errors: 1, warnings: 0 }),
      "GET /api/v1/rosters/r1/history": () => jsonResponse([]),
      "GET /api/v1/rosters/rotation/groups": () => jsonResponse([]),
      "PUT /api/v1/rosters/r1/entries": (init) => (puts.push(body(init)), jsonResponse({ changed: 1, removed: 0, version: 2 })),
    });
    renderWithProviders(<RosterDetailPage />, { path: "/rosters/:id", url: "/rosters/r1" });
    expect(await screen.findByText(/Only 8 h rest/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Submit" })).toBeDisabled();
    expect(screen.getByText(/Fix the 1 rule error/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Asha Rao 2030-01-08: not planned" }));
    await userEvent.selectOptions(screen.getByLabelText("Plan"), "off");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(puts).toEqual([{ items: [{ employee_id: "e1", work_date: "2030-01-08", kind: "off", shift_template_id: null }], remove: [] }]));
  });

  it("requires a reason to reject and shows approvers no editing", async () => {
    auth.permissions = ["rosters:approve"];
    const decisions: Record<string, unknown>[] = [];
    routeFetch(fetchMock, {
      "GET /api/v1/rosters/r1": () => jsonResponse(detail({ status: "submitted", can_edit: false, can_submit: false, can_cancel: false, can_decide: true })),
      "GET /api/v1/rosters/r1/conflicts": () => jsonResponse({ items: [], errors: 0, warnings: 0 }),
      "GET /api/v1/rosters/r1/history": () => jsonResponse([{ id: 1, action: "submitted", from_status: "draft", to_status: "submitted", actor: "Priya", comment: null, data: null, created_at: "2029-12-30T10:00:00Z" }]),
      "POST /api/v1/rosters/r1/decide": (init) => (decisions.push(body(init)), jsonResponse({ id: "r1", status: "rejected" })),
    });
    renderWithProviders(<RosterDetailPage />, { path: "/rosters/:id", url: "/rosters/r1" });
    expect(await screen.findByText(/by Priya/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Asha Rao 2030-01-07: DAY" })).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Apply rotation" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Reject" }));
    const dialog = screen.getByRole("dialog");
    await userEvent.click(within(dialog).getByRole("button", { name: "Reject" }));
    expect(decisions).toEqual([]);
    await userEvent.type(within(dialog).getByLabelText(/Reason/), "Too many nights");
    await userEvent.click(within(dialog).getByRole("button", { name: "Reject" }));
    await waitFor(() => expect(decisions).toEqual([{ approve: false, comment: "Too many nights" }]));
  });
});

// --- Biometric ---------------------------------------------------------------------------------------

describe("BiometricPage", () => {
  it("offers only connected adapters and shows the new secret once", async () => {
    auth.permissions = ["biometric:manage"];
    const created: Record<string, unknown>[] = [];
    routeFetch(fetchMock, {
      "GET /api/v1/biometric/health": () =>
        jsonResponse([{ id: "d0", name: "Gate", serial_number: "G-1", provider: "generic_push", location_id: null, location: null, status: "active", health: "offline", secret_hint: "…ab12", duplicate_window_seconds: 60, last_seen_at: null, last_event_at: null, last_error: null, created_at: "", last_24h: { failed: 2 } }]),
      "GET /api/v1/biometric/providers": () =>
        jsonResponse([
          { key: "generic_push", name: "Generic signed push", live: true, description: "Signed JSON push" },
          { key: "zkteco_adms", name: "ZKTeco ADMS", live: false, description: "Not connected" },
        ]),
      "GET /api/v1/org/locations": () => jsonResponse([]),
      "POST /api/v1/biometric/devices": (init) => (created.push(body(init)), jsonResponse({ id: "d1", name: "Lobby", serial_number: "L-1", secret: "s3cr3t-value" }, 201)),
    });
    renderWithProviders(<BiometricPage />);
    expect(await screen.findByText("offline")).toBeInTheDocument();
    expect(screen.getByText("2 failed")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Add device" }));
    expect(screen.getByRole("option", { name: "ZKTeco ADMS (not connected)" })).toBeDisabled();
    await userEvent.type(screen.getByLabelText(/^Name/), "Lobby");
    await userEvent.type(screen.getByLabelText(/^Serial number/), "L 1");
    expect(screen.getByText("3–64 letters, digits or . _ : -")).toBeInTheDocument();
    await userEvent.clear(screen.getByLabelText(/^Serial number/));
    await userEvent.type(screen.getByLabelText(/^Serial number/), "L-1");
    await userEvent.click(screen.getByRole("button", { name: "Add" }));
    expect(await screen.findByLabelText("Secret value")).toHaveValue("s3cr3t-value");
    expect(created[0]).toMatchObject({ name: "Lobby", serial_number: "L-1", provider: "generic_push" });
    await userEvent.click(screen.getByRole("button", { name: "I have saved it" }));
    expect(screen.queryByLabelText("Secret value")).not.toBeInTheDocument();
  });
});

// --- Comp-off ----------------------------------------------------------------------------------------

describe("CompOffPage", () => {
  it("explains when comp-off is off", async () => {
    auth.permissions = ["leave:request"];
    routeFetch(fetchMock, {
      "GET /api/v1/comp-off/balance": () => jsonResponse({ enabled: false, balance: "0", credits: [], usage: [] }),
      "GET /api/v1/comp-off/eligible-days": () => err(409, "comp_off_disabled", "Compensatory off is not enabled"),
      "GET /api/v1/comp-off/requests": () => jsonResponse(page([])),
    });
    renderWithProviders(<CompOffPage />);
    expect(await screen.findByText("Comp-off is not enabled")).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Settings" })).not.toBeInTheDocument();
  });

  it("limits a claim to what attendance supports and needs a reason", async () => {
    auth.permissions = ["leave:request"];
    const posted: Record<string, unknown>[] = [];
    routeFetch(fetchMock, {
      "GET /api/v1/comp-off/balance": () => jsonResponse({ enabled: true, balance: "1.0", credits: [], usage: [] }),
      "GET /api/v1/comp-off/eligible-days": () =>
        jsonResponse({ items: [{ work_date: "2026-12-12", eligible: true, max_days: "0.5", reason: null, day_type: "weekly_off", worked_minutes: 300, scheduled_minutes: 0 }], checked_days: 1 }),
      "GET /api/v1/comp-off/requests": () => jsonResponse(page([])),
      "POST /api/v1/comp-off/requests": (init) => (posted.push(body(init)), jsonResponse({ id: "c1" }, 201)),
    });
    renderWithProviders(<CompOffPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Claim" }));
    const select = screen.getByLabelText(/^Days/);
    expect(within(select).queryByRole("option", { name: "Full day" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Request" })).toBeDisabled();
    await userEvent.type(screen.getByLabelText(/extra work/), "Release weekend");
    await userEvent.click(screen.getByRole("button", { name: "Request" }));
    await waitFor(() => expect(posted).toEqual([{ work_date: "2026-12-12", days: "0.5", reason: "Release weekend" }]));
  });

  it("lets a manager reject only with a reason", async () => {
    auth.permissions = ["leave:approve"];
    const decided: Record<string, unknown>[] = [];
    const req = { id: "c9", employee_id: "e2", employee_name: "Ravi K", work_date: "2026-12-06", day_type: "holiday", worked_minutes: 480, extra_minutes: 480, days: "1.0", reason: "Go-live", status: "pending", review_comment: null, reviewed_at: null, expires_on: null, expired_days: null, created_at: "" };
    routeFetch(fetchMock, {
      "GET /api/v1/comp-off/requests": () => jsonResponse(page([req])),
      "POST /api/v1/comp-off/requests/c9/decide": (init) => (decided.push(body(init)), jsonResponse({ ...req, status: "rejected" })),
    });
    renderWithProviders(<CompOffPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Reject" }));
    const dialog = screen.getByRole("dialog");
    await userEvent.click(within(dialog).getByRole("button", { name: "Reject comp-off" }));
    expect(decided).toEqual([]);
    await userEvent.type(within(dialog).getByLabelText(/Reason/), "Not pre-approved");
    await userEvent.click(within(dialog).getByRole("button", { name: "Reject comp-off" }));
    await waitFor(() => expect(decided).toEqual([{ approve: false, comment: "Not pre-approved" }]));
  });
});

// --- Career portal -------------------------------------------------------------------------------------

describe("Career portal", () => {
  it("needs a privacy notice before the page can go live", async () => {
    auth.permissions = ["recruitment:manage"];
    routeFetch(fetchMock, {
      "GET /api/v1/recruitment/careers/settings": () => jsonResponse({ enabled: false, headline: null, intro: null, privacy_notice: null, min_fill_seconds: 3, published_jobs: 2, applications_this_month: 0 }),
    });
    renderWithProviders(<CareersSettingsPage />);
    await userEvent.click(await screen.findByLabelText("Publish the career page"));
    expect(screen.getByText("Required before the page can go live")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
  });

  it("shows a missing page without leaking why", async () => {
    routeFetch(fetchMock, { "GET /api/v1/careers/site": () => err(404, "not_found", "This company has no public careers page") });
    renderWithProviders(<PublicCareersPage />);
    expect(await screen.findByText("No career page")).toBeInTheDocument();
  });

  it("lists open jobs and applies only with consent and a resume", async () => {
    const sent: FormData[] = [];
    routeFetch(fetchMock, {
      "GET /api/v1/careers/site": () => jsonResponse({ company: "Acme", headline: "Build with us", intro: null, privacy_notice: "We keep data for a year." }),
      "GET /api/v1/careers/jobs/j1": () => jsonResponse({ id: "j1", title: "Platform Engineer", department: "Engineering", location: "Pune", employment_type: "full_time", workplace: "hybrid", published_at: null, deadline: null, description: "Build it", skills: ["Python"] }),
      "GET /api/v1/careers/jobs/j1/form": () => jsonResponse({ token: "123.abc", expires_in: 7200 }),
      "POST /api/v1/careers/jobs/j1/apply": (init) => (sent.push(init!.body as FormData), jsonResponse({ reference: "CH-ABC123", status_token: "tok-xyz-1234567", job_title: "Platform Engineer", message: "Your application has been received." }, 201)),
    });
    renderWithProviders(<PublicJobPage />, { path: "/careers/jobs/:id", url: "/careers/jobs/j1?ch=0b6f3c2e-9a51-4c1e-8f3a-2d7e5b9c1a40" });
    expect(await screen.findByRole("heading", { name: "Platform Engineer" })).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText(/^First name/), "Asha");
    await userEvent.type(screen.getByLabelText(/^Last name/), "Rao");
    await userEvent.type(screen.getByLabelText(/^E-mail/), "asha@example");
    expect(screen.getByText("Enter a valid e-mail address")).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText(/^E-mail/), ".org");
    await userEvent.upload(screen.getByLabelText(/^Resume/), new File(["%PDF-1.4"], "cv.pdf", { type: "application/pdf" }));
    const send = screen.getByRole("button", { name: "Send application" });
    expect(send).toBeDisabled();
    await userEvent.click(screen.getByLabelText(/I have read the privacy notice/));
    await waitFor(() => expect(send).toBeEnabled());
    await userEvent.click(send);
    expect(await screen.findByText("CH-ABC123")).toBeInTheDocument();
    const form = sent[0]!;
    expect(form.get("form_token")).toBe("123.abc");
    expect(form.get("consent")).toBe("true");
    expect(form.get("website")).toBe("");
    expect((form.get("resume") as File).name).toBe("cv.pdf");
    expect(form.get("channel")).toBe("0b6f3c2e-9a51-4c1e-8f3a-2d7e5b9c1a40"); // job-board attribution from the feed link
  });
});
