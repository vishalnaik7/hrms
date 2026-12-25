import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AtsPage, JobBoardsPage } from "@/features/phase19/ChannelsPages";
import { CareerPathsPage, SuccessionPage, TalentGridPage } from "@/features/phase19/TalentPages";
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

// --- Job boards ------------------------------------------------------------------------------------

const boardProviders = [
  { key: "xml_feed", name: "Job aggregator feed (XML)", kind: "feed", live: true, description: "" },
  { key: "linkedin", name: "LinkedIn Jobs", kind: "api", live: false, description: "" },
];
const channel = {
  id: "c1",
  name: "Aggregator",
  provider: "xml_feed",
  provider_name: "Job aggregator feed (XML)",
  live: true,
  status: "active",
  auto_post: false,
  token_hint: "…ab12",
  last_fetched_at: null,
  fetch_count: 0,
  live_postings: 1,
  applications: 3,
  hired: 1,
  created_at: "2026-12-01T00:00:00Z",
};

describe("JobBoardsPage", () => {
  it("offers only connected providers and shows the feed address once", async () => {
    auth.permissions = ["recruitment:manage"];
    const posted: Record<string, unknown>[] = [];
    routeFetch(fetchMock, {
      "GET /api/v1/recruitment/job-boards/channels": () => jsonResponse([channel]),
      "GET /api/v1/recruitment/job-boards/providers": () => jsonResponse(boardProviders),
      "POST /api/v1/recruitment/job-boards/channels": (init) => (
        posted.push(body(init)),
        jsonResponse({ ...channel, id: "c2", name: "Indeed via feed", feed_token: "tok-secret", feed_urls: { xml: "http://acme.test/api/v1/job-feeds/tok-secret.xml", json: null } }, 201)
      ),
    });
    renderWithProviders(<JobBoardsPage />);
    expect(await screen.findByText("Aggregator")).toBeInTheDocument();
    expect(screen.getByText(/Not connected: LinkedIn Jobs/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Add channel" }));
    expect(screen.getByRole("option", { name: "LinkedIn Jobs (not connected)" })).toBeDisabled();
    const add = within(screen.getByRole("dialog")).getByRole("button", { name: "Add channel" });
    expect(add).toBeDisabled();
    await userEvent.type(screen.getByLabelText(/^Name/), "Indeed via feed");
    await userEvent.click(add);
    expect(await screen.findByLabelText("XML feed URL")).toHaveValue("http://acme.test/api/v1/job-feeds/tok-secret.xml");
    expect(posted).toEqual([{ provider: "xml_feed", name: "Indeed via feed", auto_post: false }]);
  });

  it("is read-only without recruitment:manage and posts a published job to chosen channels", async () => {
    auth.permissions = ["recruitment:read"];
    routeFetch(fetchMock, {
      "GET /api/v1/recruitment/job-boards/channels": () => jsonResponse([channel]),
      "GET /api/v1/recruitment/job-boards/providers": () => jsonResponse(boardProviders),
    });
    const view = renderWithProviders(<JobBoardsPage />);
    expect(await screen.findByText("Aggregator")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Add channel" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Disable" })).not.toBeInTheDocument();
    view.unmount();

    auth.permissions = ["recruitment:manage"];
    const posted: Record<string, unknown>[] = [];
    let live = false;
    routeFetch(fetchMock, {
      "GET /api/v1/recruitment/job-boards/channels": () => jsonResponse([channel]),
      "GET /api/v1/recruitment/job-boards/providers": () => jsonResponse(boardProviders),
      "GET /api/v1/recruitment/requisitions": () => jsonResponse(page([{ id: "r1", code: "REQ-1", title: "Platform Engineer" }])),
      "GET /api/v1/recruitment/job-boards/requisitions/r1/postings": () =>
        jsonResponse(live ? [{ id: "p1", channel_id: "c1", channel: "Aggregator", provider: "xml_feed", status: "live", visible: true, posted_at: null, removed_at: null, applications: 0 }] : []),
      "POST /api/v1/recruitment/job-boards/requisitions/r1/postings": (init) => (posted.push(body(init)), (live = true), jsonResponse([])),
    });
    renderWithProviders(<JobBoardsPage />);
    await userEvent.click(await screen.findByRole("tab", { name: "Postings" }));
    await userEvent.selectOptions(await screen.findByLabelText("Published job"), "r1");
    expect(await screen.findByText("Not posted to any channel yet.")).toBeInTheDocument();
    await userEvent.click(screen.getByLabelText("Aggregator"));
    await userEvent.click(screen.getByRole("button", { name: "Post job" }));
    await waitFor(() => expect(posted).toEqual([{ channel_ids: ["c1"] }]));
    expect(await screen.findByRole("button", { name: "Remove" })).toBeInTheDocument();
  });
});

