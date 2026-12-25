import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { Review } from "@/api/phase14";
import { LearningPage } from "@/features/learning/LearningPages";
import { ReviewPage } from "@/features/performance/PerformancePages";
import { routeFetch } from "@/test/routes";
import { jsonResponse, renderWithProviders } from "@/test/utils";

const auth = vi.hoisted(() => ({ permissions: [] as string[] }));
vi.mock("@/features/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "u1", employee: { id: "e1" }, permissions: auth.permissions },
    can: (...p: string[]) => p.every((x) => auth.permissions.includes(x)),
    canAny: (...p: string[]) => p.some((x) => auth.permissions.includes(x)),
  }),
}));
vi.mock("react-router", async (orig) => ({ ...(await orig<typeof import("react-router")>()), useParams: () => ({ id: "r1" }) }));

const fetchMock = vi.fn<typeof fetch>();
beforeEach(() => vi.stubGlobal("fetch", fetchMock));
afterEach(() => {
  fetchMock.mockReset();
  vi.unstubAllGlobals();
  auth.permissions = [];
});

const review = (over: Partial<Review>): Review => ({
  id: "r1",
  cycle: { id: "c1", name: "H2 review", status: "active", competencies: [{ key: "delivery", label: "Delivery" }] },
  employee_id: "e1",
  employee_name: "Esha Employee",
  manager_name: "Maya Manager",
  status: "calibration",
  my_role: "self",
  self_assessment: { summary: "I shipped the migration.", competencies: { delivery: 4 } },
  manager_assessment: null,
  manager_rating: null,
  final_rating: null,
  calibration_note: null,
  acknowledged_at: null,
  feedback: { requested: 3, submitted: 2, min_responses: 3, visible: false, averages: {}, comments: [], reviewers: null },
  history: [{ action: "self_submitted", from_status: "self_review", to_status: "manager_review", at: "2026-11-01T10:00:00Z" }],
  ...over,
});

describe("ReviewPage", () => {
  it("shows the employee their self assessment and hides 360 feedback below the threshold", async () => {
    routeFetch(fetchMock, { "GET /api/v1/performance/reviews/r1": () => jsonResponse(review({})) });
    renderWithProviders(<ReviewPage />);
    expect(await screen.findByText("I shipped the migration.")).toBeInTheDocument();
    expect(screen.getByText(/shown once at least 3 people have answered, without names/)).toBeInTheDocument();
    expect(screen.queryByText("Calibration")).not.toBeInTheDocument();
  });

  it("offers calibration only to HR with performance:manage", async () => {
    auth.permissions = ["performance:manage"];
    let sent: unknown = null;
    routeFetch(fetchMock, {
      "GET /api/v1/performance/reviews/r1": () => jsonResponse(review({ my_role: "hr", manager_rating: 4 })),
      "POST /api/v1/performance/reviews/r1/calibrate": (init) => ((sent = JSON.parse(String(init?.body))), jsonResponse(review({ my_role: "hr", status: "completed", final_rating: 3 }))),
    });
    renderWithProviders(<ReviewPage />);
    await userEvent.selectOptions(await screen.findByLabelText("Final rating (1–5)"), "3");
    await userEvent.type(screen.getByLabelText(/Reason/), "Calibrated against the department");
    await userEvent.click(screen.getByRole("button", { name: "Save final rating" }));
    await waitFor(() => expect(sent).toEqual({ final_rating: 3, note: "Calibrated against the department" }));
  });
});

describe("LearningPage", () => {
  it("lists published courses and self-enrols", async () => {
    let enrolled = false;
    routeFetch(fetchMock, {
      "GET /api/v1/learning/courses": () =>
        jsonResponse({ items: [{ id: "k1", title: "Secure coding", description: "", category: "Security", format: "online", duration_hours: "3.0", provider: null, url: null, skills: [{ skill: "security", level: 3 }], status: "published", certificate_validity_months: 12, enrolled: 0, completed: 0 }], total: 1, page: 1, page_size: 25 }),
      "POST /api/v1/learning/courses/k1/enrolments": () => ((enrolled = true), jsonResponse([], 201)),
    });
    renderWithProviders(<LearningPage />);
    expect(await screen.findByText("Secure coding")).toBeInTheDocument();
    expect(screen.getByText(/security \(level 3\)/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Enrol" }));
    await waitFor(() => expect(enrolled).toBe(true));
    expect(screen.queryByRole("tab", { name: "Manage courses" })).not.toBeInTheDocument();
  });
});
