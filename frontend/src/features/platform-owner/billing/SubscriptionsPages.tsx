import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { useState, type FormEvent } from "react";
import { Link, useParams } from "react-router";

import { ApiError } from "@/api/client";
import { idempotencyKey, platformBillingApi } from "@/api/billing";
import { Pagination } from "@/components/Pagination";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select, StatTile, Textarea } from "@/components/ui";
import { Dialog, STATUS_META, SimulatedBillingNotice, SubscriptionStatusBadge, UsageMeter } from "@/components/subscription";
import { RefundDialog } from "@/features/platform-owner/billing/TaxRefundPages";
import { useDebouncedValue } from "@/hooks/useDebouncedValue";
import type { Invoice, MoneyByCurrency, Subscription, SubscriptionDetail, SubscriptionStatus } from "@/types/api";
import { formatDate, formatDateTime, formatMinor, INTERVAL_LABELS } from "@/utils/format";

const header = "px-4 py-3 text-left text-xs font-semibold tracking-wide text-slate-600 uppercase";

function money(list: MoneyByCurrency[]) {
  return list.length ? list.map((m) => formatMinor(m.amount_minor, m.currency)).join(" + ") : "—";
}

export function BillingOverviewPage() {
  const o = useQuery({ queryKey: ["platform", "billing", "overview"], queryFn: platformBillingApi.overview });
  if (o.isLoading) return <LoadingState />;
  if (o.error || !o.data) return <ErrorState error={o.error} onRetry={() => o.refetch()} />;
  const d = o.data;
  const s = d.by_status;
  return (
    <>
      <PageHeader title="Subscriptions overview" description="Subscription states and revenue across all companies." />
      <div className="space-y-6">
        {d.simulated_billing && <SimulatedBillingNotice />}
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
          <StatTile label="Companies" value={d.tenants_total} hint={`${d.tenants_inactive} deactivated`} />
          <StatTile label="Active subscriptions" value={s.active + s.cancel_at_period_end} />
          <StatTile label="Trials" value={s.trialing} />
          <StatTile label="Past due / grace" value={s.past_due + s.grace_period} />
          <StatTile label="Expired" value={s.expired} />
          <StatTile label="Cancelled" value={s.cancelled} />
          <StatTile label="Suspended" value={s.suspended} />
        </div>
        <div className="grid gap-4 lg:grid-cols-3">
          <Card title="Collected (last 30 days)">
            <p className="text-2xl font-semibold text-slate-900">{money(d.collected_30d)}</p>
            <p className="mt-1 text-xs text-slate-500">Actual: succeeded real payments only.</p>
          </Card>
          <Card title="Contracted MRR (estimate)">
            <p className="text-2xl font-semibold text-slate-900">{money(d.mrr_estimate)}</p>
            <p className="mt-1 text-xs text-slate-500">
              Estimate from agreed prices of paying, provider-billed subscriptions with real payments. Excludes trials,
              manual billing and simulated payments. ARR estimate: {money(d.arr_estimate)}.
            </p>
          </Card>
          <Card title="Simulated payments (last 30 days)">
            <p className="text-2xl font-semibold text-amber-700">{money(d.simulated_collected_30d)}</p>
            <p className="mt-1 text-xs text-slate-500">Development simulator only. Never revenue.</p>
          </Card>
        </div>
        <Card title="Recent subscription events">
          {d.recent_events.length === 0 ? (
            <EmptyState title="No events yet" />
          ) : (
            <ul className="divide-y divide-slate-100 text-sm">
              {d.recent_events.map((e, i) => (
                <li key={i} className="flex flex-wrap justify-between gap-2 py-2">
                  <span>
                    <span className="font-medium">{e.tenant}</span> · {e.event_type.replaceAll("_", " ")}
                    {e.to_status && ` → ${STATUS_META[e.to_status as SubscriptionStatus]?.label ?? e.to_status}`}
                  </span>
                  <span className="text-xs text-slate-500">
                    {e.source} · {formatDateTime(e.created_at)}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>
    </>
  );
}

const PAGE_SIZE = 25;

export function SubscriptionsPage() {
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(1);
  const q = useDebouncedValue(search.trim(), 300);
  const list = useQuery({
    queryKey: ["platform", "subscriptions", q, status, page],
    queryFn: ({ signal }) => platformBillingApi.subscriptions({ q: q || undefined, status: status || undefined, page, page_size: PAGE_SIZE }, signal),
    placeholderData: keepPreviousData,
  });
  return (
    <>
      <PageHeader title="Company subscriptions" description="Search companies and manage their subscriptions." />
      <Card className="overflow-hidden [&>div]:p-0">
        <div className="grid gap-3 border-b border-slate-100 p-4 sm:grid-cols-[1fr_14rem]">
          <Input type="search" aria-label="Search companies" placeholder="Company name or subdomain" value={search} onChange={(e) => { setSearch(e.target.value); setPage(1); }} />
          <Select aria-label="Filter by status" value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }}>
            <option value="">Any status</option>
            {Object.entries(STATUS_META).map(([value, meta]) => (
              <option key={value} value={value}>
                {meta.label}
              </option>
            ))}
          </Select>
        </div>
        {list.isLoading ? (
          <LoadingState />
        ) : list.error ? (
          <div className="p-4">
            <ErrorState error={list.error} onRetry={() => list.refetch()} />
          </div>
        ) : !list.data?.items.length ? (
          <EmptyState title="No subscriptions found" />
        ) : (
          <>
            <div className="overflow-x-auto">
              <table className={clsx("min-w-full divide-y divide-slate-200 text-sm", list.isFetching && "opacity-60")}>
                <thead className="bg-slate-50">
                  <tr>
                    <th scope="col" className={header}>Company</th>
                    <th scope="col" className={header}>Plan</th>
                    <th scope="col" className={header}>Status</th>
                    <th scope="col" className={clsx(header, "hidden md:table-cell")}>Renews / trial ends</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 bg-white">
                  {list.data.items.map((r) => (
                    <tr key={r.subscription_id} className="hover:bg-slate-50">
                      <td className="px-4 py-3">
                        <Link to={`/subscriptions/${r.subscription_id}`} className="font-medium text-slate-900 hover:text-brand-800">
                          {r.tenant_name}
                        </Link>
                        <p className="text-xs text-slate-500">
                          {r.tenant_slug}
                          {r.tenant_status !== "active" && " · deactivated"}
                        </p>
                      </td>
                      <td className="px-4 py-3 text-slate-700">
                        {r.plan_name}
                        <p className="text-xs text-slate-500">
                          {r.billing_mode === "manual" ? "Manual billing" : `${formatMinor(r.price_minor, r.currency)} ${INTERVAL_LABELS[r.billing_interval]}`}
                        </p>
                      </td>
                      <td className="px-4 py-3">
                        <SubscriptionStatusBadge status={r.status} />
                      </td>
                      <td className="hidden px-4 py-3 text-slate-600 md:table-cell">{formatDate(r.status === "trialing" ? r.trial_ends_at : r.current_period_end)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pagination page={page} pages={list.data.pages} total={list.data.total} pageSize={PAGE_SIZE} onPageChange={setPage} />
          </>
        )}
      </Card>
    </>
  );
}

type ActionKind = "change" | "cancel" | "reactivate" | "suspend" | "unsuspend" | "extend" | "override" | "note";

function ActionDialog({ kind, sub, onClose, onDone }: { kind: ActionKind; sub: Subscription; onClose: () => void; onDone: (text: string) => void }) {
  const qc = useQueryClient();
  const plans = useQuery({ queryKey: ["platform", "plans", "active"], queryFn: () => platformBillingApi.plans("active"), enabled: kind === "change" });
  const [reason, setReason] = useState("");
  const [planVersion, setPlanVersion] = useState("");
  const [effective, setEffective] = useState<"now" | "period_end">("now");
  const [billingMode, setBillingMode] = useState<"manual" | "provider">(sub.billing_mode);
  const [ack, setAck] = useState(false);
  const [atPeriodEnd, setAtPeriodEnd] = useState(false);
  const [days, setDays] = useState("7");
  const [target, setTarget] = useState<"feature" | "limit">("limit");
  const [featureKey, setFeatureKey] = useState("");
  const [enabled, setEnabled] = useState(true);
  const [limitKey, setLimitKey] = useState("employees");
  const [limitValue, setLimitValue] = useState("");
  const [expires, setExpires] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [overLimit, setOverLimit] = useState(false);
  const [key] = useState(idempotencyKey);

  const run = useMutation({
    mutationFn: async () => {
      switch (kind) {
        case "change":
          return platformBillingApi.changePlan(sub.id, { plan_version_id: planVersion, effective, reason, billing_mode: billingMode, acknowledge_over_limit: ack }, key);
        case "cancel":
          return platformBillingApi.action(sub.id, "cancel", { reason, at_period_end: atPeriodEnd }, key);
        case "reactivate":
        case "suspend":
        case "unsuspend":
          return platformBillingApi.action(sub.id, kind, { reason }, key);
        case "extend":
          return platformBillingApi.extendTrial(sub.id, Number(days), reason, key);
        case "note":
          return platformBillingApi.note(sub.id, reason);
        case "override":
          return platformBillingApi.addOverride(
            sub.id,
            target === "feature"
              ? { feature_key: featureKey, enabled, reason, expires_at: expires ? new Date(expires).toISOString() : null }
              : { limit_key: limitKey, limit_value: limitValue === "" ? null : Number(limitValue), reason, expires_at: expires ? new Date(expires).toISOString() : null },
          );
      }
    },
    onSuccess: async () => {
      await qc.invalidateQueries({ queryKey: ["platform"] });
      onDone("Saved.");
    },
    onError: (e) => {
      if (e instanceof ApiError && e.code === "over_limit") setOverLimit(true);
      setError(e instanceof ApiError ? e.message : "Action failed");
    },
  });

  const titles: Record<ActionKind, string> = {
    change: "Change plan",
    cancel: "Cancel subscription",
    reactivate: "Reactivate subscription",
    suspend: "Suspend access",
    unsuspend: "Lift suspension",
    extend: "Extend trial",
    override: "Add entitlement override",
    note: "Add internal note",
  };
  const minReason = kind === "note" ? 2 : 5;
  const submit = (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    run.mutate();
  };

  return (
    <Dialog title={titles[kind]} description={kind === "note" ? "Visible to platform owners only." : "Recorded in the subscription history and the platform audit log."} onClose={onClose}>
      <form onSubmit={submit} className="space-y-4">
        {kind === "change" && (
          <>
            <Field label="Plan" htmlFor="pv">
              <Select id="pv" value={planVersion} onChange={(e) => setPlanVersion(e.target.value)} required>
                <option value="">Choose a plan</option>
                {(plans.data ?? []).filter((p) => p.current_version).map((p) => (
                  <option key={p.id} value={p.current_version!.id}>
                    {p.name} v{p.current_version!.version} ({formatMinor(p.current_version!.price_minor, p.current_version!.currency)}){p.is_public ? "" : " · private"}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="When" htmlFor="eff">
              <Select id="eff" value={effective} onChange={(e) => setEffective(e.target.value as "now" | "period_end")}>
                <option value="now">Now</option>
                <option value="period_end" disabled={!sub.current_period_end}>At the end of the current period</option>
              </Select>
            </Field>
            <Field label="Billing" htmlFor="bm" hint="Manual: no charges, managed by you. Provider: charged online at renewal.">
              <Select id="bm" value={billingMode} onChange={(e) => setBillingMode(e.target.value as "manual" | "provider")}>
                <option value="manual">Manual</option>
                <option value="provider">Provider</option>
              </Select>
            </Field>
            {overLimit && (
              <label className="flex items-center gap-2 text-sm text-amber-900">
                <input type="checkbox" checked={ack} onChange={(e) => setAck(e.target.checked)} /> Apply although usage exceeds the new limits
              </label>
            )}
          </>
        )}
        {kind === "cancel" && sub.status === "active" && sub.current_period_end && (
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={atPeriodEnd} onChange={(e) => setAtPeriodEnd(e.target.checked)} /> At the end of the current period
          </label>
        )}
        {kind === "extend" && (
          <Field label="Extra days" htmlFor="days" hint="Up to 90 days ahead in total">
            <Input id="days" inputMode="numeric" value={days} onChange={(e) => setDays(e.target.value)} />
          </Field>
        )}
        {kind === "override" && (
          <>
            <Field label="Override" htmlFor="ot">
              <Select id="ot" value={target} onChange={(e) => setTarget(e.target.value as "feature" | "limit")}>
                <option value="limit">A limit</option>
                <option value="feature">A feature</option>
              </Select>
            </Field>
            {target === "feature" ? (
              <>
                <Field label="Feature key" htmlFor="fk" hint="e.g. analytics.people_analytics">
                  <Input id="fk" value={featureKey} onChange={(e) => setFeatureKey(e.target.value)} required />
                </Field>
                <label className="flex items-center gap-2 text-sm">
                  <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} /> Grant (untick to remove it)
                </label>
              </>
            ) : (
              <div className="grid gap-4 sm:grid-cols-2">
                <Field label="Limit" htmlFor="lk">
                  <Select id="lk" value={limitKey} onChange={(e) => setLimitKey(e.target.value)}>
                    <option value="employees">Employee records</option>
                    <option value="admins">Company Admins</option>
                    <option value="users">Active logins</option>
                    <option value="storage_mb">Storage (MB)</option>
                  </Select>
                </Field>
                <Field label="Value" htmlFor="lv" hint="Empty = unlimited">
                  <Input id="lv" inputMode="numeric" value={limitValue} onChange={(e) => setLimitValue(e.target.value)} />
                </Field>
              </div>
            )}
            <Field label="Expires (optional)" htmlFor="exp">
              <Input id="exp" type="date" value={expires} onChange={(e) => setExpires(e.target.value)} />
            </Field>
          </>
        )}
        <Field label={kind === "note" ? "Note" : "Reason"} htmlFor="reason" hint={`At least ${minReason} characters`}>
          <Textarea id="reason" rows={3} maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)} required minLength={minReason} />
        </Field>
        {error && <Alert>{error}</Alert>}
        <div className="flex justify-end gap-3">
          <Button variant="secondary" onClick={onClose}>
            Close
          </Button>
          <Button type="submit" variant={["cancel", "suspend"].includes(kind) ? "danger" : "primary"} loading={run.isPending} disabled={reason.trim().length < minReason}>
            Confirm
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

export function SubscriptionDetailPage() {
  const { id } = useParams();
  const qc = useQueryClient();
  const detail = useQuery({ queryKey: ["platform", "subscription", id], queryFn: () => platformBillingApi.subscription(id!) });
  const invoices = useQuery({ queryKey: ["platform", "subscription", id, "invoices"], queryFn: () => platformBillingApi.subscriptionInvoices(id!) });
  const [action, setAction] = useState<ActionKind | null>(null);
  const [refunding, setRefunding] = useState<Invoice | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const revoke = useMutation({
    mutationFn: ({ overrideId, reason }: { overrideId: string; reason: string }) => platformBillingApi.revokeOverride(id!, overrideId, reason),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["platform", "subscription", id] }),
  });

  if (detail.isLoading) return <LoadingState />;
  if (detail.error || !detail.data) return <ErrorState error={detail.error} onRetry={() => detail.refetch()} />;
  const d: SubscriptionDetail = detail.data;
  const s = d.subscription;
  const can = (status: SubscriptionStatus[]) => status.includes(s.status);

  return (
    <>
      <PageHeader
        title={d.tenant_name}
        description={`${d.tenant_slug}${d.tenant_status !== "active" ? " · company deactivated" : ""}`}
        actions={
          <Link to="/subscriptions" className="text-sm font-medium text-brand-700 hover:text-brand-800">
            ← All subscriptions
          </Link>
        }
      />
      {message && (
        <div className="mb-4">
          <Alert tone="green">{message}</Alert>
        </div>
      )}
      <div className="grid gap-6 lg:grid-cols-3">
        <Card title="Subscription" className="lg:col-span-2">
          <div className="space-y-3 text-sm">
            <div className="flex flex-wrap items-center gap-3">
              <span className="text-lg font-semibold">{s.plan.name} v{s.plan.version}</span>
              <SubscriptionStatusBadge status={s.status} />
              <Badge>{s.billing_mode === "manual" ? "Manual billing" : "Provider billing"}</Badge>
            </div>
            <dl className="grid grid-cols-2 gap-x-4 gap-y-1">
              <dt className="text-slate-500">Price agreed</dt>
              <dd>{formatMinor(s.plan.price_minor, s.plan.currency)} {INTERVAL_LABELS[s.plan.billing_interval]}</dd>
              <dt className="text-slate-500">Trial ends</dt>
              <dd>{formatDate(s.trial_ends_at)}</dd>
              <dt className="text-slate-500">Current period</dt>
              <dd>
                {formatDate(s.current_period_start)} – {formatDate(s.current_period_end)}
              </dd>
              <dt className="text-slate-500">Scheduled change</dt>
              <dd>{s.pending_plan ? `${s.pending_plan.name} at period end` : "—"}</dd>
              <dt className="text-slate-500">Add-ons</dt>
              <dd>{s.items.filter((i) => i.kind === "addon" && !i.ended_at).map((i) => i.plan.name).join(", ") || "—"}</dd>
            </dl>
            <div className="flex flex-wrap gap-2 pt-2">
              <Button variant="secondary" onClick={() => setAction("change")}>Change plan</Button>
              {can(["trialing"]) && <Button variant="secondary" onClick={() => setAction("extend")}>Extend trial</Button>}
              {can(["trialing", "active", "past_due", "grace_period", "cancel_at_period_end"]) && (
                <Button variant="secondary" onClick={() => setAction("cancel")}>Cancel</Button>
              )}
              {can(["cancelled", "expired", "cancel_at_period_end"]) && <Button variant="secondary" onClick={() => setAction("reactivate")}>Reactivate</Button>}
              {s.status === "suspended" ? (
                <Button onClick={() => setAction("unsuspend")}>Lift suspension</Button>
              ) : (
                <Button variant="danger" onClick={() => setAction("suspend")}>Suspend</Button>
              )}
              <Button variant="ghost" onClick={() => setAction("note")}>Add note</Button>
            </div>
          </div>
        </Card>
        <Card title="Usage">
          <div className="space-y-4">
            {d.usage.filter((u) => u.enforced).map((u) => (
              <UsageMeter key={u.key} line={u} />
            ))}
          </div>
        </Card>
      </div>

      <div className="mt-6 grid gap-6 lg:grid-cols-2">
        <Card title="Entitlement overrides" actions={<Button variant="secondary" onClick={() => setAction("override")}>Add</Button>}>
          {d.overrides.length === 0 ? (
            <EmptyState title="No overrides" description="This company gets exactly what its plan includes." />
          ) : (
            <ul className="divide-y divide-slate-100 text-sm">
              {d.overrides.map((o) => (
                <li key={o.id} className="flex flex-wrap items-start justify-between gap-2 py-2">
                  <span>
                    <span className="font-medium">
                      {o.feature_key ? `${o.enabled ? "Grant" : "Remove"} ${o.feature_key}` : `${o.limit_key} = ${o.limit_value ?? "unlimited"}`}
                    </span>
                    <p className="text-xs text-slate-500">
                      {o.reason} · {o.created_by_email ?? "system"} · {o.expires_at ? `expires ${formatDate(o.expires_at)}` : "no expiry"}
                    </p>
                  </span>
                  {o.revoked_at ? (
                    <Badge>Revoked</Badge>
                  ) : (
                    <Button
                      variant="ghost"
                      onClick={() => {
                        const reason = window.prompt("Reason for revoking this override (at least 5 characters)");
                        if (reason && reason.trim().length >= 5) revoke.mutate({ overrideId: o.id, reason: reason.trim() });
                      }}
                    >
                      Revoke
                    </Button>
                  )}
                </li>
              ))}
            </ul>
          )}
        </Card>
        <Card title="History">
          <ol className="max-h-96 space-y-3 overflow-y-auto text-sm">
            {d.events.map((e) => (
              <li key={e.id}>
                <p className="font-medium text-slate-800">
                  {e.event_type.replaceAll("_", " ")}
                  {e.to_status && e.from_status !== e.to_status && ` → ${STATUS_META[e.to_status as SubscriptionStatus]?.label ?? e.to_status}`}
                  {e.to_plan && ` · ${e.to_plan}`}
                </p>
                <p className="text-xs text-slate-500">
                  {formatDateTime(e.created_at)} · {e.source}
                  {e.actor_email && ` · ${e.actor_email}`}
                  {e.reason && ` · “${e.reason}”`}
                </p>
              </li>
            ))}
          </ol>
        </Card>
      </div>

      <Card title="Invoices" className="mt-6 overflow-hidden [&>div]:p-0">
        {!invoices.data?.items.length ? (
          <EmptyState title="No invoices" />
        ) : (
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 text-sm">
              <thead className="bg-slate-50">
                <tr>
                  <th scope="col" className={header}>Invoice</th>
                  <th scope="col" className={header}>Issued</th>
                  <th scope="col" className={header}>Total</th>
                  <th scope="col" className={header}>Status</th>
                  <th scope="col" className={header}><span className="sr-only">Actions</span></th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 bg-white">
                {invoices.data.items.map((i) => (
                  <tr key={i.id}>
                    <td className="px-4 py-3 font-mono text-xs">{i.number}</td>
                    <td className="px-4 py-3">{formatDate(i.issued_at)}</td>
                    <td className="px-4 py-3 tabular-nums">{formatMinor(i.total_minor, i.currency)}</td>
                    <td className="px-4 py-3">
                      <span className="flex gap-1">
                        <Badge tone={i.status === "paid" ? "green" : i.status === "open" ? "amber" : "gray"}>{i.status}</Badge>
                        {i.is_simulated && <Badge tone="amber">Simulated</Badge>}
                        {!!i.refunded_minor && <Badge tone="gray">Refunded {formatMinor(i.refunded_minor, i.currency)}</Badge>}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-right whitespace-nowrap">
                      <Button variant="ghost" aria-label={`Download invoice ${i.number} as PDF`} onClick={() => platformBillingApi.invoicePdf(i)}>PDF</Button>
                      {i.payment_id && (i.payment_status === "succeeded" || i.payment_status === "refunded") && (
                        <Button variant="ghost" onClick={() => setRefunding(i)}>Refunds</Button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {refunding && <RefundDialog invoice={refunding} onClose={() => (setRefunding(null), invoices.refetch())} />}

      {action && (
        <ActionDialog
          kind={action}
          sub={s}
          onClose={() => setAction(null)}
          onDone={(text) => {
            setAction(null);
            setMessage(text);
          }}
        />
      )}
    </>
  );
}