// --- ATS -------------------------------------------------------------------------------------------

const atsConnection = {
  id: "a1",
  name: "Main ATS",
  provider: "generic_webhook",
  status: "active",
  secret_hint: "…wxyz",
  source_label: null,
  endpoint_path: "/api/v1/ats/inbound/a1",
  last_received_at: null,
  last_error: null,
  events: { processed: 4, failed: 1 },
  mappings: 0,
  created_at: "2026-12-01T00:00:00Z",
};

describe("AtsPage", () => {
  it("says which vendors are not connected, validates job ids and retries failed events", async () => {
    auth.permissions = ["ats:manage"];
    const mapped: Record<string, unknown>[] = [];
    let retried = 0;
    routeFetch(fetchMock, {
      "GET /api/v1/recruitment/ats/connections": () => jsonResponse([atsConnection]),
      "GET /api/v1/recruitment/ats/providers": () =>
        jsonResponse([
          { key: "generic_webhook", name: "Signed webhook", live: true, description: "" },
          { key: "greenhouse", name: "Greenhouse", live: false, description: "" },
        ]),
      "GET /api/v1/recruitment/ats/connections/a1/mappings": () => jsonResponse([]),
      "GET /api/v1/recruitment/ats/connections/a1/events": () =>
        jsonResponse(
          page([
            {
              id: 7,
              external_event_id: "evt-7",
              event_type: "application.created",
              job_id: "R-204",
              email: "asha@example.org",
              status: "failed",
              attempts: 1,
              last_error: "job R-204 is not mapped",
              next_attempt_at: null,
              candidate_id: "c1",
              application_id: null,
              received_at: "2026-12-10T10:00:00Z",
              processed_at: null,
            },
          ]),
        ),
      "GET /api/v1/recruitment/requisitions": () => jsonResponse(page([{ id: "r1", code: "REQ-1", title: "Platform Engineer" }])),
      "POST /api/v1/recruitment/ats/connections/a1/mappings": (init) => (mapped.push(body(init)), jsonResponse({ id: "m1", requeued_events: 1 }, 201)),
      "POST /api/v1/recruitment/ats/connections/a1/events/retry": () => ((retried += 1), jsonResponse({ requeued: 1, now_processed: 1 })),
    });
    renderWithProviders(<AtsPage />);
    expect(await screen.findByText(/Greenhouse are not connected/)).toBeInTheDocument();
    expect(await screen.findByText("job R-204 is not mapped")).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText(/^ATS job id/), "R 204!");
    expect(screen.getByText("1–120 letters, digits or . _ : -")).toBeInTheDocument();
    await userEvent.clear(screen.getByLabelText(/^ATS job id/));
    await userEvent.type(screen.getByLabelText(/^ATS job id/), "R-204");
    await userEvent.selectOptions(screen.getByLabelText("Requisition"), "r1");
    await userEvent.click(screen.getByRole("button", { name: "Add mapping" }));
    await waitFor(() => expect(mapped).toEqual([{ external_job_id: "R-204", requisition_id: "r1" }]));
    await userEvent.click(screen.getByRole("button", { name: "Retry failed" }));
    await waitFor(() => expect(retried).toBe(1));
  });
});

// --- Succession ------------------------------------------------------------------------------------

const role = {
  id: "cr1",
  title: "Head of Engineering",
  designation_id: null,
  designation: null,
  department_id: null,
  department: null,
  incumbent_employee_id: "e-maya",
  incumbent: "Maya Manager",
  criticality: "high",
  vacancy_risk: "medium",
  notes: null,
  status: "active",
  bench: { ready_now: 0, one_to_two_years: 0, three_plus_years: 0, pending: 1 },
  at_risk: true,
  updated_at: "2026-12-01T00:00:00Z",
};
const nomination = {
  id: "n1",
  employee_id: "e-ravi",
  employee_name: "Ravi Report",
  employee_code: "E00002",
  current_designation: "Engineer",
  readiness: "ready_now",
  rationale: "Led the platform rewrite",
  development_plan: null,
  status: "nominated",
  nominated_by: "Hema HR",
  decided_by: null,
  decided_at: null,
  decision_comment: null,
  created_at: "2026-12-01T00:00:00Z",
  can_decide: true,
};

