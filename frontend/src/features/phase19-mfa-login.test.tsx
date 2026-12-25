import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { session } from "@/api/client";
import { AuthProvider, useAuth } from "@/features/auth/AuthProvider";
import { LoginPage } from "@/features/auth/LoginPage";
import { routeFetch } from "@/test/routes";
import { apiError, jsonResponse, renderWithProviders } from "@/test/utils";

const fetchMock = vi.fn<typeof fetch>();
const me = {
  id: "u1",
  email: "hr@example.com",
  role: { code: "hr_admin", name: "HR Admin" },
  permissions: [],
  full_name: "Hana Admin",
  email_verified: true,
  scope: "tenant",
  tenant: { id: "o1", name: "Acme", slug: "acme", status: "active", hostname: "acme.localhost", timezone: "Asia/Kolkata", default_currency: "INR" },
  employee: null,
};

beforeEach(() => vi.stubGlobal("fetch", fetchMock));
afterEach(() => {
  fetchMock.mockReset();
  vi.unstubAllGlobals();
  session.setToken(null);
});

function Home() {
  return <p>Dashboard home ({useAuth().status})</p>;
}

function renderLogin() {
  return renderWithProviders(<LoginPage companyName="Acme" />, {
    path: "/login",
    routes: [{ path: "/", element: <Home /> }],
    wrapper: AuthProvider,
  });
}

async function signIn() {
  await userEvent.type(await screen.findByLabelText("Email"), "hr@example.com");
  await userEvent.type(screen.getByLabelText("Password"), "Correct-horse1");
  await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
}

describe("Sign-in with two-step verification", () => {
  it("asks for a code before any session exists and refuses a wrong one", async () => {
    const verified: string[] = [];
    routeFetch(fetchMock, {
      "POST /api/v1/auth/refresh": () => apiError(401, "unauthenticated", "Session expired"),
      "POST /api/v1/auth/login": () => jsonResponse({ mfa_required: true, kind: "verify", challenge_token: "chal-token-123", expires_in: 300 }),
      "POST /api/v1/auth/mfa/verify": (init) => {
        const { code, challenge_token } = JSON.parse(String(init?.body)) as { code: string; challenge_token: string };
        verified.push(`${challenge_token}:${code}`);
        return code === "123456"
          ? jsonResponse({ access_token: "t", token_type: "bearer", expires_in: 900, user: me })
          : apiError(401, "unauthenticated", "The code is not valid. Check your authenticator app and try again.");
      },
    });
    const { router } = renderLogin();
    await signIn();
    expect(await screen.findByText("Two-step verification")).toBeInTheDocument();
    expect(session.getToken()).toBeNull();

    await userEvent.type(screen.getByLabelText("Verification code"), "000000");
    await userEvent.click(screen.getByRole("button", { name: "Verify" }));
    expect(await screen.findByText(/The code is not valid/)).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/login");

    await userEvent.clear(screen.getByLabelText("Verification code"));
    await userEvent.type(screen.getByLabelText("Verification code"), "123456");
    await userEvent.click(screen.getByRole("button", { name: "Verify" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/"), { timeout: 5000 });
    expect(await screen.findByText("Dashboard home (authenticated)")).toBeInTheDocument();
    expect(verified).toEqual(["chal-token-123:000000", "chal-token-123:123456"]);
  });

  it("enrols at sign-in when the company requires it and shows recovery codes once", async () => {
    routeFetch(fetchMock, {
      "POST /api/v1/auth/refresh": () => apiError(401, "unauthenticated", "Session expired"),
      "POST /api/v1/auth/login": () => jsonResponse({ mfa_required: true, kind: "setup", challenge_token: "setup-token-1", expires_in: 300 }),
      "POST /api/v1/auth/mfa/setup": () => jsonResponse({ secret: "JBSWY3DPEHPK3PXP", otpauth_uri: "otpauth://totp/x", qr_svg: "<svg xmlns='http://www.w3.org/2000/svg'></svg>" }),
      "POST /api/v1/auth/mfa/setup/confirm": () =>
        jsonResponse({ recovery_codes: ["aaaaa-bbbbb", "ccccc-ddddd"], session: { access_token: "t", token_type: "bearer", expires_in: 900, user: me } }),
    });
    const { router } = renderLogin();
    await signIn();
    expect(await screen.findByText("JBSWY3DPEHPK3PXP")).toBeInTheDocument();
    expect(screen.getByRole("img", { name: "QR code for your authenticator app" })).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Verification code"), "654321");
    await userEvent.click(screen.getByRole("button", { name: "Turn on and sign in" }));
    const list = await screen.findByRole("list", { name: "Recovery codes" });
    expect(list).toHaveTextContent("aaaaa-bbbbb");
    // Not signed in until the codes are acknowledged.
    expect(router.state.location.pathname).toBe("/login");
    await userEvent.click(screen.getByRole("button", { name: /I have saved them/ }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/"), { timeout: 5000 });
  });
});
