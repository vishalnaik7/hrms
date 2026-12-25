import clsx from "clsx";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download } from "lucide-react";
import { useState } from "react";

import { downloadFile } from "@/api/client";
import { AUDIT_CATEGORIES, auditTrailApi } from "@/api/phase15";

import { Pagination } from "@/components/Pagination";
import { toast } from "@/components/feedback";
import { Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select } from "@/components/ui";
import { useAuditLogs } from "@/features/admin/hooks";
import { useAuth } from "@/features/auth/AuthProvider";
import { useDebouncedValue } from "@/hooks/useDebouncedValue";
import type { AuditLogEntry } from "@/types/api";
import { VerifyResult } from "@/features/operations/VerifyResult";
import { dayStartIso, formatDateTime, formatNumber } from "@/utils/format";
import { Perm } from "@/utils/permissions";

const PAGE_SIZE = 25;
const header = "px-4 py-3 text-left text-xs font-semibold tracking-wide text-slate-600 uppercase";

const RESOURCE_TYPES = ["employee", "user", "role", "company", "department", "location", "team", "designation", "user_import", "tenant"];

function ChangeSummary({ changes }: { changes: AuditLogEntry["metadata"] }) {
  if (!changes) return <span className="text-slate-400">—</span>;
  const entries = Object.entries(changes);
  return (
    <details>
      <summary className="cursor-pointer text-brand-700">
        {entries.length} field{entries.length === 1 ? "" : "s"}
      </summary>
      <dl className="mt-2 space-y-1 text-xs">
        {entries.map(([field, value]) => (
          <div key={field}>
            <dt className="font-medium text-slate-700">{field}</dt>
            <dd className="font-mono break-all text-slate-500">{describe(value)}</dd>
          </div>
        ))}
      </dl>
    </details>
  );
}

function describe(value: unknown): string {
  if (value && typeof value === "object") {
    const v = value as { from?: unknown; to?: unknown; redacted?: boolean };
    if (v.redacted) return "changed (value hidden)";
    if ("from" in v || "to" in v) return `${JSON.stringify(v.from ?? null)} → ${JSON.stringify(v.to ?? null)}`;
  }
  return JSON.stringify(value);
}

function IntegrityCard() {
  const { can } = useAuth();
  const qc = useQueryClient();
  const settings = useQuery({ queryKey: ["audit-settings"], queryFn: auditTrailApi.settings });
  const [days, setDays] = useState<string | null>(null);
  const verify = useMutation({ mutationFn: auditTrailApi.verify, onError: (e: Error) => toast(e.message, "error") });
  const save = useMutation({
    mutationFn: (v: number | null) => auditTrailApi.setRetention(v),
    onSuccess: (r) => {
      qc.setQueryData(["audit-settings"], r);
      setDays(null);
      toast("Retention saved");
    },
    onError: (e: Error) => toast(e.message, "error"),
  });
  const manage = can(Perm.AUDIT_MANAGE);
  if (settings.isLoading) return <LoadingState />;
  if (!settings.data) return <ErrorState error={settings.error} onRetry={() => settings.refetch()} />;
  const s = settings.data;
  const value = days ?? (s.retention_days ? String(s.retention_days) : "");
  return (
    <Card
      title="Retention and integrity"
      actions={manage && <Button variant="secondary" onClick={() => verify.mutate()} loading={verify.isPending}>Verify integrity</Button>}
    >
      <p className="text-sm text-slate-600">
        Entries cannot be edited or deleted by the application. Every hour they are sealed in a hash chain; verification recomputes it and reports any
        change.{" "}
        {s.retention_days
          ? `Sealed entries older than ${formatNumber(s.retention_days)} days are removed.`
          : "Everything is kept (no retention period)."}
        {s.last_purge && ` Last removal: ${formatNumber(s.last_purge.rows)} entries on ${formatDateTime(s.last_purge.at)}.`}
      </p>
      {manage && (
        <div className="mt-3 flex flex-wrap items-end gap-3">
          <Field label="Keep entries for (days)" htmlFor="audit-retention" hint={`${s.minimum_days}–${s.maximum_days}; empty keeps everything`}>
            <Input id="audit-retention" type="number" min={s.minimum_days} max={s.maximum_days} value={value} onChange={(e) => setDays(e.target.value)} />
          </Field>
          <Button onClick={() => save.mutate(value ? Number(value) : null)} loading={save.isPending} disabled={days === null}>
            Save retention
          </Button>
        </div>
      )}
      {verify.data && <div className="mt-4"><VerifyResult r={verify.data} /></div>}
    </Card>
  );
}

