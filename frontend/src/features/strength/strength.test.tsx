import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { Toaster } from "@/components/feedback";
import { AnalyticsPage } from "@/features/strength/AnalyticsPage";
import { AssetsPage } from "@/features/strength/AssetPages";
import { SecuritySettingsPage } from "@/features/strength/SecurityPages";
import { SurveyAnswerPage } from "@/features/strength/SurveyPages";
import { TravelPage } from "@/features/strength/TravelPages";
import { usePunch } from "@/features/strength/VerifiedPunch";
import { page, routeFetch } from "@/test/routes";
import { jsonResponse, renderWithProviders } from "@/test/utils";
import type { PeopleAnalytics } from "@/types/strength";

const auth = vi.hoisted(() => ({ permissions: [] as string[] }));
vi.mock("@/features/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "u-me", scope: "tenant", employee: { id: "e-me" }, tenant: { timezone: "Asia/Kolkata" }, permissions: auth.permissions },
    can: (...p: string[]) => p.every((x) => auth.permissions.includes(x)),
    canAny: (...p: string[]) => p.some((x) => auth.permissions.includes(x)),
    adopt: vi.fn(),
  }),
}));
vi.mock("@/features/entitlements/EntitlementGate", () => ({
  useEntitlement: () => ({ allowed: true }),
  useEntitlements: () => ({ data: ["strength.employee_pulse", "strength.employee_surveys", "strength.exit_surveys"].map((k) => ({ feature_key: k, allowed: true })) }),
}));

const fetchMock = vi.fn<typeof fetch>();
beforeEach(() => vi.stubGlobal("fetch", fetchMock));
afterEach(() => {
  fetchMock.mockReset();
  vi.unstubAllGlobals();
  auth.permissions = [];
});

const analytics = (over: Partial<PeopleAnalytics> = {}): PeopleAnalytics => ({
  start: "2025-11-01",
  end: "2026-10-27",
  timezone: "Asia/Kolkata",
  department_id: null,
  location_id: null,
  min_group_size: 5,
  headcount: 42,
  headcount_hidden: false,
  data_quality: { exited_without_exit_date: 2 },
  generated_at: "2026-10-27T10:00:00Z",
  sections: [
    { key: "headcount_trend", title: "Headcount", definition: "Joined and not exited.", available: true, reason: null, data: { series: [{ month: "2026-10", headcount: 42 }] } },
    { key: "movement", title: "Joiners and exits", definition: "Dates of joining.", available: true, reason: null, data: { joiners: [{ month: "2026-10", count: 3 }], exits: [{ month: "2026-10", count: 1 }], total_joiners: 3, total_exits: 1 } },
    {
      key: "breakdown",
      title: "Workforce",
      definition: "Current department.",
      available: true,
      reason: null,
      data: { by_department: [{ label: "Engineering", count: 39, suppressed: false }, { label: "Finance", count: null, suppressed: true }], by_location: [], by_employment_type: [] },
    },
    { key: "expenses", title: "Expenses", definition: "Approved claims.", available: false, reason: "no_permission", data: {} },
    {
      key: "attrition",
      title: "Attrition and retention",
      definition: "Exits ÷ average headcount.",
      available: true,
      reason: null,
      data: {
        monthly: [
          { month: "2026-09", opening: 44, closing: 44, average: 44, rate_pct: 0, suppressed: false },
          { month: "2026-10", opening: 44, closing: 43, average: 43.5, rate_pct: null, suppressed: true },
        ],
        months: 2,
        exits: 1,
        average_headcount: 42.8,
        period_rate_pct: 2.34,
        annualised_rate_pct: 14.04,
        retention: { cohort_date: "2026-08-31", cohort: 43, retained: 42, rate_pct: 97.67, suppressed: false },
      },
    },
  ],
  ...over,
});

describe("AnalyticsPage", () => {
  it("hides small groups, explains unavailable sections and data gaps", async () => {
    routeFetch(fetchMock, { "GET /api/v1/people-analytics": () => jsonResponse(analytics()), "GET /api/v1/org/departments": () => jsonResponse([]), "GET /api/v1/org/locations": () => jsonResponse([]) });
    renderWithProviders(<AnalyticsPage />);
    expect(await screen.findByText("fewer than 5")).toBeInTheDocument();
    expect(screen.getByText("You do not have permission to see this module's figures.")).toBeInTheDocument();
    expect(screen.getByText(/2 employee\(s\) are marked exited without a completed offboarding/)).toBeInTheDocument();
    expect(screen.getByText("42")).toBeInTheDocument();
    // Phase 17: attrition and retention, with a suppressed month shown as hidden, not as a rate.
    expect(screen.getByText("2.34%")).toBeInTheDocument();
    expect(screen.getByText("14.04%")).toBeInTheDocument();
    expect(screen.getByText("97.67%")).toBeInTheDocument();
    expect(screen.getByText("hidden (<5 exits)")).toBeInTheDocument();
  });

  it("shows nothing when a filter leaves too few people", async () => {
    routeFetch(fetchMock, {
      "GET /api/v1/people-analytics": () => jsonResponse(analytics({ headcount_hidden: true, sections: [] })),
      "GET /api/v1/org/departments": () => jsonResponse([]),
      "GET /api/v1/org/locations": () => jsonResponse([]),
    });
    renderWithProviders(<AnalyticsPage />);
    expect(await screen.findByText(/Fewer than 5 employees match these filters/)).toBeInTheDocument();
  });
});

