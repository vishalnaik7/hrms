import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { useState } from "react";

import { ApiError } from "@/api/client";
import { idempotencyKey, plansApi, subscriptionApi } from "@/api/billing";
import { Pagination } from "@/components/Pagination";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, LoadingState, PageHeader, Textarea } from "@/components/ui";
import { Dialog, SimulatedBillingNotice, SubscriptionStatusBadge, UsageMeter } from "@/components/subscription";
import { useAuth } from "@/features/auth/AuthProvider";
import { PayDialog, PaymentsCard } from "@/features/company-admin/subscription/PaymentPanels";
import { TaxProfileCard } from "@/features/company-admin/subscription/TaxProfileCard";
import { entitlementKeys, useEntitlements } from "@/features/entitlements/EntitlementGate";
import type { ChangePreview, CheckoutOptions, PublicPlan, Subscription } from "@/types/api";
import { formatDate, formatMinor, INTERVAL_LABELS } from "@/utils/format";
import { Perm } from "@/utils/permissions";

const keys = {
  subscription: ["subscription"] as const,
  usage: ["subscription", "usage"] as const,
  invoices: (page: number) => ["subscription", "invoices", page] as const,
  catalog: ["plans", "catalog"] as const,
};

function statusExplanation(s: Subscription): string {
  switch (s.status) {
    case "trialing":
      return `Free trial until ${formatDate(s.trial_ends_at)}. Choose a plan and pay to keep full access afterwards.`;
    case "active":
      return s.current_period_end ? `Renews on ${formatDate(s.current_period_end)}.` : "Active with no scheduled renewal.";
    case "past_due":
      return "Your last payment failed. You keep full access while it is retried; update your payment to avoid interruption.";
    case "grace_period":
      return `Payment is overdue. Your account is read-only until ${formatDate(s.grace_ends_at)}, then it expires.`;
    case "cancel_at_period_end":
      return `Cancelled: full access continues until ${formatDate(s.current_period_end)}.`;
    case "cancelled":
      return "Cancelled. Your data is kept and readable; choose a plan to restart.";
    case "expired":
      return "Expired. Your data is kept and readable; choose a plan to restart.";
    case "suspended":
      return "Suspended by ConnectHiveCRM. Contact support.";
  }
}

function ChangePlanDialog({ plan, onClose, onDone, onCheckout }: { plan: PublicPlan; onClose: () => void; onDone: (message: string) => void; onCheckout: (o: CheckoutOptions) => void }) {
  const preview = useQuery({ queryKey: ["subscription", "preview", plan.code], queryFn: () => subscriptionApi.preview(plan.code), retry: false });
  const [acknowledged, setAcknowledged] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // One key per dialog: double clicks and retries cannot apply the change twice.
  const [key] = useState(idempotencyKey);
  const qc = useQueryClient();

  const confirm = async (p: ChangePreview) => {
    setError(null);
    setBusy(true);
    try {
      const result =
        p.action === "checkout" && p.direction !== "upgrade"
          ? await subscriptionApi.checkout(plan.code, key)
          : await subscriptionApi.changePlan(plan.code, acknowledged, key);
      await qc.invalidateQueries({ queryKey: ["subscription"] });
      await qc.invalidateQueries({ queryKey: entitlementKeys.all });
      if (result.checkout) {
        // Razorpay (Phase 12): pay in an embedded checkout; the backend verifies the result.
        onCheckout(result.checkout);
        return;
      }
      if (result.checkout_url) {
        window.location.assign(result.checkout_url);
        return;
      }
      onDone(result.message);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not change the plan");
    } finally {
      setBusy(false);
    }
  };

  const p = preview.data;
  return (
    <Dialog title={`Switch to ${plan.name}`} onClose={onClose} wide>
      {preview.isLoading && <LoadingState label="Calculating…" />}
      {preview.error && <Alert>{preview.error instanceof ApiError ? preview.error.message : "Could not prepare this change"}</Alert>}
      {p && (
        <div className="space-y-4 text-sm">
          <p className="text-slate-700">{p.message}</p>
          {p.lines.length > 0 && (
            <table className="w-full text-left">
              <tbody className="divide-y divide-slate-100">
                {p.lines.map((line, i) => (
                  <tr key={i}>
                    <td className="py-2 text-slate-700">{line.description}</td>
                    <td className="py-2 text-right tabular-nums">{formatMinor(line.amount_minor, p.currency)}</td>
                  </tr>
                ))}
                {p.tax_minor > 0 && (
                  <tr>
                    <td className="py-2 text-slate-700">Tax</td>
                    <td className="py-2 text-right tabular-nums">{formatMinor(p.tax_minor, p.currency)}</td>
                  </tr>
                )}
                <tr className="font-semibold">
                  <td className="py-2">Due now</td>
                  <td className="py-2 text-right tabular-nums">{formatMinor(p.total_minor, p.currency)}</td>
                </tr>
              </tbody>
            </table>
          )}
          {p.over_limit.length > 0 && (
            <div className="rounded-lg bg-amber-50 p-3 text-amber-900 ring-1 ring-amber-200">
              <p className="font-medium">Your current usage is above this plan's limits:</p>
              <ul className="mt-1 list-disc pl-5">
                {p.over_limit.map((o) => (
                  <li key={o.key}>
                    {o.key}: {o.used} used, limit {o.limit}
                  </li>
                ))}
              </ul>
              <p className="mt-2">Nothing is deleted. You will not be able to add more until usage is below the limit.</p>
              <label className="mt-2 flex items-center gap-2">
                <input type="checkbox" checked={acknowledged} onChange={(e) => setAcknowledged(e.target.checked)} />I understand
              </label>
            </div>
          )}
          {error && <Alert>{error}</Alert>}
          <div className="flex justify-end gap-3">
            <Button variant="secondary" onClick={onClose}>
              Keep current plan
            </Button>
            <Button onClick={() => confirm(p)} loading={busy} disabled={p.over_limit.length > 0 && !acknowledged}>
              {p.action === "checkout" ? "Continue to payment" : p.action === "scheduled" ? "Schedule change" : "Switch plan"}
            </Button>
          </div>
        </div>
      )}
    </Dialog>
  );
}