export function AuditLogPage() {
  const { user, can } = useAuth();
  const [entityType, setEntityType] = useState("");
  const [category, setCategory] = useState("");
  const [search, setSearch] = useState("");
  const [action, setAction] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [page, setPage] = useState(1);
  const debouncedAction = useDebouncedValue(action.trim(), 300);
  const debouncedSearch = useDebouncedValue(search.trim(), 300);

  const filters = {
    resource_type: entityType || undefined,
    action: debouncedAction || undefined,
    category: category || undefined,
    q: debouncedSearch || undefined,
    created_from: from ? dayStartIso(from) : undefined,
    // Inclusive of the whole "to" day.
    created_to: to ? dayStartIso(to, 1) : undefined,
  };
  const logs = useAuditLogs({ ...filters, page, page_size: PAGE_SIZE });
  const exporting = useMutation({
    mutationFn: () => downloadFile(auditTrailApi.exportPath(filters), "audit-trail.csv"),
    onSuccess: () => toast("Export downloaded; the export itself is recorded in the audit log"),
    onError: (e: Error) => toast(e.message, "error"),
  });

  const onFilter = <T,>(setter: (v: T) => void) => (v: T) => {
    setter(v);
    setPage(1);
  };

  return (
    <>
      <PageHeader
        title="Audit log"
        description="Sign-ins, permission changes, payroll and approval decisions, workflow, integration and export activity. Passwords, tokens, salaries and identity numbers are masked before they are stored."
        actions={
          can(Perm.AUDIT_EXPORT) && (
            <Button variant="secondary" onClick={() => exporting.mutate()} loading={exporting.isPending}>
              <Download className="size-4" aria-hidden="true" /> Export CSV
            </Button>
          )
        }
      />
      <div className="mb-6"><IntegrityCard /></div>
      <Card className="overflow-hidden [&>div]:p-0">
        <div className="grid gap-3 border-b border-slate-100 p-4 sm:grid-cols-2 lg:grid-cols-3">
          <Field label="Category" htmlFor="audit-category">
            <Select id="audit-category" value={category} onChange={(e) => onFilter(setCategory)(e.target.value)}>
              <option value="">All</option>
              {AUDIT_CATEGORIES.map(([key, label]) => (
                <option key={key} value={key}>
                  {label}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Search" htmlFor="audit-search" hint="Action, record, IP address or the person's e-mail">
            <Input id="audit-search" type="search" value={search} maxLength={100} onChange={(e) => onFilter(setSearch)(e.target.value)} />
          </Field>
          <Field label="Record type" htmlFor="audit-entity">
            <Select id="audit-entity" value={entityType} onChange={(e) => onFilter(setEntityType)(e.target.value)}>
              <option value="">All</option>
              {RESOURCE_TYPES.map((t) => (
                <option key={t} value={t}>
                  {t}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Action" htmlFor="audit-action" hint="Exact action, e.g. user.role_changed">
            <Input id="audit-action" value={action} onChange={(e) => onFilter(setAction)(e.target.value)} />
          </Field>
          <Field label="From" htmlFor="audit-from">
            <Input id="audit-from" type="date" value={from} max={to || undefined} onChange={(e) => onFilter(setFrom)(e.target.value)} />
          </Field>
          <Field label="To" htmlFor="audit-to">
            <Input id="audit-to" type="date" value={to} min={from || undefined} onChange={(e) => onFilter(setTo)(e.target.value)} />
          </Field>
        </div>

        {logs.isLoading ? (
          <LoadingState />
        ) : logs.error ? (
          <div className="p-4">
            <ErrorState error={logs.error} onRetry={() => logs.refetch()} />
          </div>
        ) : !logs.data?.items.length ? (
          <EmptyState title="No audit entries" description="Nothing matches these filters." />
        ) : (
          <>
            <div className="overflow-x-auto">
              <table className={clsx("min-w-full divide-y divide-slate-200 text-sm", logs.isFetching && "opacity-60")} aria-busy={logs.isFetching}>
                <thead className="bg-slate-50">
                  <tr>
                    <th scope="col" className={header}>When</th>
                    <th scope="col" className={header}>Who</th>
                    <th scope="col" className={header}>Action</th>
                    <th scope="col" className={clsx(header, "hidden lg:table-cell")}>Record</th>
                    <th scope="col" className={header}>Changes</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 bg-white align-top">
                  {logs.data.items.map((log) => (
                    <tr key={log.id}>
                      <td className="px-4 py-3 whitespace-nowrap text-slate-600">
                        {formatDateTime(log.created_at, user?.tenant?.timezone)}
                      </td>
                      <td className="px-4 py-3">
                        <span className="text-slate-900">{log.actor_email ?? "System"}</span>
                        {log.ip_address && <p className="text-xs text-slate-400">{log.ip_address}</p>}
                      </td>
                      <td className="px-4 py-3 font-mono text-xs text-slate-700">{log.action}</td>
                      <td className="hidden px-4 py-3 lg:table-cell">
                        <span className="text-slate-700">{log.resource_type}</span>
                        {log.resource_id && <p className="font-mono text-xs break-all text-slate-400">{log.resource_id}</p>}
                      </td>
                      <td className="px-4 py-3">
                        <ChangeSummary changes={log.metadata} />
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
