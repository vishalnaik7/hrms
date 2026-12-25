import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ApiError } from "@/api/client";
import { subscriptionApi } from "@/api/billing";
import { Pagination } from "@/components/Pagination";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, LoadingState } from "@/components/ui";
import { Dialog } from "@/components/subscription";
import { entitlementKeys } from "@/features/entitlements/EntitlementGate";
import { openCheckout } from "@/features/company-admin/subscription/razorpay";
import type { CheckoutOptions, TenantPayment } from "@/types/api";
import { formatDate, formatDateTime, formatMinor } from "@/utils/format";

type Phase = "ready" | "paying" | "verifying" | "succeeded" | "pending" | "failed" | "cancelled";

const PAYMENT_TONE: Record<TenantPayment["status"], "green" | "amber" | "red" | "gray"> = {
  succeeded: "green",
  pending: "amber",
  failed: "red",
  refunded: "gray",
};

/** Summary, Razorpay Checkout and server-side verification for one order. */
export function PayDialog({ options, onClose }: { options: CheckoutOptions; onClose: (message?: string) => void }) {
  const qc = useQueryClient();
  const [phase, setPhase] = useState<Phase>("ready");
  const [message, setMessage] = useState<string | null>(null);
  const o = options;

  const refresh = async () => {
    await qc.invalidateQueries({ queryKey: ["subscription"] });
    await qc.invalidateQueries({ queryKey: ["billing", "payments"] });
    await qc.invalidateQueries({ queryKey: entitlementKeys.all });
  };

  const pay = async () => {
    setMessage(null);
    setPhase("paying");
    try {
      const outcome = await openCheckout(o);
      if (outcome.kind === "success") {
        setPhase("verifying");
        const result = await subscriptionApi.verify(outcome.response);
        setPhase(result.status);
        setMessage(result.message);
      } else {
        await subscriptionApi.checkoutFailure(o.payment_id, outcome.kind, outcome.kind === "failed" ? outcome.description : undefined).catch(() => undefined);
        setPhase(outcome.kind);
        setMessage(outcome.kind === "failed" ? `${outcome.description}. No money was taken for this attempt.` : "Checkout was closed. Nothing was charged.");
      }
    } catch (e) {
      setPhase("failed");
      setMessage(e instanceof ApiError || e instanceof Error ? e.message : "The payment could not be completed");
    } finally {
      await refresh();
    }
  };

  const busy = phase === "paying" || phase === "verifying";
  return (
    <Dialog title="Payment" onClose={() => (busy ? undefined : onClose(phase === "succeeded" ? message ?? undefined : undefined))} wide>
      <div className="space-y-4 text-sm">
        <dl className="grid gap-2 sm:grid-cols-2">
          <div><dt className="text-xs text-slate-500">Plan</dt><dd className="font-medium">{o.plan_name ?? o.description}</dd></div>
          <div><dt className="text-xs text-slate-500">Invoice</dt><dd className="font-mono text-xs">{o.invoice_number}</dd></div>
          {o.period_start && (
            <div className="sm:col-span-2">
              <dt className="text-xs text-slate-500">Billing period</dt>
              <dd>{formatDate(o.period_start)}{o.period_end ? ` – ${formatDate(o.period_end)}` : ""}</dd>
            </div>
          )}
        </dl>
        <table className="w-full">
          <tbody className="divide-y divide-slate-100">
            <tr><td className="py-2 text-slate-700">Plan price</td><td className="py-2 text-right tabular-nums">{formatMinor(o.subtotal_minor, o.currency)}</td></tr>
            <tr><td className="py-2 text-slate-700">Tax</td><td className="py-2 text-right tabular-nums">{o.tax_minor > 0 ? formatMinor(o.tax_minor, o.currency) : "No tax configured"}</td></tr>
            <tr className="font-semibold"><td className="py-2">Total payable</td><td className="py-2 text-right tabular-nums">{formatMinor(o.total_minor, o.currency)}</td></tr>
          </tbody>
        </table>
        <p className="text-xs text-slate-500">
          Secure payment by Razorpay. Your card details go to Razorpay, not to ConnectHiveCRM. Your plan changes only after we confirm the payment with Razorpay.
        </p>
        <div role="status" aria-live="polite">
          {phase === "verifying" && <LoadingState label="Confirming the payment with Razorpay…" />}
          {phase === "succeeded" && message && <Alert tone="green">{message}</Alert>}
          {(phase === "failed" || phase === "cancelled" || phase === "pending") && message && <Alert>{message}</Alert>}
        </div>
        <div className="flex justify-end gap-3">
          {phase === "succeeded" ? (
            <Button onClick={() => onClose(message ?? undefined)}>Done</Button>
          ) : (
            <>
              <Button variant="secondary" disabled={busy} onClick={() => onClose()}>Close</Button>
              <Button loading={busy} onClick={() => void pay()}>
                {phase === "ready" ? `Pay ${formatMinor(o.total_minor, o.currency)}` : "Try again"}
              </Button>
            </>
          )}
        </div>
      </div>
    </Dialog>
  );
}