function CancelDialog({ subscription, onClose, onDone }: { subscription: Subscription; onClose: () => void; onDone: (m: string) => void }) {
  const [reason, setReason] = useState("");
  const [key] = useState(idempotencyKey);
  const qc = useQueryClient();
  const cancel = useMutation({
    mutationFn: () => subscriptionApi.cancel(true, reason.trim() || null, key),
    onSuccess: async (r) => {
      await qc.invalidateQueries({ queryKey: ["subscription"] });
      onDone(r.message);
    },
  });
  return (
    <Dialog title="Cancel subscription" description={subscription.cancellation_policy} onClose={onClose}>
      <div className="space-y-4">
        <label className="block text-sm font-medium text-slate-700" htmlFor="cancel-reason">
          Why are you leaving? (optional)
        </label>
        <Textarea id="cancel-reason" rows={3} maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)} />
        {cancel.error && <Alert>{cancel.error instanceof ApiError ? cancel.error.message : "Could not cancel"}</Alert>}
        <div className="flex justify-end gap-3">
          <Button variant="secondary" onClick={onClose}>
            Keep subscription
          </Button>
          <Button variant="danger" loading={cancel.isPending} onClick={() => cancel.mutate()}>
            Cancel subscription
          </Button>
        </div>
      </div>
    </Dialog>
  );
}