describe("SuccessionPage", () => {
  it("shows the bench, needs a reason to reject and sends approvals", async () => {
    auth.permissions = ["succession:approve"];
    const decided: Record<string, unknown>[] = [];
    routeFetch(fetchMock, {
      "GET /api/v1/succession/roles": () => jsonResponse({ items: [role], summary: { roles: 1, at_risk: 1, with_ready_now: 0, pending_nominations: 1 } }),
      "GET /api/v1/succession/roles/cr1": () => jsonResponse({ ...role, nominations: [nomination] }),
      "POST /api/v1/succession/nominations/n1/decide": (init) => (
        decided.push(body(init)),
        jsonResponse({ ...role, at_risk: false, nominations: [{ ...nomination, status: "approved", can_decide: false }] })
      ),
    });
    renderWithProviders(<SuccessionPage />);
    expect(await screen.findByText("Ravi Report")).toBeInTheDocument();
    expect(screen.getByText("no ready-now successor")).toBeInTheDocument();
    // Approvers cannot add roles or nominate.
    expect(screen.queryByRole("button", { name: "Add critical role" })).not.toBeInTheDocument();
    expect(screen.queryByText("Nominate a successor")).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Reject" }));
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Reject" }));
    expect(decided).toEqual([]); // no reason, nothing sent
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Cancel" }));
    await userEvent.click(screen.getByRole("button", { name: "Approve" }));
    expect(screen.getByText(/does not promote, move or change anyone/)).toBeInTheDocument();
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Approve" }));
    await waitFor(() => expect(decided).toEqual([{ approve: true, comment: null }]));
    expect(await screen.findByText("approved")).toBeInTheDocument();
  });
});

// --- 9-box -----------------------------------------------------------------------------------------

const LABELS: Record<string, string> = {
  "1-3": "High potential, performance below expectations",
  "2-3": "High potential, growing performance",
  "3-3": "High potential, high performance",
  "1-2": "Moderate potential, performance below expectations",
  "2-2": "Core contributor",
  "3-2": "High performer, moderate potential",
  "1-1": "Performance and potential both need attention",
  "2-1": "Solid contributor, limited stated potential",
  "3-1": "Trusted professional",
};
const LV = ["", "low", "medium", "high"];

