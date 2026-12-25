import clsx from "clsx";
import { useState } from "react";
import { Link, useParams } from "react-router";

import { useQuery } from "@tanstack/react-query";

import { ApiError } from "@/api/client";
import { tenantAdminApi, type Health, type TenantUsage } from "@/api/phase17";
import { useAuth } from "@/features/auth/AuthProvider";
import { Pagination } from "@/components/Pagination";
import { Building2, ClipboardCheck, CreditCard, LayoutDashboard, ListChecks, RefreshCw, ScrollText,
  Percent,
  Activity,
  Siren,
  ToggleLeft,
  ShieldCheck,
} from "lucide-react";

import { Shell, type NavItem } from "@/components/layout/Shell";
import { StepUpPrompt } from "@/features/platform-owner/StepUpPrompt";
import {
  Alert,
  Badge,
  Button,
  Card,
  EmptyState,
  ErrorState,
  Field,
  Input,
  LoadingState,
  PageHeader,
  Select,
  StatTile,
  Textarea,
} from "@/components/ui";
import { usePlatformAudit, usePlatformOverview, useSetTenantStatus, useTenant, useTenants } from "@/features/platform-owner/hooks";
import { useDebouncedValue } from "@/hooks/useDebouncedValue";
import type { TenantStatus } from "@/types/api";
import { formatDate, formatDateTime } from "@/utils/format";
import { Perm } from "@/utils/permissions";

const NAV: NavItem[] = [
  { to: "/", label: "Overview", icon: LayoutDashboard },
  {
    to: "/companies",
    label: "Companies",
    icon: Building2,
    anyOf: [Perm.PLATFORM_TENANTS_READ],
  },
  {
    to: "/billing",
    label: "Billing",
    icon: CreditCard,
    anyOf: [Perm.PLATFORM_BILLING_READ],
  },
  {
    to: "/subscriptions",
    label: "Subscriptions",
    icon: RefreshCw,
    anyOf: [Perm.PLATFORM_BILLING_READ],
  },
  {
    to: "/tax-rates",
    label: "Tax rates",
    icon: Percent,
    anyOf: [Perm.PLATFORM_BILLING_READ],
  },
  {
    to: "/plans",
    label: "Plans",
    icon: ClipboardCheck,
    anyOf: [Perm.PLATFORM_PLANS_MANAGE],
  },
  {
    to: "/features",
    label: "Features",
    icon: ListChecks,
    anyOf: [Perm.PLATFORM_PLANS_MANAGE],
  },
  {
    to: "/audit",
    label: "Audit log",
    icon: ScrollText,
    anyOf: [Perm.PLATFORM_AUDIT_READ],
  },
  { to: "/operations", label: "Operations", icon: Activity, anyOf: [Perm.PLATFORM_OPERATIONS_READ] },
  { to: "/flags", label: "Feature switches", icon: ToggleLeft, anyOf: [Perm.PLATFORM_OPERATIONS_READ] },
  { to: "/incidents", label: "Incidents", icon: Siren, anyOf: [Perm.PLATFORM_OPERATIONS_READ] },
  { to: "/security", label: "Security", icon: ShieldCheck, anyOf: [Perm.PLATFORM_SECURITY_MANAGE] },
];

export function PlatformLayout() {
  return (
    <>
      <Shell nav={NAV} search={false} contextLabel="Platform console" />
      <StepUpPrompt />
    </>
  );
}

const header = "px-4 py-3 text-left text-xs font-semibold tracking-wide text-slate-600 uppercase";

function StatusPill({ status }: { status: TenantStatus }) {
  return <Badge tone={status === "active" ? "green" : "gray"}>{status === "active" ? "Active" : "Inactive"}</Badge>;
}

export function PlatformOverviewPage() {
  const { data, isLoading, error, refetch } = usePlatformOverview();
  return (
    <>
      <PageHeader title="Platform overview" description="Registered companies and accounts across ConnectHiveCRM." />
      {isLoading ? (
        <LoadingState />
      ) : error || !data ? (
        <ErrorState error={error} onRetry={() => refetch()} />
      ) : (
        <div className="space-y-6">
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
            <StatTile label="Companies" value={data.tenants_total} hint={`${data.tenants_new_30d} registered in the last 30 days`} />
            <StatTile label="Active companies" value={data.tenants_active} />
            <StatTile label="Inactive companies" value={data.tenants_inactive} />
            <StatTile label="User accounts" value={data.users_total} />
            <StatTile label="Active company memberships" value={data.memberships_active} />
          </div>
          <p className="text-xs text-slate-400">Generated {formatDateTime(data.generated_at)}.</p>
          <Link to="/companies" className="text-sm font-medium text-brand-700 hover:text-brand-800">
            View companies →
          </Link>
        </div>
      )}
    </>
  );
}

