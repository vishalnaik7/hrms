import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { CompanyProfilePage } from "@/features/admin/CompanyProfilePage";
import { apiError, jsonResponse, renderWithProviders } from "@/test/utils";

const refresh = vi.hoisted(() => vi.fn(async () => {}));
vi.mock("@/features/auth/AuthProvider", () => ({ useAuth: () => ({ refresh }) }));

const fetchMock = vi.fn<typeof fetch>();
const settings = {
  tenant_id: "o1",
  slug: "acme",
  hostname: "acme.localhost",
  status: "active",
  display_name: "Acme Corporation",
  legal_name: null,
  business_email: null,
  country: "IN",
  created_at: "2026-01-01T00:00:00Z",
  timezone: "Asia/Kolkata",
  default_currency: "INR",
  fiscal_year_start_month: 4,
  work_week: [1, 2, 3, 4, 5],
  website: null,
  phone: null,
  address_line1: null,
  address_line2: null,
  city: null,
  region: null,
  postal_code: null,
  logo_url: null,
  updated_at: "2026-10-24T00:00:00Z",
};

beforeEach(() => vi.stubGlobal("fetch", fetchMock));
afterEach(() => {
  fetchMock.mockReset();
  refresh.mockClear();
  vi.unstubAllGlobals();
});

describe("CompanyProfilePage", () => {
  it("loads current settings", async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse(settings));
    renderWithProviders(<CompanyProfilePage />);
    expect(await screen.findByLabelText(/Display name/)).toHaveValue("Acme Corporation");
    expect(screen.getByLabelText(/Financial year/)).toHaveValue("4");
    expect(screen.getByLabelText("Monday")).toBeChecked();
    expect(screen.getByLabelText("Saturday")).not.toBeChecked();
    expect(screen.getByRole("button", { name: "Save settings" })).toBeDisabled();
  });

  it("validates before saving", async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse(settings));
    renderWithProviders(<CompanyProfilePage />);
    const currency = await screen.findByLabelText(/Default currency/);
    await userEvent.clear(currency);
    await userEvent.type(currency, "RS");
    for (const day of ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]) {
      await userEvent.click(screen.getByLabelText(day));
    }
    await userEvent.click(screen.getByRole("button", { name: "Save settings" }));
    expect(await screen.findByText("Three-letter ISO code, e.g. INR")).toBeInTheDocument();
    expect(screen.getByText("Choose at least one working day")).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("saves changes and refreshes the signed-in user", async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse(settings));
    renderWithProviders(<CompanyProfilePage />);
    await userEvent.click(await screen.findByLabelText("Saturday"));
    fetchMock.mockResolvedValueOnce(
      jsonResponse({ ...settings, work_week: [1, 2, 3, 4, 5, 6], updated_at: "2026-10-24T01:00:00Z" }),
    );
    await userEvent.click(screen.getByRole("button", { name: "Save settings" }));
    expect(await screen.findByText("Company profile saved.")).toBeInTheDocument();
    const [, init] = fetchMock.mock.calls[1]!;
    expect(init?.method).toBe("PATCH");
    expect(JSON.parse(String(init?.body)).work_week).toEqual([1, 2, 3, 4, 5, 6]);
    await waitFor(() => expect(refresh).toHaveBeenCalled());
  });

  it("maps server field errors onto inputs", async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse(settings));
    renderWithProviders(<CompanyProfilePage />);
    await userEvent.type(await screen.findByLabelText(/Legal name/), "Acme Pvt Ltd");
    fetchMock.mockResolvedValueOnce(
      apiError(422, "validation_failed", "Request validation failed", [{ field: "legal_name", message: "Too long" }]),
    );
    await userEvent.click(screen.getByRole("button", { name: "Save settings" }));
    expect(await screen.findByText("Too long")).toBeInTheDocument();
    expect(screen.getByText("Request validation failed")).toBeInTheDocument();
  });

  it("validates the website and uploads only raster logos", async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse(settings));
    renderWithProviders(<CompanyProfilePage />);
    await userEvent.type(await screen.findByLabelText("Website"), "javascript:alert(1)");
    await userEvent.click(screen.getByRole("button", { name: "Save settings" }));
    expect(await screen.findByText("Start with http:// or https://")).toBeInTheDocument();

    const svg = new File(["<svg/>"], "logo.svg", { type: "image/svg+xml" });
    await userEvent.upload(screen.getByLabelText("Logo file"), svg, { applyAccept: false });
    expect(await screen.findByText(/SVG is not accepted/)).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(1);

    fetchMock.mockResolvedValueOnce(jsonResponse({ ...settings, logo_url: "/api/v1/company/logo?v=f1" }));
    const png = new File([new Uint8Array([137, 80, 78, 71])], "logo.png", { type: "image/png" });
    await userEvent.upload(screen.getByLabelText("Logo file"), png);
    expect(await screen.findByText("Logo updated.")).toBeInTheDocument();
    const [url, init] = fetchMock.mock.calls[1]!;
    expect(String(url)).toContain("/company/logo");
    expect(init?.body).toBeInstanceOf(FormData);
    expect(screen.getByAltText("Acme Corporation logo")).toHaveAttribute("src", "/api/v1/company/logo?v=f1");
  });
});
