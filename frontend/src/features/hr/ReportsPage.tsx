import { Download } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";

import { reportsApi } from "@/api/hr";
import { Pagination } from "@/components/Pagination";
import { TableSkeleton, Tabs, toast } from "@/components/feedback";
import { Badge, Button, Card, EmptyState, ErrorState, Field, Input, PageHeader, StatTile } from "@/components/ui";
import { errorMessage, tableHeader } from "@/features/admin/components";
import { useAuth } from "@/features/auth/AuthProvider";
import { CHECKLIST_STATUS } from "@/features/hr/ChecklistPages";
import { useChecklistReport, useDocumentReport, useGroupReport, useHeadcount } from "@/features/hr/hooks";
import type { ChecklistKind } from "@/types/api";
import { EMPLOYMENT_TYPE_LABELS, formatDate, STATUS_LABELS } from "@/utils/format";
import { Perm } from "@/utils/permissions";

function ExportButton({ name, query }: { name: string; query?: Record<string, string | undefined> }) {
  const { can } = useAuth();
  const [busy, setBusy] = useState(false);
  if (!can(Perm.REPORTS_EXPORT)) return null;
  return (
    <Button
      variant="secondary"
      loading={busy}
      onClick={async () => {
        setBusy(true);
        try {
          await reportsApi.exportCsv(name, query ?? {});
        } catch (e) {
          toast(errorMessage(e, "The export failed"), "error");
        } finally {
          setBusy(false);
        }
      }}
    >
      <Download className="size-4" aria-hidden="true" /> Export CSV
    </Button>
  );
}

