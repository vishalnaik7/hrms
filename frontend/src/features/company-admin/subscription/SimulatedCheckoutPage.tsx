import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useSearchParams } from "react-router";

import { ApiError } from "@/api/client";
import { subscriptionApi } from "@/api/billing";
import { Alert, Button, ErrorState, LoadingState } from "@/components/ui";
import { AuthLayout } from "@/components/layout/AuthLayout";
import { formatMinor } from "@/utils/format";

/**
 * Development payment simulator. Stands in for a payment provider's hosted checkout.
 * Choosing an outcome makes the backend send itself a *signed* simulated webhook, which goes
 * through the same verification and processing as a real provider callback. Nothing on this
 * page changes the subscription directly.
 */
export function SimulatedCheckoutPage() {
  const [params] = useSearchParams();
  const ref = params.get("ref") ?? "";
  const qc = useQueryClient();
  const info = useQuery({ queryKey: ["simulated-checkout", ref], queryFn: () => subscriptionApi.simulatedCheckout(ref), enabled: !!ref, retry: false });
  const [result, setResult] = useState<{ tone: "green" | "red"; text: string } | null>(null);
  const [busy, setBusy] = useState(false);

  const settle = async (outcome: "succeeded" | "failed") => {
    setBusy(true);
    try {
      await subscriptionApi.completeSimulatedCheckout(ref, outcome);
      await qc.invalidateQueries({ queryKey: ["subscription"] });
      await qc.invalidateQueries({ queryKey: ["entitlements"] });
      setResult(
        outcome === "succeeded"
          ? { tone: "green", text: "Simulated payment succeeded. Your subscription has been updated." }
          : { tone: "red", text: "Simulated payment failed. Nothing was changed; you can try again from the subscription page." },
      );
    } catch (e) {
      setResult({ tone: "red", text: e instanceof ApiError ? e.message : "Could not complete the simulation" });
    } finally {
      setBusy(false);
    }
  };

  return (
    <AuthLayout title="Simulated payment" subtitle="Development only: no real money moves">
      <div className="space-y-5 text-sm">
        <div role="note" className="rounded-lg bg-amber-50 px-4 py-3 text-amber-900 ring-1 ring-amber-200">
          This page imitates a payment provider for testing. No card is charged and the result is recorded as a
          <strong> simulated</strong> payment, which never counts as revenue.
        </div>
        {!ref && <Alert>This checkout link is incomplete.</Alert>}
        {info.isLoading && <LoadingState />}
        {info.error && <ErrorState error={info.error} />}
        {info.data && !result && (
          <>
            <p className="text-center text-3xl font-semibold text-slate-900">{formatMinor(info.data.amount_minor, info.data.currency)}</p>
            {info.data.status !== "pending" ? (
              <Alert>This checkout is already {info.data.status}.</Alert>
            ) : (
              <div className="grid gap-3 sm:grid-cols-2">
                <Button loading={busy} onClick={() => settle("succeeded")}>
                  Simulate success
                </Button>
                <Button variant="secondary" disabled={busy} onClick={() => settle("failed")}>
                  Simulate failure
                </Button>
              </div>
            )}
          </>
        )}
        {result && <Alert tone={result.tone}>{result.text}</Alert>}
        <Link to="/admin/subscription" className="block text-center font-medium text-brand-700 hover:text-brand-800">
          Back to subscription
        </Link>
      </div>
    </AuthLayout>
  );
}