describe("TalentGridPage", () => {
  it("places only people with both inputs and submits a written potential assessment", async () => {
    auth.permissions = ["talent:assess"];
    const saved: Record<string, unknown>[] = [];
    routeFetch(fetchMock, {
      "GET /api/v1/talent/cycles": () => jsonResponse([{ id: "cy1", name: "H2 review", status: "active", period_end: "2026-12-31" }]),
      "GET /api/v1/talent/cycles/cy1/grid": () =>
        jsonResponse({
          cycle: { id: "cy1", name: "H2 review", status: "active" },
          boxes: Object.entries(LABELS).map(([k, label]) => {
            const [perf, pot] = k.split("-").map(Number);
            return { performance: perf, potential: pot, performance_level: LV[perf!], potential_level: LV[pot!], label, count: k === "3-3" ? 1 : 0 };
          }),
          placed: [{ employee_id: "e1", employee_name: "Ravi Report", employee_code: "E1", department: null, final_rating: 5, potential: 3, potential_status: "submitted", calibrated: false, performance: 3, box: LABELS["3-3"] }],
          not_placed: [{ employee_id: "e2", employee_name: "Indira Indirect", employee_code: "E2", department: null, final_rating: 4, potential: null, potential_status: null, calibrated: false, reason: "no submitted potential assessment" }],
          rules: "Performance: completed review's final rating.",
        }),
      "GET /api/v1/talent/cycles/cy1/assessments/e2": () => jsonResponse(null),
      "PUT /api/v1/talent/cycles/cy1/assessments/e2": (init) => (
        saved.push(body(init)),
        jsonResponse({ id: "pa", cycle_id: "cy1", employee_id: "e2", potential: 3, rationale: "x", status: "submitted", version: 2 })
      ),
    });
    renderWithProviders(<TalentGridPage />);
    const cells = await screen.findAllByRole("gridcell");
    expect(cells).toHaveLength(9);
    expect(screen.getByRole("gridcell", { name: `${LABELS["3-3"]}: 1` })).toBeInTheDocument();
    expect(screen.getByText(/Not placed: no submitted potential assessment/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Assess potential" }));
    const dialog = await screen.findByRole("dialog");
    const submit = within(dialog).getByRole("button", { name: "Submit" });
    expect(submit).toBeDisabled(); // evidence is required
    await userEvent.click(within(dialog).getByLabelText("High"));
    await userEvent.type(within(dialog).getByLabelText(/^Evidence/), "Runs design reviews for two teams");
    await userEvent.click(submit);
    await waitFor(() => expect(saved).toEqual([{ potential: 3, rationale: "Runs design reviews for two teams", submit: true, version: null }]));
  });
});

// --- Career paths ----------------------------------------------------------------------------------

describe("CareerPathsPage", () => {
  it("shows a guidance checklist with unknowns and sends interest; tabs follow permissions", async () => {
    auth.permissions = ["employees:read:self"];
    const sent: Record<string, unknown>[] = [];
    routeFetch(fetchMock, {
      "GET /api/v1/career-paths/me": () =>
        jsonResponse({
          employee_id: "e-me",
          employee_name: "Esha Employee",
          designation: "Engineer",
          in_role_since: "2024-01-15",
          months_in_role: 35,
          latest_rating: null,
          note: "Guidance only. Meeting every item does not mean a promotion.",
          steps: [
            {
              step_id: "s1",
              path: "Engineering ladder",
              to_designation_id: "d2",
              to_designation: "Senior Engineer",
              expectations: "Owns a service end to end",
              checks: [
                { item: "time_in_role", label: "At least 12 months in the current role", status: "met", detail: "35 months" },
                { item: "rating", label: "Latest final rating of at least 4", status: "unknown", detail: "No completed review yet" },
              ],
              met: 1,
              total: 2,
              skill_gaps: [],
              interest: null,
            },
          ],
        }),
      "POST /api/v1/career-paths/interests": (init) => (sent.push(body(init)), jsonResponse({ id: "i1", status: "open" }, 201)),
    });
    renderWithProviders(<CareerPathsPage />);
    expect(await screen.findByText("Senior Engineer · Engineering ladder")).toBeInTheDocument();
    expect(screen.getByText("Unknown")).toBeInTheDocument();
    expect(screen.getByText("Guidance only. Meeting every item does not mean a promotion.")).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Interests" })).not.toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Manage paths" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "I'm interested" }));
    await userEvent.type(screen.getByLabelText(/^Note/), "Keen to grow");
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(sent).toEqual([{ step_id: "s1", note: "Keen to grow" }]));
  });

  it("lets HR build steps and refuses a step to the same designation", async () => {
    auth.permissions = ["performance:manage"];
    const steps: Record<string, unknown>[] = [];
    routeFetch(fetchMock, {
      "GET /api/v1/career-paths/me": () => jsonResponse({ employee_id: "e-me", employee_name: "HR", designation: null, in_role_since: "2024-01-15", months_in_role: 1, latest_rating: null, note: "Guidance only.", steps: [] }),
      "GET /api/v1/career-paths": () => jsonResponse([{ id: "p1", name: "Engineering ladder", description: null, status: "active", steps: [], updated_at: "2026-12-01T00:00:00Z" }]),
      "GET /api/v1/org/designations": () => jsonResponse([{ id: "d1", title: "Engineer", level: 1 }, { id: "d2", title: "Senior Engineer", level: 2 }]),
      "GET /api/v1/career-paths/interests": () => jsonResponse([]),
      "POST /api/v1/career-paths/p1/steps": (init) => (steps.push(body(init)), jsonResponse({ id: "p1", name: "Engineering ladder", description: null, status: "active", steps: [], updated_at: "2026-12-01T00:00:00Z" })),
    });
    renderWithProviders(<CareerPathsPage />);
    expect(await screen.findByRole("tab", { name: "Interests" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("tab", { name: "Manage paths" }));
    await userEvent.selectOptions(await screen.findByLabelText("Path"), "p1");
    await userEvent.selectOptions(screen.getByLabelText("From designation"), "d1");
    await userEvent.selectOptions(screen.getByLabelText(/^To designation/), "d1");
    expect(screen.getByText("Choose a different designation")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Add step" })).toBeDisabled();
    await userEvent.selectOptions(screen.getByLabelText(/^To designation/), "d2");
    await userEvent.selectOptions(screen.getByLabelText("Minimum final rating"), "4");
    await userEvent.click(screen.getByRole("button", { name: "Add step" }));
    await waitFor(() => expect(steps).toEqual([{ from_designation_id: "d1", to_designation_id: "d2", min_months_in_role: 12, min_rating: 4, expectations: null }]));
  });
});