describe("SurveyAnswerPage", () => {
  it("states the privacy model, requires answers and sends them", async () => {
    const respond = vi.fn((init?: RequestInit) => {
      expect(JSON.parse(String(init?.body)).answers).toEqual([{ question_id: "q1", number: 4 }]);
      return jsonResponse({}, 201);
    });
    routeFetch(fetchMock, {
      "GET /api/v1/surveys/s1/form": () =>
        jsonResponse({ survey_id: "s1", title: "Pulse", description: null, anonymous: true, privacy_note: "Anonymous: your answers are stored without your name.", questions: [{ id: "q1", position: 0, text: "How was your week?", type: "rating", options: null, required: true }] }),
      "POST /api/v1/surveys/s1/responses": respond,
      "GET /api/v1/surveys/mine": () => jsonResponse([]),
    });
    renderWithProviders(<><SurveyAnswerPage /><Toaster /></>, { path: "/surveys/:id/answer", url: "/surveys/s1/answer", routes: [{ path: "/surveys", element: <p>my surveys</p> }] });
    expect(await screen.findByText(/stored without your name/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Send answers" }));
    expect(await screen.findByText(/Answer all required questions/)).toBeInTheDocument();
    await userEvent.click(screen.getByLabelText("4"));
    await userEvent.click(screen.getByRole("button", { name: "Send answers" }));
    await waitFor(() => expect(respond).toHaveBeenCalled());
  });
});

describe("TravelPage", () => {
  it("validates dates before submitting a trip", async () => {
    auth.permissions = ["travel:request"];
    const create = vi.fn(() => jsonResponse({ id: "t1", status: "draft" }, 201));
    routeFetch(fetchMock, {
      "GET /api/v1/travel-requests": () => jsonResponse(page([])),
      "POST /api/v1/travel-requests": create,
      "GET /api/v1/travel-requests/t1": () => jsonResponse({}),
    });
    renderWithProviders(<TravelPage />, { routes: [{ path: "/travel/:id", element: <p>trip</p> }] });
    await userEvent.click(await screen.findByRole("button", { name: /New trip/ }));
    const dialog = screen.getByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText(/Destination/), "Mumbai");
    await userEvent.type(within(dialog).getByLabelText(/Purpose/), "Client workshop");
    fireEvent.change(within(dialog).getByLabelText(/Start date/), { target: { value: "2030-05-10" } });
    fireEvent.change(within(dialog).getByLabelText(/End date/), { target: { value: "2030-05-08" } });
    await userEvent.click(within(dialog).getByRole("button", { name: "Save draft" }));
    expect(await within(dialog).findByText("The trip must end on or after its start date.")).toBeInTheDocument();
    expect(create).not.toHaveBeenCalled();
    expect(screen.getByText(/does not book flights, hotels or transport/)).toBeInTheDocument();
  });
});

function PunchHarness() {
  const punch = usePunch(() => undefined);
  return (
    <>
      <button type="button" onClick={() => punch.start("in")}>Clock in now</button>
      {punch.element}
    </>
  );
}

describe("usePunch", () => {
  it("asks for consent when the company requires checks", async () => {
    routeFetch(fetchMock, {
      "GET /api/v1/attendance/verification/mine": () =>
        jsonResponse({ selfie_mode: "off", location_mode: "required", purpose_text: "We check your location at clock-in only.", consent_version: 1, selfie_consent: false, location_consent: false, exempt: false, outside_action: "flag", max_accuracy_m: 100, selfie_retention_days: 30, location_retention_days: 90, verified_punch_required: true }),
    });
    renderWithProviders(<PunchHarness />);
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    await new Promise((r) => setTimeout(r, 20));
    await userEvent.click(screen.getByRole("button", { name: "Clock in now" }));
    expect(await screen.findByText("We check your location at clock-in only.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "I agree to the location check" })).toBeInTheDocument();
  });

  it("clocks in directly when no checks are used", async () => {
    const clockIn = vi.fn(() => jsonResponse({}));
    routeFetch(fetchMock, {
      "GET /api/v1/attendance/verification/mine": () =>
        jsonResponse({ selfie_mode: "off", location_mode: "off", purpose_text: "", consent_version: 1, selfie_consent: false, location_consent: false, exempt: false, outside_action: "flag", max_accuracy_m: 100, selfie_retention_days: 30, location_retention_days: 90, verified_punch_required: false }),
      "POST /api/v1/attendance/clock-in": clockIn,
    });
    renderWithProviders(<PunchHarness />);
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    await new Promise((r) => setTimeout(r, 20));
    await userEvent.click(screen.getByRole("button", { name: "Clock in now" }));
    await waitFor(() => expect(clockIn).toHaveBeenCalled());
  });
});

describe("Strength admin pages", () => {
  it("says SMS setup is required instead of offering OTP", async () => {
    routeFetch(fetchMock, {
      "GET /api/v1/company/security/sso": () => jsonResponse({ configured: false, feature_available: true, protocol: "oidc", status: "unconfigured", redirect_uri: "http://acme.localhost/api/v1/auth/sso/oidc/callback", linked_users: 0, link_by_verified_email: false }),
      "GET /api/v1/company/security/otp": () => jsonResponse({ otp_login_enabled: false, feature_available: true, sms_configured: false, verified_users: 0 }),
    });
    renderWithProviders(<SecuritySettingsPage />);
    expect(await screen.findByText(/Setup required: no SMS provider is configured/)).toBeInTheDocument();
    expect(screen.getByDisplayValue("http://acme.localhost/api/v1/auth/sso/oidc/callback")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Turn on" })).not.toBeInTheDocument();
  });

  it("configures SAML with our entity ID and ACS shown and sends only SAML fields", async () => {
    let saved: Record<string, unknown> | null = null;
    const base = { configured: false, feature_available: true, protocol: "oidc", status: "unconfigured", redirect_uri: "x", linked_users: 0, link_by_verified_email: false, saml_sp_entity_id: "http://acme.localhost/api/v1/auth/sso/saml/metadata", saml_acs_url: "http://acme.localhost/api/v1/auth/sso/saml/acs", saml_sso_url: null, saml_certificate_sha256: null, saml_certificate_expires_at: null };
    routeFetch(fetchMock, {
      "GET /api/v1/company/security/sso": () => jsonResponse(base),
      "PUT /api/v1/company/security/sso": (init) => ((saved = JSON.parse(String(init?.body))), jsonResponse({ ...base, configured: true, protocol: "saml", status: "draft" })),
      "GET /api/v1/company/security/otp": () => jsonResponse({ otp_login_enabled: false, feature_available: true, sms_configured: false, verified_users: 0 }),
    });
    renderWithProviders(<SecuritySettingsPage />);
    await userEvent.selectOptions(await screen.findByLabelText("Protocol"), "saml");
    expect(screen.getByDisplayValue(base.saml_acs_url)).toBeInTheDocument();
    expect(screen.queryByLabelText("Client secret")).not.toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Button label"), "Okta");
    await userEvent.type(screen.getByLabelText("Identity provider entity ID"), "http://www.okta.com/exk1");
    await userEvent.type(screen.getByLabelText("Identity provider sign-in URL"), "https://acme.okta.com/app/sso/saml");
    await userEvent.type(screen.getByLabelText("Signing certificate (PEM)"), "MIIC");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(saved).toEqual({ protocol: "saml", display_name: "Okta", issuer: "http://www.okta.com/exk1", saml_sso_url: "https://acme.okta.com/app/sso/saml", saml_certificate: "MIIC" }));
  });

  it("lists assets with status labels", async () => {
    auth.permissions = ["assets:read"];
    routeFetch(fetchMock, {
      "GET /api/v1/assets": () =>
        jsonResponse(page([{ id: "a1", asset_tag: "LAP-1", category_id: "c", category: "Laptop", make: "Dell", model: "Latitude", serial_number: "SN1", status: "assigned", condition: "good", location_id: null, location: null, purchase_date: null, notes: null, version: 1, holder: { id: "e", employee_code: "E1", full_name: "Esha Employee" }, assigned_at: "2026-10-01T00:00:00Z", expected_return_date: null, created_at: "", updated_at: "" }])),
      "GET /api/v1/assets/summary": () => jsonResponse({ by_status: { available: 1, assigned: 1, in_maintenance: 0, lost: 0, retired: 0 }, by_category: [], overdue_returns: 0, assigned_employees: 1 }),
      "GET /api/v1/assets/categories": () => jsonResponse([]),
    });
    renderWithProviders(<AssetsPage />);
    const row = (await screen.findByText("LAP-1")).closest("tr")!;
    expect(within(row).getByText("Assigned")).toBeInTheDocument();
    expect(within(row).getByText("Esha Employee")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /New asset/ })).not.toBeInTheDocument();
  });
});
