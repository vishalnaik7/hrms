import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { RegisterCompanyPage } from "@/features/company-registration/RegisterCompanyPage";
import { suggestSubdomain, subdomainSchema } from "@/schemas/registration";
import { apiError, jsonResponse, renderWithProviders } from "@/test/utils";

const fetchMock = vi.fn<typeof fetch>();
beforeEach(() => vi.stubGlobal("fetch", fetchMock));
afterEach(() => {
  fetchMock.mockReset();
  vi.unstubAllGlobals();
});

/** Paste whole values (one input event per field) to keep these long forms fast. */
async function fill(label: RegExp, value: string) {
  const field = screen.getByLabelText(label);
  await userEvent.clear(field);
  await userEvent.click(field);
  await userEvent.paste(value);
}

async function fillCompany(subdomain = "newco") {
  await fill(/Company name/, "NewCo Labs");
  await fill(/Subdomain/, subdomain);
  await fill(/Business e-mail/, "hello@newco.example.com");
  await userEvent.selectOptions(screen.getByLabelText(/Country/), "IN");
  await userEvent.click(screen.getByRole("button", { name: "Continue" }));
}

async function fillAdmin(confirm = "Str0ngPassw0rd") {
  await screen.findByLabelText(/Full name/);
  await fill(/Full name/, "Nia Founder");
  await fill(/Work e-mail/, "nia@newco.example.com");
  await fill(/^Password/, "Str0ngPassw0rd");
  await fill(/Confirm password/, confirm);
  await userEvent.click(screen.getByRole("button", { name: "Continue" }));
}

describe("subdomain rules", () => {
  it.each(["ab", "-acme", "ac--me", "acme.com", "https://acme", "www", "admin", "x".repeat(41)])("rejects %s", (v) => {
    expect(subdomainSchema.safeParse(v).success).toBe(false);
  });
  it("normalises case and suggests from a name", () => {
    expect(subdomainSchema.parse(" Acme-Corp ")).toBe("acme-corp");
    expect(suggestSubdomain("Acme Corp, Inc.")).toBe("acme-corp-inc");
  });
});

describe("RegisterCompanyPage", () => {
  it("validates each step before moving on", async () => {
    renderWithProviders(<RegisterCompanyPage />);
    await userEvent.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByText("Enter the company name")).toBeInTheDocument();

    await fillCompany("www");
    expect(await screen.findByText("This subdomain is reserved")).toBeInTheDocument();
    expect(screen.queryByLabelText(/Full name/)).not.toBeInTheDocument();
  });

  it("suggests a subdomain from the name until the user edits it", async () => {
    renderWithProviders(<RegisterCompanyPage />);
    const subdomain = screen.getByLabelText(/Subdomain/);
    await userEvent.type(screen.getByLabelText(/Company name/), "Acme Corp");
    expect(subdomain).toHaveValue("acme-corp");
    // Moving to the subdomain field and typing replaces nothing unexpectedly.
    await userEvent.clear(subdomain);
    await userEvent.type(subdomain, "acmehr");
    await userEvent.type(screen.getByLabelText(/Company name/), " India");
    expect(subdomain).toHaveValue("acmehr");
  });

  it("checks that passwords match", async () => {
    renderWithProviders(<RegisterCompanyPage />);
    await fillCompany();
    await fillAdmin("Different1Pass");
    expect(await screen.findByText("Passwords do not match")).toBeInTheDocument();
  });

  it("submits once after review and shows next steps", async () => {
    renderWithProviders(<RegisterCompanyPage />);
    await fillCompany();
    await fillAdmin();
    expect(screen.getByText("NewCo Labs")).toBeInTheDocument();
    fetchMock.mockResolvedValueOnce(
      jsonResponse(
        {
          tenant_id: "t1",
          slug: "newco",
          hostname: "newco.localhost",
          login_url: "http://newco.localhost:5173/login",
          email_verification_required: true,
          message: "NewCo Labs is registered.",
        },
        201,
      ),
    );
    await userEvent.click(screen.getByRole("button", { name: "Create company" }));
    expect(await screen.findByText("Your company is registered")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Go to sign in" })).toHaveAttribute("href", "http://newco.localhost:5173/login");

    const [url, init] = fetchMock.mock.calls[0]!;
    expect(String(url)).toContain("/auth/register-company");
    const body = JSON.parse(String(init?.body));
    expect(body.company.subdomain).toBe("newco");
    expect(body.admin).not.toHaveProperty("role");
  });

  it("sends the user back to the step with a server-side conflict", async () => {
    renderWithProviders(<RegisterCompanyPage />);
    await fillCompany();
    await fillAdmin();
    fetchMock.mockResolvedValueOnce(
      apiError(409, "conflict", "This subdomain is already taken", [{ field: "company.subdomain", message: "This subdomain is already taken" }]),
    );
    await userEvent.click(screen.getByRole("button", { name: "Create company" }));
    expect(await screen.findByLabelText(/Subdomain/)).toBeInTheDocument();
    expect(screen.getAllByText("This subdomain is already taken").length).toBeGreaterThan(0);
  });
});
