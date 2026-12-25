import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { Link } from "react-router";

import { ApiError } from "@/api/client";
import { entitlementsApi } from "@/api/billing";
import { LoadingState } from "@/components/ui";
import { useAuth } from "@/features/auth/AuthProvider";
import type { Entitlement } from "@/types/api";
import { Perm } from "@/utils/permissions";

export const entitlementKeys = { all: ["entitlements"] as const };

/** The backend's entitlement decisions for this company and user. Used only to show, hide and
 *  label features: the API enforces the same decisions on every request. */
export function useEntitlements() {
  const { user } = useAuth();
  return useQuery({
    queryKey: entitlementKeys.all,
    queryFn: entitlementsApi.list,
    enabled: user?.scope === "tenant",
    staleTime: 60_000,
  });
}

export function useEntitlement(featureKey: string): Entitlement | undefined {
  return useEntitlements().data?.find((e) => e.feature_key === featureKey);
}

export function FeatureUnavailable({ entitlement, featureName }: { entitlement?: Entitlement | null; featureName?: string }) {
  const { can } = useAuth();
  const canManageBilling = can(Perm.BILLING_READ);
  const name = entitlement?.name ?? featureName ?? "This feature";
  const reason = entitlement?.reason;

  let title = `${name} is not available`;
  let body: ReactNode = entitlement?.message ?? "Your subscription does not allow this right now.";
  if (reason === "FEATURE_NOT_IMPLEMENTED") {
    title = `${name} is coming soon`;
    body = "This module is not available yet. It will appear here when it is released.";
  } else if (reason === "FEATURE_NOT_INCLUDED") {
    title = `${name} is not included in your plan`;
    body = entitlement?.upgrade_plans.length
      ? `Available on: ${entitlement.upgrade_plans.join(", ")}.`
      : "Contact ConnectHiveCRM to add it.";
  } else if (reason === "SUBSCRIPTION_INACTIVE") {
    title = "Your subscription needs attention";
    body = "Your company's subscription does not currently allow this.";
  }

  return (
    <div role="status" className="mx-auto max-w-lg rounded-xl bg-white p-8 text-center shadow-xs ring-1 ring-slate-200">
      <h1 className="text-lg font-semibold text-slate-900">{title}</h1>
      <p className="mt-2 text-sm text-slate-600">{body}</p>
      {reason !== "FEATURE_NOT_IMPLEMENTED" &&
        (canManageBilling ? (
          <Link to="/admin/subscription" className="mt-5 inline-block text-sm font-medium text-brand-700 hover:text-brand-800">
            View plans and subscription
          </Link>
        ) : (
          <p className="mt-4 text-xs text-slate-500">Ask your Company Admin about your plan.</p>
        ))}
    </div>
  );
}

/** Renders children only when the company is entitled to ``feature``; otherwise explains why. */
export function EntitlementGate({ feature, children }: { feature: string; children: ReactNode }) {
  const query = useEntitlements();
  if (query.isLoading) return <LoadingState />;
  const entitlement = query.data?.find((e) => e.feature_key === feature);
  // If the decisions could not be loaded, fall through: the API still enforces access.
  if (query.error || !entitlement || entitlement.allowed || entitlement.reason === "PERMISSION_DENIED") {
    return <>{children}</>;
  }
  return <FeatureUnavailable entitlement={entitlement} />;
}

/** Turns an entitlement_denied API error into the same explanation as the gate. */
export function entitlementError(error: unknown): Entitlement | null {
  if (!(error instanceof ApiError) || error.code !== "entitlement_denied") return null;
  const details = error.rawDetails as {
    reason?: Entitlement["reason"];
    feature_key?: string;
    upgrade_plans?: string[];
  };
  return {
    feature_key: details.feature_key ?? "",
    name: "This feature",
    category: "",
    allowed: false,
    reason: details.reason ?? null,
    message: error.message,
    implemented: details.reason !== "FEATURE_NOT_IMPLEMENTED",
    included: details.reason !== "FEATURE_NOT_INCLUDED",
    upgrade_plans: details.upgrade_plans ?? [],
    access: null,
  };
}
