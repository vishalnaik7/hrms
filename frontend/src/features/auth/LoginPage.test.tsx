import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AuthProvider, useAuth } from "@/features/auth/AuthProvider";
import { LoginPage } from "@/features/auth/LoginPage";
import { apiError, jsonResponse, renderWithProviders } from "@/test/utils";

const fetchMock = vi.fn<typeof fetch>();
const me = {
  id: "u1",
  email: "hr@example.com",
  role: { code: "hr_admin", name: "HR Admin" },
  permissions: ["employees:read:all"],
  full_name: "Hana Admin",
  email_verified: true,
  scope: "tenant",
  tenant: { id: "o1", name: "Acme", slug: "acme", status: "active", hostname: "acme.localhost", timezone: "Asia/Kolkata", default_currency: "INR" },
  employee: null,
};

beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
  // Initial session restore finds no refresh cookie.
  fetchMock.mockResolvedValueOnce(apiError(401, "unauthenticated", "Session expired"));
});
afterEach(() => {
  fetchMock.mockReset();
  vi.unstubAllGlobals();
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

describe("LoginPage", () => {
  it("is not signed out by a session restore that finishes after login", async () => {
    fetchMock.mockReset();
    let finishRestore!: (r: Response) => void;
    fetchMock.mockReturnValueOnce(new Promise<Response>((resolve) => (finishRestore = resolve)));
    const { router } = renderLogin();
    fetchMock.mockResolvedValueOnce(jsonResponse({ access_token: "t", token_type: "bearer", expires_in: 900, user: me }));
    await userEvent.type(await screen.findByLabelText("Email"), "hr@example.com");
    await userEvent.type(screen.getByLabelText("Password"), "Correct-horse1");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/"), { timeout: 5000 });
    expect(await screen.findByText("Dashboard home (authenticated)")).toBeInTheDocument();
    // The stale restore now fails; the user must stay signed in after it settles.
    finishRestore(apiError(401, "unauthenticated", "Session expired"));
    await new Promise((r) => setTimeout(r, 50));
    expect(screen.getByText("Dashboard home (authenticated)")).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/");
  });

  it("validates input before calling the API", async () => {
    renderLogin();
    await userEvent.click(await screen.findByRole("button", { name: "Sign in" }));
    expect(await screen.findByText("Enter your email")).toBeInTheDocument();
    expect(screen.getByText("Enter your password")).toBeInTheDocument();

    await userEvent.type(screen.getByLabelText("Email"), "not-an-email");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByText("Enter a valid email address")).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(1); // only the session restore
  });

  it("shows the server error for bad credentials", async () => {
    renderLogin();
    fetchMock.mockResolvedValueOnce(apiError(401, "unauthenticated", "Invalid email or password"));
    await userEvent.type(await screen.findByLabelText("Email"), "hr@example.com");
    await userEvent.type(screen.getByLabelText("Password"), "wrong");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Invalid email or password");
  });

  it("shows the company resolved from the host", async () => {
    renderLogin();
    expect(await screen.findByText("Acme")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Forgot your password?" })).toHaveAttribute("href", "/forgot-password");
  });

  it("offers a new verification link when the e-mail is unverified", async () => {
    renderLogin();
    fetchMock.mockResolvedValueOnce(apiError(403, "email_not_verified", "Verify your e-mail address before signing in."));
    await userEvent.type(await screen.findByLabelText("Email"), "new@example.com");
    await userEvent.type(screen.getByLabelText("Password"), "Correct-horse1");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Verify your e-mail address");

    fetchMock.mockResolvedValueOnce(jsonResponse({ message: "sent" }, 202));
    await userEvent.click(screen.getByRole("button", { name: "Send a new verification link" }));
    expect(await screen.findByText(/a new link is on its way/)).toBeInTheDocument();
    const [url, init] = fetchMock.mock.calls[2]!;
    expect(String(url)).toContain("/auth/resend-verification");
    expect(JSON.parse(String(init?.body))).toEqual({ email: "new@example.com" });
  });

  it("signs in and navigates to the dashboard", async () => {
    const { router } = renderLogin();
    fetchMock.mockResolvedValueOnce(jsonResponse({ access_token: "t", token_type: "bearer", expires_in: 900, user: me }));
    await userEvent.type(await screen.findByLabelText("Email"), "hr@example.com");
    await userEvent.type(screen.getByLabelText("Password"), "Correct-horse1");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/"));
    expect(await screen.findByText(/Dashboard home/)).toBeInTheDocument();
    const [, init] = fetchMock.mock.calls[1]!;
    expect(JSON.parse(init!.body as string)).toEqual({ email: "hr@example.com", password: "Correct-horse1" });
  });
});