export function SubscriptionPage() {
  const { can } = useAuth();
  const canManage = can(Perm.BILLING_MANAGE);
  const qc = useQueryClient();
  const subscription = useQuery({ queryKey: keys.subscription, queryFn: subscriptionApi.get });
  const usage = useQuery({ queryKey: keys.usage, queryFn: subscriptionApi.usage });
  const catalog = useQuery({ queryKey: keys.catalog, queryFn: plansApi.catalog, staleTime: 5 * 60_000 });
  const entitlements = useEntitlements();
  const [invoicePage, setInvoicePage] = useState(1);
  const invoices = useQuery({ queryKey: keys.invoices(invoicePage), queryFn: () => subscriptionApi.invoices(invoicePage) });
  const [changing, setChanging] = useState<PublicPlan | null>(null);
  const [cancelling, setCancelling] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [paying, setPaying] = useState<CheckoutOptions | null>(null);
  const [resumeKey] = useState(idempotencyKey);
  const resume = useMutation({
    mutationFn: () => subscriptionApi.resume(resumeKey),
    onSuccess: async (r) => {
      setMessage(r.message);
      await qc.invalidateQueries({ queryKey: ["subscription"] });
    },
  });

  if (subscription.isLoading) return <LoadingState />;
  if (subscription.error || !subscription.data) return <ErrorState error={subscription.error} onRetry={() => subscription.refetch()} />;
  const s = subscription.data;
  const selfService = s.billing_mode === "provider" && s.status !== "suspended";
  const basePlans = (catalog.data ?? []).filter((p) => p.category === s.plan.category);
  const included = (entitlements.data ?? []).filter((e) => e.included);

  return (
    <>
      <PageHeader title="Subscription" description="Your plan, usage and invoices." />
      <div className="space-y-6">
        {message && <Alert tone="green">{message}</Alert>}
        {s.simulated_billing && <SimulatedBillingNotice />}

        <div className="grid gap-6 lg:grid-cols-3">
          <Card title="Current plan" className="lg:col-span-2">
            <div className="space-y-3 text-sm">
              <div className="flex flex-wrap items-center gap-3">
                <span className="text-xl font-semibold text-slate-900">{s.plan.name}</span>
                <SubscriptionStatusBadge status={s.status} />
                {s.access === "read_only" && <Badge tone="red">Read-only</Badge>}
              </div>
              <p className="text-slate-600">{statusExplanation(s)}</p>
              <p className="text-slate-600">
                {s.billing_mode === "manual"
                  ? "Managed by ConnectHiveCRM under an agreement. Contact support to change it."
                  : `${formatMinor(s.plan.price_minor, s.plan.currency)} ${INTERVAL_LABELS[s.plan.billing_interval]} (plan version ${s.plan.version}).`}
              </p>
              {s.pending_plan && (
                <Alert tone="green">
                  Changes to {s.pending_plan.name} on {formatDate(s.current_period_end)}.
                </Alert>
              )}
              {s.items.filter((i) => i.kind === "addon" && !i.ended_at).length > 0 && (
                <p className="text-slate-600">
                  Add-ons:{" "}
                  {s.items
                    .filter((i) => i.kind === "addon" && !i.ended_at)
                    .map((i) => i.plan.name)
                    .join(", ")}
                </p>
              )}
              {canManage && selfService && (
                <div className="flex flex-wrap gap-3 pt-2">
                  {s.status === "cancel_at_period_end" ? (
                    <Button variant="secondary" loading={resume.isPending} onClick={() => resume.mutate()}>
                      Keep my subscription
                    </Button>
                  ) : (
                    ["trialing", "active"].includes(s.status) && (
                      <Button variant="secondary" onClick={() => setCancelling(true)}>
                        Cancel subscription
                      </Button>
                    )
                  )}
                </div>
              )}
            </div>
          </Card>
          <Card title="Usage">
            {usage.isLoading ? (
              <LoadingState />
            ) : usage.error ? (
              <ErrorState error={usage.error} />
            ) : (
              <div className="space-y-4">
                {(usage.data ?? []).filter((u) => u.enforced || u.limit != null).map((u) => (
                  <UsageMeter key={u.key} line={u} />
                ))}
              </div>
            )}
          </Card>
        </div>

        {selfService && canManage && (
          <Card title="Plans">
            {catalog.isLoading ? (
              <LoadingState />
            ) : (
              <div className="grid gap-4 md:grid-cols-3">
                {basePlans.map((plan) => {
                  const current = plan.code === s.plan.code;
                  return (
                    <div key={plan.code} className={clsx("flex flex-col rounded-xl p-5 ring-1", current ? "ring-2 ring-brand-500" : "ring-slate-200")}>
                      <div className="flex items-center justify-between">
                        <h3 className="font-semibold text-slate-900">{plan.name}</h3>
                        {current && <Badge tone="indigo">Current</Badge>}
                      </div>
                      <p className="mt-1 text-2xl font-semibold text-slate-900">
                        {formatMinor(plan.price_minor, plan.currency)}
                        <span className="text-sm font-normal text-slate-500"> {INTERVAL_LABELS[plan.billing_interval]}</span>
                      </p>
                      <p className="mt-2 flex-1 text-sm text-slate-600">{plan.description}</p>
                      <p className="mt-2 text-xs text-slate-500">
                        {plan.employee_limit == null ? "Unlimited employees" : `Up to ${plan.employee_limit} employees`}
                      </p>
                      <Button
                        className="mt-4"
                        variant={current ? "secondary" : "primary"}
                        onClick={() => setChanging(plan)}
                        disabled={current && !["trialing", "cancelled", "expired", "past_due", "grace_period"].includes(s.status)}
                      >
                        {current ? (s.status === "trialing" ? "Subscribe" : ["active", "cancel_at_period_end"].includes(s.status) ? "Current plan" : "Restart") : "Choose"}
                      </Button>
                    </div>
                  );
                })}
              </div>
            )}
          </Card>
        )}

        <Card title="Included features">
          {entitlements.isLoading ? (
            <LoadingState />
          ) : included.length === 0 ? (
            <EmptyState title="No features" />
          ) : (
            <ul className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
              {included.map((e) => (
                <li key={e.feature_key} className="flex items-center justify-between gap-2 rounded-lg px-3 py-2 text-sm ring-1 ring-slate-100">
                  <span>{e.name}</span>
                  {e.implemented ? <Badge tone="green">Available</Badge> : <Badge>Coming soon</Badge>}
                </li>
              ))}
            </ul>
          )}
        </Card>

        <Card title="Billing history" className="overflow-hidden [&>div]:p-0">
          {invoices.isLoading ? (
            <LoadingState />
          ) : invoices.error ? (
            <div className="p-4">
              <ErrorState error={invoices.error} onRetry={() => invoices.refetch()} />
            </div>
          ) : !invoices.data?.items.length ? (
            <EmptyState title="No invoices yet" description={s.billing_mode === "manual" ? "Your subscription is invoiced outside the app." : undefined} />
          ) : (
            <>
              <div className="overflow-x-auto">
                <table className="min-w-full divide-y divide-slate-200 text-sm">
                  <thead className="bg-slate-50 text-left text-xs font-semibold tracking-wide text-slate-600 uppercase">
                    <tr>
                      <th scope="col" className="px-4 py-3">Invoice</th>
                      <th scope="col" className="px-4 py-3">Issued</th>
                      <th scope="col" className="px-4 py-3">Amount</th>
                      <th scope="col" className="px-4 py-3">Status</th>
                      <th scope="col" className="px-4 py-3"><span className="sr-only">PDF</span></th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 bg-white">
                    {invoices.data.items.map((inv) => (
                      <tr key={inv.id}>
                        <td className="px-4 py-3">
                          <span className="font-mono text-xs">{inv.number}</span>
                          <p className="text-xs text-slate-500">{inv.lines[0]?.description}</p>
                        </td>
                        <td className="px-4 py-3 text-slate-600">{formatDate(inv.issued_at)}</td>
                        <td className="px-4 py-3 tabular-nums">{formatMinor(inv.total_minor, inv.currency)}</td>
                        <td className="px-4 py-3">
                          <span className="flex flex-wrap gap-1">
                            <Badge tone={inv.status === "paid" ? "green" : inv.status === "open" ? "amber" : "gray"}>{inv.status}</Badge>
                            {inv.is_simulated && <Badge tone="amber">Simulated</Badge>}
                          </span>
                        </td>
                        <td className="px-4 py-3 text-right">
                          {canManage && selfService && inv.status === "open" && (
                            <Button
                              variant="secondary"
                              onClick={() =>
                                subscriptionApi
                                  .payInvoice(inv.id)
                                  .then(setPaying)
                                  .catch((e) => setMessage(e instanceof ApiError ? e.message : "This invoice cannot be paid online."))
                              }
                            >
                              Pay
                            </Button>
                          )}
                          <Button variant="ghost" aria-label={`Download invoice ${inv.number} as PDF`} onClick={() => subscriptionApi.invoicePdf(inv).catch(() => setMessage("The invoice could not be downloaded."))}>PDF</Button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <Pagination page={invoicePage} pages={invoices.data.pages} total={invoices.data.total} pageSize={10} onPageChange={setInvoicePage} />
            </>
          )}
        </Card>
      </div>

      <div className="mt-6">
        <PaymentsCard canManage={canManage && selfService} onPay={setPaying} />
      </div>

      <div className="mt-6">
        <TaxProfileCard canEdit={canManage} />
      </div>

      {changing && (
        <ChangePlanDialog
          plan={changing}
          onClose={() => setChanging(null)}
          onDone={(m) => { setChanging(null); setMessage(m); }}
          onCheckout={(o) => { setChanging(null); setPaying(o); }}
        />
      )}
      {paying && <PayDialog options={paying} onClose={(m) => { setPaying(null); if (m) setMessage(m); }} />}
      {cancelling && <CancelDialog subscription={s} onClose={() => setCancelling(false)} onDone={(m) => { setCancelling(false); setMessage(m); }} />}
    </>
  );
}
