import { screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { RequireAuth, RequirePermission, RequireScope } from "@/routes/guards";
import { renderWithProviders } from "@/test/utils";

const auth = vi.hoisted(() => ({
  status: "authenticated" as "loading" | "authenticated" | "anonymous",
  scope: "tenant" as "tenant" | "platform",
  permissions: [] as string[],
}));

vi.mock("@/features/auth/AuthProvider", () => ({
  useAuth: () => ({
    status: auth.status,
    signedOut: false,
    user: auth.status === "authenticated" ? { scope: auth.scope, permissions: auth.permissions } : null,
    canAny: (...p: string[]) => p.some((x) => auth.permissions.includes(x)),
  }),
}));

describe("route guards", () => {
  it("sends anonymous visitors to the login page", async () => {
    auth.status = "anonymous";
    const { router } = renderWithProviders(<RequireAuth />, {
      path: "/employees",
      routes: [{ path: "/login", element: <p>login page</p> }],
    });
    expect(await screen.findByText("login page")).toBeInTheDocument();
    expect(router.state.location.state).toEqual({ from: "/employees" });
  });

  it("shows a loading state while the session is restored", () => {
    auth.status = "loading";
    renderWithProviders(<RequireAuth />);
    expect(screen.getByRole("status")).toHaveTextContent("Restoring your session");
  });

  it("blocks pages for missing permissions", () => {
    auth.status = "authenticated";
    auth.permissions = ["employees:read:self"];
    renderWithProviders(
      <RequirePermission anyOf={["users:read"]}>
        <p>secret</p>
      </RequirePermission>,
    );
    expect(screen.queryByText("secret")).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Access restricted" })).toBeInTheDocument();
  });

  it("keeps company accounts out of the platform console", () => {
    auth.status = "authenticated";
    auth.scope = "tenant";
    renderWithProviders(
      <RequireScope scope="platform">
        <p>console</p>
      </RequireScope>,
    );
    expect(screen.queryByText("console")).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Access restricted" })).toBeInTheDocument();
  });
});