function Buckets({ title, items, labels }: { title: string; items: { label: string; count: number }[]; labels?: Record<string, string> }) {
  const total = items.reduce((s, i) => s + i.count, 0) || 1;
  return (
    <Card title={title}>
      {!items.length ? (
        <p className="text-sm text-slate-500">No data.</p>
      ) : (
        <ul className="space-y-2.5 text-sm">
          {items.map((i) => (
            <li key={i.label}>
              <div className="flex justify-between">
                <span className="text-slate-700">{labels?.[i.label] ?? i.label}</span>
                <span className="font-medium text-slate-900 tabular-nums">{i.count}</span>
              </div>
              <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-slate-100" aria-hidden="true">
                <div className="h-full rounded-full bg-brand-500" style={{ width: `${(i.count / total) * 100}%` }} />
              </div>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

function HeadcountTab() {
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const report = useHeadcount({ date_from: from || undefined, date_to: to || undefined });
  if (report.isLoading) return <TableSkeleton />;
  if (report.error || !report.data) return <ErrorState error={report.error} onRetry={() => report.refetch()} />;
  const r = report.data;
  const status = Object.fromEntries(r.by_status.map((b) => [b.label, b.count]));
  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end gap-3">
        <Field label="From" htmlFor="hc-from">
          <Input id="hc-from" type="date" value={from} onChange={(e) => setFrom(e.target.value)} />
        </Field>
        <Field label="To" htmlFor="hc-to">
          <Input id="hc-to" type="date" value={to} onChange={(e) => setTo(e.target.value)} />
        </Field>
        <p className="pb-2 text-xs text-slate-500">The period applies to joiners and leavers.</p>
      </div>
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatTile label="Employees" value={r.total} hint="Not archived" />
        <StatTile label="Active" value={status.active ?? 0} />
        <StatTile label="Joined in period" value={r.joined_in_period} />
        <StatTile label="Left in period" value={r.exited_in_period} hint="Finalised offboarding" />
      </div>
      <div className="grid gap-6 lg:grid-cols-3">
        <Buckets title="By employment status" items={r.by_status} labels={STATUS_LABELS} />
        <Buckets title="By employment type" items={r.by_employment_type} labels={EMPLOYMENT_TYPE_LABELS} />
        <Buckets title="User accounts" items={r.accounts} labels={{ active: "Active", invited: "Invited", deactivated: "Deactivated" }} />
      </div>
    </div>
  );
}

function GroupTab({ by }: { by: "departments" | "locations" }) {
  const [page, setPage] = useState(1);
  const report = useGroupReport(by, page);
  return (
    <Card title={by === "departments" ? "Employees by department" : "Employees by location"} actions={<ExportButton name={by} />} className="overflow-hidden [&>div]:p-0">
      {report.isLoading ? (
        <TableSkeleton />
      ) : report.error || !report.data ? (
        <div className="p-4">
          <ErrorState error={report.error} onRetry={() => report.refetch()} />
        </div>
      ) : !report.data.items.length ? (
        <EmptyState title="No employees yet" />
      ) : (
        <>
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 text-sm">
              <thead className="bg-slate-50">
                <tr>
                  <th scope="col" className={tableHeader}>{by === "departments" ? "Department" : "Location"}</th>
                  {["Employees", "Active", "Probation", "On notice"].map((h) => (
                    <th key={h} scope="col" className={`${tableHeader} text-right`}>{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 bg-white">
                {report.data.items.map((r) => (
                  <tr key={r.id ?? "none"}>
                    <td className="px-4 py-2.5 text-slate-900">{r.name}</td>
                    {[r.employees, r.active, r.probation, r.on_notice].map((v, i) => (
                      <td key={i} className="px-4 py-2.5 text-right tabular-nums">{v}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pagination page={page} pages={report.data.pages} total={report.data.total} pageSize={25} onPageChange={setPage} />
        </>
      )}
    </Card>
  );
}

function ChecklistTab({ kind }: { kind: ChecklistKind }) {
  const [page, setPage] = useState(1);
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const query = { date_from: from || undefined, date_to: to || undefined };
  const report = useChecklistReport(kind, { ...query, page });
  if (report.isLoading) return <TableSkeleton />;
  if (report.error || !report.data) return <ErrorState error={report.error} onRetry={() => report.refetch()} />;
  const r = report.data;
  return (
    <div className="space-y-6">
      <div className="grid gap-4 sm:grid-cols-3">
        <StatTile label="Open" value={r.open_records} />
        <StatTile label="Overdue tasks" value={r.overdue_tasks} hint="Past due in the company time zone" />
        <StatTile label="Completed" value={r.by_status.find((b) => b.label === "completed")?.count ?? 0} />
      </div>
      <Card
        title={kind === "onboarding" ? "Onboarding progress" : "Offboarding progress"}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Input aria-label="From date" type="date" className="w-auto" value={from} onChange={(e) => { setFrom(e.target.value); setPage(1); }} />
            <Input aria-label="To date" type="date" className="w-auto" value={to} onChange={(e) => { setTo(e.target.value); setPage(1); }} />
            <ExportButton name={kind} query={query} />
          </div>
        }
        className="overflow-hidden [&>div]:p-0"
      >
        {!r.rows.length ? (
          <EmptyState title="No records in this period" />
        ) : (
          <>
            <div className="overflow-x-auto">
              <table className="min-w-full divide-y divide-slate-200 text-sm">
                <thead className="bg-slate-50">
                  <tr>
                    <th scope="col" className={tableHeader}>Employee</th>
                    <th scope="col" className={tableHeader}>{kind === "onboarding" ? "Start" : "Exit"}</th>
                    <th scope="col" className={tableHeader}>Status</th>
                    <th scope="col" className={`${tableHeader} text-right`}>Done</th>
                    <th scope="col" className={`${tableHeader} text-right`}>Overdue</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 bg-white">
                  {r.rows.map((row) => (
                    <tr key={row.record_id}>
                      <td className="px-4 py-2.5">
                        <Link to={`/${kind}/${row.record_id}`} className="font-medium text-slate-900 hover:text-brand-800">
                          {row.employee}
                        </Link>
                        <p className="text-xs text-slate-500">{row.employee_code}{row.department && ` · ${row.department}`}</p>
                      </td>
                      <td className="px-4 py-2.5 text-slate-600">{formatDate(row.date)}</td>
                      <td className="px-4 py-2.5">
                        <Badge tone={CHECKLIST_STATUS[row.status].tone}>{CHECKLIST_STATUS[row.status].label}</Badge>
                      </td>
                      <td className="px-4 py-2.5 text-right tabular-nums">{row.tasks_completed}/{row.tasks_total}</td>
                      <td className={`px-4 py-2.5 text-right tabular-nums ${row.tasks_overdue ? "font-medium text-warning" : ""}`}>{row.tasks_overdue}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pagination page={page} pages={r.pages} total={r.total_rows} pageSize={25} onPageChange={setPage} />
          </>
        )}
      </Card>
    </div>
  );
}

function DocumentsTab() {
  const [page, setPage] = useState(1);
  const report = useDocumentReport(page);
  if (report.isLoading) return <TableSkeleton />;
  if (report.error || !report.data) return <ErrorState error={report.error} onRetry={() => report.refetch()} />;
  const r = report.data;
  if (!r.required_categories.length)
    return <EmptyState title="No required document categories" description="Mark categories as required to track completion." />;
  return (
    <div className="space-y-6">
      <div className="grid gap-4 sm:grid-cols-3">
        <StatTile label="Employees" value={r.employees} />
        <StatTile label="With every required document" value={r.complete_employees} />
        <StatTile label="Missing at least one" value={r.total_rows} />
      </div>
      <Card title="Required categories">
        <ul className="space-y-2 text-sm">
          {r.required_categories.map((c) => (
            <li key={c.category} className="flex justify-between">
              <span>{c.category}</span>
              <span className="tabular-nums text-slate-600">
                {c.employees_with} with · {c.employees_missing} missing
              </span>
            </li>
          ))}
        </ul>
      </Card>
      <Card title="Employees missing documents" actions={<ExportButton name="documents" />} className="overflow-hidden [&>div]:p-0">
        {!r.rows.length ? (
          <EmptyState title="Everyone has the required documents" />
        ) : (
          <>
            <ul className="divide-y divide-slate-100 text-sm">
              {r.rows.map((row) => (
                <li key={row.employee_id} className="flex flex-wrap justify-between gap-2 px-5 py-2.5">
                  <Link to={`/employees/${row.employee_id}?tab=documents`} className="font-medium text-slate-900 hover:text-brand-800">
                    {row.employee} <span className="text-xs font-normal text-slate-500">{row.employee_code}</span>
                  </Link>
                  <span className="text-slate-600">Missing: {row.missing.join(", ")}</span>
                </li>
              ))}
            </ul>
            <Pagination page={page} pages={r.pages} total={r.total_rows} pageSize={25} onPageChange={setPage} />
          </>
        )}
      </Card>
    </div>
  );
}

const TABS = [
  { id: "headcount", label: "Headcount" },
  { id: "departments", label: "Departments" },
  { id: "locations", label: "Locations" },
  { id: "onboarding", label: "Onboarding" },
  { id: "offboarding", label: "Offboarding" },
  { id: "documents", label: "Documents" },
];

export function ReportsPage() {
  const [tab, setTab] = useState("headcount");
  return (
    <>
      <PageHeader title="Reports" description="Figures are calculated from live records. Exports contain only what each report needs." />
      <Tabs label="Reports" tabs={TABS} active={tab} onChange={setTab} />
      <div role="tabpanel" id={`panel-${tab}`} aria-labelledby={`tab-${tab}`}>
        {tab === "headcount" && <HeadcountTab />}
        {tab === "departments" && <GroupTab by="departments" />}
        {tab === "locations" && <GroupTab by="locations" />}
        {(tab === "onboarding" || tab === "offboarding") && <ChecklistTab key={tab} kind={tab} />}
        {tab === "documents" && <DocumentsTab />}
      </div>
    </>
  );
}