const PAGE_SIZE = 25;

export function TenantsPage() {
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState<TenantStatus | "">("");
  const [page, setPage] = useState(1);
  const q = useDebouncedValue(search.trim(), 300);
  const tenants = useTenants({ q: q || undefined, status: status || undefined, page, page_size: PAGE_SIZE });

  return (
    <>
      <PageHeader title="Companies" description="Every registered company. Employee data is not visible here." />
      <Card className="overflow-hidden [&>div]:p-0">
        <div className="grid gap-3 border-b border-slate-100 p-4 sm:grid-cols-[1fr_12rem]">
          <Input
            type="search"
            aria-label="Search companies"
            placeholder="Search by name or subdomain"
            value={search}
            onChange={(e) => {
              setSearch(e.target.value);
              setPage(1);
            }}
          />
          <Select
            aria-label="Filter by status"
            value={status}
            onChange={(e) => {
              setStatus(e.target.value as TenantStatus | "");
              setPage(1);
            }}
          >
            <option value="">Any status</option>
            <option value="active">Active</option>
            <option value="inactive">Inactive</option>
          </Select>
        </div>
        {tenants.isLoading ? (
          <LoadingState />
        ) : tenants.error ? (
          <div className="p-4">
            <ErrorState error={tenants.error} onRetry={() => tenants.refetch()} />
          </div>
        ) : !tenants.data?.items.length ? (
          <EmptyState title="No companies found" description="Try a different search or filter." />
        ) : (
          <>
            <div className="overflow-x-auto">
              <table className={clsx("min-w-full divide-y divide-slate-200 text-sm", tenants.isFetching && "opacity-60")} aria-busy={tenants.isFetching}>
                <thead className="bg-slate-50">
                  <tr>
                    <th scope="col" className={header}>Company</th>
                    <th scope="col" className={header}>Status</th>
                    <th scope="col" className={clsx(header, "hidden md:table-cell")}>Users</th>
                    <th scope="col" className={clsx(header, "hidden md:table-cell")}>Registered</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 bg-white">
                  {tenants.data.items.map((t) => (
                    <tr key={t.id} className="hover:bg-slate-50">
                      <td className="px-4 py-3">
                        <Link to={`/companies/${t.id}`} className="font-medium text-slate-900 hover:text-brand-800">
                          {t.name}
                        </Link>
                        <p className="text-xs text-slate-500">{t.hostname ?? t.slug}</p>
                      </td>
                      <td className="px-4 py-3">
                        <StatusPill status={t.status} />
                      </td>
                      <td className="hidden px-4 py-3 text-slate-600 tabular-nums md:table-cell">{t.user_count}</td>
                      <td className="hidden px-4 py-3 text-slate-600 md:table-cell">{formatDate(t.created_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pagination page={page} pages={tenants.data.pages} total={tenants.data.total} pageSize={PAGE_SIZE} onPageChange={setPage} />
          </>
        )}
      </Card>
    </>
  );
}

const MONTHS = Array.from({ length: 12 }, (_, i) => new Intl.DateTimeFormat("en", { month: "long" }).format(new Date(2000, i, 1)));
const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

export function TenantDetailPage() {
  const { id } = useParams();
  const tenant = useTenant(id);
  const setStatus = useSetTenantStatus();
  const [reason, setReason] = useState("");
  const [message, setMessage] = useState<{ tone: "red" | "green"; text: string } | null>(null);

  if (tenant.isLoading) return <LoadingState />;
  if (tenant.error || !tenant.data) return <ErrorState error={tenant.error} onRetry={() => tenant.refetch()} />;
  const t = tenant.data;
  const deactivating = t.status === "active";

  const change = async () => {
    const verb = deactivating ? "Deactivate" : "Reactivate";
    const consequence = deactivating
      ? "Its users will be signed out and blocked until it is reactivated. No data is deleted."
      : "Its users will be able to sign in again.";
    if (!window.confirm(`${verb} ${t.name}? ${consequence}`)) return;
    setMessage(null);
    try {
      await setStatus.mutateAsync({ id: t.id, status: deactivating ? "inactive" : "active", reason: reason.trim() });
      setReason("");
      setMessage({ tone: "green", text: `${t.name} is now ${deactivating ? "inactive" : "active"}.` });
    } catch (e) {
      setMessage({ tone: "red", text: e instanceof ApiError ? e.message : "Could not change the status" });
    }
  };

  const rows: [string, string][] = [
    ["Subdomain", t.slug],
    ["Legal name", t.legal_name ?? "—"],
    ["Business e-mail", t.business_email ?? "—"],
    ["Country", t.country],
    ["Time zone", t.timezone],
    ["Currency", t.default_currency],
    ["Financial year starts", MONTHS[t.fiscal_year_start_month - 1] ?? "—"],
    ["Working days", t.work_week.map((d) => WEEKDAYS[d - 1]).join(", ")],
    ["Registered", formatDateTime(t.created_at)],
  ];

  return (
    <>
      <PageHeader
        title={t.name}
        description={t.hostname ?? t.slug}
        actions={
          <Link to="/companies" className="text-sm font-medium text-brand-700 hover:text-brand-800">
            ← All companies
          </Link>
        }
      />
      {message && (
        <div className="mb-4">
          <Alert tone={message.tone}>{message.text}</Alert>
        </div>
      )}
      <div className="grid gap-6 lg:grid-cols-3">
        <Card title="Configuration" className="lg:col-span-2">
          <dl className="divide-y divide-slate-100 text-sm">
            {rows.map(([label, value]) => (
              <div key={label} className="flex justify-between gap-4 py-2.5">
                <dt className="text-slate-500">{label}</dt>
                <dd className="text-right font-medium break-all text-slate-900">{value}</dd>
              </div>
            ))}
          </dl>
        </Card>
        <div className="space-y-6">
          <Card title="Status">
            <div className="space-y-4">
              <div className="flex items-center justify-between text-sm">
                <StatusPill status={t.status} />
                <span className="text-slate-500">
                  {t.active_user_count} of {t.user_count} users active
                </span>
              </div>
              <Field label="Reason (required, recorded in the audit log)" htmlFor="status-reason" required>
                <Textarea id="status-reason" rows={2} maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)} />
              </Field>
              <Button variant={deactivating ? "danger" : "primary"} className="w-full" loading={setStatus.isPending} disabled={reason.trim().length < 3} onClick={change}>
                {deactivating ? "Deactivate company" : "Reactivate company"}
              </Button>
            </div>
          </Card>
          <Card title="Domains">
            <ul className="space-y-2 text-sm">
              {t.domains.map((d) => (
                <li key={d.hostname} className="flex flex-wrap items-center justify-between gap-2">
                  <span className="break-all">{d.hostname}</span>
                  <span className="flex gap-1">
                    {d.is_primary && <Badge tone="indigo">Primary</Badge>}
                    <Badge tone={d.is_verified ? "green" : "amber"}>{d.is_verified ? "Verified" : "Unverified"}</Badge>
                  </span>
                </li>
              ))}
            </ul>
          </Card>
        </div>
      </div>
      <TenantUsageSection tenantId={t.id} />
    </>
  );
}

const HEALTH_TONE: Record<Health, "green" | "amber" | "red"> = { ok: "green", warning: "amber", critical: "red" };
const WARN_TONE = { ok: "green", near: "amber", at_limit: "amber", over: "red" } as const;
const mb = (bytes: number) => `${(bytes / 1048576).toFixed(1)} MB`;

function UsageCards({ u }: { u: TenantUsage }) {
  return (
    <div className="grid gap-6 lg:grid-cols-3">
      <Card title="Usage">
        <dl className="divide-y divide-slate-100 text-sm">
          {([
            ["Employees", u.employees.toLocaleString()],
            ["Active users", u.active_users.toLocaleString()],
            ["Stored files", `${u.storage.files.toLocaleString()} · ${mb(u.storage.bytes)}`],
            [`API requests (${u.api_window_days} days)`, u.api.requests.toLocaleString()],
            ["Server error rate", u.api.server_error_rate_pct === null ? "—" : `${u.api.server_error_rate_pct}%`],
            ["Average response", u.api.avg_ms === null ? "—" : `${u.api.avg_ms} ms`],
            ["Last request", u.api.last_request_at ? formatDateTime(u.api.last_request_at) : "—"],
            ["Plan", u.subscription.plan ?? "No subscription"],
          ] as [string, string][]).map(([k, v]) => (
            <div key={k} className="flex justify-between gap-4 py-2"><dt className="text-slate-500">{k}</dt><dd className="text-right font-medium text-slate-900">{v}</dd></div>
          ))}
        </dl>
      </Card>
      <Card title="Health">
        <p className="mb-3"><Badge tone={HEALTH_TONE[u.health.status]}>{u.health.status}</Badge></p>
        <ul className="space-y-2 text-sm">
          {u.health.indicators.map((i) => (
            <li key={i.key} className="flex items-start justify-between gap-2"><span>{i.detail}</span><Badge tone={HEALTH_TONE[i.status]}>{i.status}</Badge></li>
          ))}
        </ul>
        <h3 className="mt-4 mb-2 text-xs font-semibold text-slate-500 uppercase">Background jobs ({u.window_days} days)</h3>
        <ul className="space-y-1 text-sm">
          {Object.entries(u.jobs).map(([kind, counts]) => (
            <li key={kind} className="flex justify-between gap-2"><span>{kind.replaceAll("_", " ")}</span><span className="text-slate-600">{Object.entries(counts).map(([s, n]) => `${s} ${n}`).join(" · ") || "none"}</span></li>
          ))}
        </ul>
      </Card>
      <Card title="Limits & entitlements">
        <ul className="space-y-2 text-sm">
          {u.limits.map((l) => (
            <li key={l.key} className="flex items-center justify-between gap-2">
              <span>{l.key.replaceAll("_", " ")}{l.overridden && <span className="text-xs text-slate-500"> (override)</span>}</span>
              <span className="flex items-center gap-2 tabular-nums">{l.used.toLocaleString()} / {l.limit === null ? "unlimited" : l.limit.toLocaleString()}<Badge tone={WARN_TONE[l.warning]}>{l.warning.replace("_", " ")}</Badge></span>
            </li>
          ))}
        </ul>
        <p className="mt-3 text-xs text-slate-500">{u.entitlements.features.length} features enabled{u.entitlements.granted_by_override.length ? ` · granted by override: ${u.entitlements.granted_by_override.join(", ")}` : ""}{u.entitlements.removed_by_override.length ? ` · removed by override: ${u.entitlements.removed_by_override.join(", ")}` : ""}</p>
      </Card>
    </div>
  );
}

function TenantUsageSection({ tenantId }: { tenantId: string }) {
  const { can } = useAuth();
  const [page, setPage] = useState(1);
  const usage = useQuery({ queryKey: ["platform-tenant-usage", tenantId], queryFn: () => tenantAdminApi.usage(tenantId) });
  const history = useQuery({ queryKey: ["platform-tenant-history", tenantId, page], queryFn: () => tenantAdminApi.history(tenantId, page), enabled: can(Perm.PLATFORM_AUDIT_READ) });
  return (
    <div className="mt-6 space-y-6">
      {usage.isLoading ? <LoadingState /> : usage.error || !usage.data ? <ErrorState error={usage.error} onRetry={() => usage.refetch()} /> : <UsageCards u={usage.data} />}
      {can(Perm.PLATFORM_AUDIT_READ) && (
        <Card title="Administrative history">
          {history.isLoading ? <LoadingState /> : history.error ? <ErrorState error={history.error} /> : !history.data?.items.length ? (
            <EmptyState title="No platform actions recorded for this company" />
          ) : (
            <>
              <ul className="divide-y divide-slate-100 text-sm">
                {history.data.items.map((h) => (
                  <li key={h.id} className="flex flex-wrap justify-between gap-2 py-2">
                    <span>{h.action}{typeof h.metadata?.reason === "string" && <span className="block text-xs text-slate-500">Reason: {h.metadata.reason}</span>}</span>
                    <span className="text-xs text-slate-500">{h.actor_email ?? "system"} · {formatDateTime(h.created_at)}</span>
                  </li>
                ))}
              </ul>
              <Pagination page={history.data.page} pages={history.data.pages} pageSize={history.data.page_size} total={history.data.total} onPageChange={setPage} />
            </>
          )}
        </Card>
      )}
    </div>
  );
}

export function PlatformAuditPage() {
  const [page, setPage] = useState(1);
  const logs = usePlatformAudit({ page, page_size: PAGE_SIZE });
  return (
    <>
      <PageHeader title="Platform audit log" description="Actions taken in the platform console. Companies' own audit trails are separate." />
      <Card className="overflow-hidden [&>div]:p-0">
        {logs.isLoading ? (
          <LoadingState />
        ) : logs.error ? (
          <div className="p-4">
            <ErrorState error={logs.error} onRetry={() => logs.refetch()} />
          </div>
        ) : !logs.data?.items.length ? (
          <EmptyState title="No platform events yet" />
        ) : (
          <>
            <div className="overflow-x-auto">
              <table className="min-w-full divide-y divide-slate-200 text-sm">
                <thead className="bg-slate-50">
                  <tr>
                    <th scope="col" className={header}>When</th>
                    <th scope="col" className={header}>Who</th>
                    <th scope="col" className={header}>Action</th>
                    <th scope="col" className={clsx(header, "hidden lg:table-cell")}>Details</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 bg-white align-top">
                  {logs.data.items.map((log) => (
                    <tr key={log.id}>
                      <td className="px-4 py-3 whitespace-nowrap text-slate-600">{formatDateTime(log.created_at)}</td>
                      <td className="px-4 py-3">{log.actor_email ?? "System"}</td>
                      <td className="px-4 py-3 font-mono text-xs">{log.action}</td>
                      <td className="hidden px-4 py-3 font-mono text-xs break-all text-slate-500 lg:table-cell">
                        {log.metadata ? JSON.stringify(log.metadata) : "—"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pagination page={page} pages={logs.data.pages} total={logs.data.total} pageSize={PAGE_SIZE} onPageChange={setPage} />
          </>
        )}
      </Card>
    </>
  );
}
