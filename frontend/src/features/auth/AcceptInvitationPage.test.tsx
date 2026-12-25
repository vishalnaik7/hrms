import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AcceptInvitationPage } from "@/features/auth/AcceptInvitationPage";
import { routeFetch } from "@/test/routes";
import { apiError, jsonResponse, renderWithProviders } from "@/test/utils";

const acceptInvitation = vi.hoisted(() => vi.fn(async (_body: unknown) => ({})));
vi.mock("@/features/auth/AuthProvider", () => ({ useAuth: () => ({ acceptInvitation }) }));

const fetchMock = vi.fn<typeof fetch>();
const TOKEN = "t".repeat(43);
const info = {
  company: "Acme",
  email: "nina@example.com",
  role: "Manager",
  invited_by: "Ada Admin",
  expires_at: "2026-10-28T00:00:00Z",
  existing_account: false,
};

beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
  window.history.replaceState(null, "", `/accept-invitation?token=${TOKEN}`);
});
afterEach(() => {
  fetchMock.mockReset();
  acceptInvitation.mockClear();
  vi.unstubAllGlobals();
});

describe("AcceptInvitationPage", () => {
  it("looks the invitation up with the token in the body and removes it from the URL", async () => {
    const lookup = vi.fn((_init?: RequestInit) => jsonResponse(info));
    routeFetch(fetchMock, { "POST /api/v1/auth/invitation/lookup": lookup });
    renderWithProviders(<AcceptInvitationPage />, { path: "/accept-invitation", routes: [{ path: "/", element: <p>home</p> }] });
    expect(await screen.findByText("Join Acme")).toBeInTheDocument();
    expect(JSON.parse(String(lookup.mock.calls[0]![0]!.body))).toEqual({ token: TOKEN });
    expect(window.location.search).toBe("");

    await userEvent.type(screen.getByLabelText("Choose a password"), "short");
    await userEvent.click(screen.getByRole("button", { name: "Accept invitation" }));
    expect(acceptInvitation).not.toHaveBeenCalled();

    await userEvent.clear(screen.getByLabelText("Choose a password"));
    await userEvent.type(screen.getByLabelText("Choose a password"), "N3w-Strong-Passw0rd");
    await userEvent.type(screen.getByLabelText("Confirm password"), "N3w-Strong-Passw0rd");
    await userEvent.type(screen.getByLabelText(/Your name/), "Nina N");
    await userEvent.click(screen.getByRole("button", { name: "Accept invitation" }));
    await waitFor(() => expect(acceptInvitation).toHaveBeenCalledWith({ token: TOKEN, password: "N3w-Strong-Passw0rd", full_name: "Nina N" }));
  });

  it("asks existing accounts for their current password", async () => {
    routeFetch(fetchMock, { "POST /api/v1/auth/invitation/lookup": () => jsonResponse({ ...info, existing_account: true }) });
    renderWithProviders(<AcceptInvitationPage />, { path: "/accept-invitation", routes: [{ path: "/", element: <p>home</p> }] });
    expect(await screen.findByLabelText("Your password")).toBeInTheDocument();
    expect(screen.queryByLabelText("Confirm password")).not.toBeInTheDocument();
  });

  it("explains invalid or expired links", async () => {
    routeFetch(fetchMock, {
      "POST /api/v1/auth/invitation/lookup": () => apiError(404, "invalid_invitation", "This invitation link is invalid or has expired."),
    });
    renderWithProviders(<AcceptInvitationPage />, { path: "/accept-invitation" });
    expect(await screen.findByText(/invalid or has expired/)).toBeInTheDocument();
  });
});
