import type { ReactNode } from "react";
import { Navigate, Outlet, useLocation } from "react-router";

import { LoadingState } from "@/components/ui";
import { useAuth } from "@/features/auth/AuthProvider";
import { ForbiddenPage } from "@/pages/StatusPages";
import type { Permission } from "@/utils/permissions";

export function RequireAuth() {
  const { status, signedOut } = useAuth();
  const location = useLocation();
  if (status === "loading") return <LoadingState label="Restoring your session…" />;
  if (status === "anonymous") {
    // Return to the requested page after login, but not after an explicit sign-out:
    // the next person to sign in on this browser should start on their own dashboard.
    const state = signedOut ? undefined : { from: location.pathname + location.search };
    return <Navigate to="/login" replace state={state} />;
  }
  return <Outlet />;
}

/**
 * Keeps platform accounts out of the company app and company accounts out of the console.
 * The API already rejects such tokens on the wrong host; this only gives a clear page.
 */
export function RequireScope({ scope, children }: { scope: "tenant" | "platform"; children: ReactNode }) {
  const { user } = useAuth();
  return user?.scope === scope ? <>{children}</> : <ForbiddenPage />;
}

/** Hides a route from users without the permission. The API enforces the same rule. */
export function RequirePermission({ anyOf, children }: { anyOf: Permission[]; children: ReactNode }) {
  const { canAny } = useAuth();
  return canAny(...anyOf) ? <>{children}</> : <ForbiddenPage />;
}