/** Payment history with statuses, failures, refunds and retry. */
export function PaymentsCard({ canManage, onPay }: { canManage: boolean; onPay: (o: CheckoutOptions) => void }) {
  const [page, setPage] = useState(1);
  const [error, setError] = useState<string | null>(null);
  const payments = useQuery({ queryKey: ["billing", "payments", page], queryFn: () => subscriptionApi.payments(page) });
  const retry = async (p: TenantPayment) => {
    setError(null);
    try {
      onPay(await subscriptionApi.retryPayment(p.id));
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "The payment cannot be retried");
    }
  };
  return (
    <Card title="Payments" className="overflow-hidden [&>div]:p-0">
      {error && <div className="p-4"><Alert>{error}</Alert></div>}
      {payments.isLoading ? (
        <LoadingState />
      ) : payments.error ? (
        <div className="p-4"><ErrorState error={payments.error} onRetry={() => payments.refetch()} /></div>
      ) : !payments.data?.items.length ? (
        <EmptyState title="No payments yet" />
      ) : (
        <>
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 text-sm">
              <thead className="bg-slate-50 text-left text-xs font-semibold tracking-wide text-slate-600 uppercase">
                <tr>
                  <th scope="col" className="px-4 py-3">Date</th>
                  <th scope="col" className="px-4 py-3">Invoice</th>
                  <th scope="col" className="px-4 py-3">Amount</th>
                  <th scope="col" className="px-4 py-3">Status</th>
                  <th scope="col" className="px-4 py-3"><span className="sr-only">Actions</span></th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 bg-white">
                {payments.data.items.map((p) => (
                  <tr key={p.id}>
                    <td className="px-4 py-3 text-slate-600">{formatDateTime(p.created_at)}</td>
                    <td className="px-4 py-3 font-mono text-xs">{p.invoice_number ?? "—"}</td>
                    <td className="px-4 py-3 tabular-nums">
                      {formatMinor(p.amount_minor, p.currency)}
                      {p.refunded_minor > 0 && <p className="text-xs text-slate-500">Refunded {formatMinor(p.refunded_minor, p.currency)}</p>}
                    </td>
                    <td className="px-4 py-3">
                      <span className="flex flex-wrap gap-1">
                        <Badge tone={PAYMENT_TONE[p.status]}>{p.status}</Badge>
                        {p.is_simulated && <Badge tone="amber">Simulated</Badge>}
                      </span>
                      {p.failure_reason && <p className="mt-1 text-xs text-danger">{p.failure_reason}</p>}
                      {p.refunds.map((r, i) => (
                        <p key={i} className="text-xs text-slate-500">Refund {formatMinor(r.amount_minor, p.currency)}: {r.status}</p>
                      ))}
                    </td>
                    <td className="px-4 py-3 text-right">
                      {canManage && p.can_retry && <Button variant="secondary" onClick={() => void retry(p)}>{p.status === "failed" ? "Retry payment" : "Complete payment"}</Button>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pagination page={page} pages={Math.max(1, Math.ceil(payments.data.total / payments.data.page_size))} total={payments.data.total} pageSize={payments.data.page_size} onPageChange={setPage} />
        </>
      )}
    </Card>
  );
}
