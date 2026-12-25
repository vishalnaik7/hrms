import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, Play, Save, Trash2 } from "lucide-react";
import { useState } from "react";

import { leaveApi } from "@/api/time";
import { assetsApi, remindersApi, reportLibraryApi } from "@/api/strength";
import { Pagination } from "@/components/Pagination";
import { TableSkeleton, toast } from "@/components/feedback";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select } from "@/components/ui";
import { errorMessage, tableHeader } from "@/features/admin/components";
import { useAuth } from "@/features/auth/AuthProvider";
import { StatusPill, useOrgOptions } from "@/features/strength/shared";
import type { ReminderRule, ReportDefinition, ReportFilters, ReportFormat, ReportPreview, ReportRun, SavedReport } from "@/types/strength";
import { EMPLOYMENT_TYPE_LABELS, formatDate, formatDateTime } from "@/utils/format";
import { Perm } from "@/utils/permissions";

const PERIODS: Record<string, string> = {
  last_30_days: "Last 30 days",
  last_90_days: "Last 90 days",
  this_month: "This month",
  last_month: "Last month",
  this_quarter: "This quarter",
  last_quarter: "Last quarter",
  this_year: "This year",
  last_year: "Last year",
  custom: "Custom dates",
};
const RUN_STATUS = {
  queued: { label: "Queued", tone: "amber" as const },
  running: { label: "Running", tone: "amber" as const },
  succeeded: { label: "Ready", tone: "green" as const },
  failed: { label: "Failed", tone: "red" as const },
  expired: { label: "Expired", tone: "gray" as const },
};
const SCHEDULES = { none: "Not scheduled", daily: "Daily", weekly: "Weekly (Mondays)", monthly: "Monthly (1st)" };

function FilterForm({ def, filters, setFilters }: { def: ReportDefinition; filters: ReportFilters; setFilters: (f: ReportFilters) => void }) {
  const { departments, locations } = useOrgOptions();
  const needsLeave = def.filters.some((f) => f.kind === "leave_type");
  const needsCats = def.filters.some((f) => f.kind === "asset_category");
  const leaveTypes = useQuery({ queryKey: ["leave", "types"], queryFn: () => leaveApi.types(), enabled: needsLeave });
  const cats = useQuery({ queryKey: ["assets", "categories"], queryFn: assetsApi.categories, enabled: needsCats });
  const set = (k: keyof ReportFilters, v: string) => setFilters({ ...filters, [k]: v || null });
  return (
    <div className="grid gap-3 sm:grid-cols-3">
      {def.filters.map((f) => {
        const id = `rf-${f.name}`;
        if (f.kind === "period")
          return (
            <Field key={f.name} label="Period" htmlFor={id}>
              <Select id={id} value={filters.period ?? ""} onChange={(e) => set("period", e.target.value)}>
                <option value="">Default</option>
                {Object.entries(PERIODS).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
              </Select>
            </Field>
          );
        const options: [string, string][] =
          f.kind === "department" ? departments.map((d) => [d.id, d.name])
          : f.kind === "location" ? locations.map((l) => [l.id, l.name])
          : f.kind === "employment_type" ? Object.entries(EMPLOYMENT_TYPE_LABELS)
          : f.kind === "status" ? (f.options ?? []).map((o) => [o, o.replaceAll("_", " ")])
          : f.kind === "leave_type" ? (leaveTypes.data ?? []).map((t) => [t.id, t.name])
          : (cats.data ?? []).map((c) => [c.id, c.name]);
        return (
          <Field key={f.name} label={f.label} htmlFor={id}>
            <Select id={id} value={(filters[f.name as keyof ReportFilters] as string) ?? ""} onChange={(e) => set(f.name as keyof ReportFilters, e.target.value)}>
              <option value="">All</option>
              {options.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </Select>
          </Field>
        );
      })}
      {filters.period === "custom" && (
        <>
          <Field label="From" htmlFor="rf-start"><Input id="rf-start" type="date" value={filters.start ?? ""} onChange={(e) => set("start", e.target.value)} /></Field>
          <Field label="To" htmlFor="rf-end"><Input id="rf-end" type="date" value={filters.end ?? ""} onChange={(e) => set("end", e.target.value)} /></Field>
        </>
      )}
    </div>
  );
}

function PreviewTable({ preview }: { preview: ReportPreview }) {
  return (
    <div className="overflow-x-auto">
      {preview.start && <p className="px-4 pt-3 text-xs text-slate-500">{formatDate(preview.start)} – {formatDate(preview.end)}</p>}
      <table className="min-w-full divide-y divide-slate-200 text-sm">
        <thead className="bg-slate-50"><tr>{preview.columns.map((c) => <th key={c} scope="col" className={tableHeader}>{c}</th>)}</tr></thead>
        <tbody className="divide-y divide-slate-100 bg-white">
          {preview.rows.map((r, i) => <tr key={i}>{r.map((v, j) => <td key={j} className="px-4 py-2 whitespace-nowrap">{v}</td>)}</tr>)}
        </tbody>
      </table>
      {!preview.rows.length && <p className="p-4 text-sm text-slate-500">No rows for these filters.</p>}
      {preview.truncated && <p className="px-4 py-3 text-xs text-slate-500">Showing the first 50 rows. Export for everything.</p>}
    </div>
  );
}

export function ReportLibraryPage() {
  const qc = useQueryClient();
  const { can } = useAuth();
  const defs = useQuery({ queryKey: ["report-library", "definitions"], queryFn: reportLibraryApi.definitions });
  const saved = useQuery({ queryKey: ["report-library", "saved"], queryFn: reportLibraryApi.saved });
  const [runsPage, setRunsPage] = useState(1);
  const runs = useQuery({
    queryKey: ["report-library", "runs", runsPage],
    queryFn: () => reportLibraryApi.runs(runsPage),
    refetchInterval: (q) => (q.state.data?.items.some((r) => r.status === "queued" || r.status === "running") ? 3000 : false),
  });
  const [key, setKey] = useState("");
  const [filters, setFilters] = useState<ReportFilters>({});
  const [name, setName] = useState("");
  const [schedule, setSchedule] = useState<SavedReport["schedule"]>("none");
  const [editingId, setEditingId] = useState<string | undefined>();
  const def = defs.data?.find((d) => d.key === key);
  const clean = () => Object.fromEntries(Object.entries(filters).filter(([, v]) => v)) as ReportFilters;
  const preview = useMutation({ mutationFn: () => reportLibraryApi.preview(key, clean()), onError: (e) => toast(errorMessage(e, "Preview failed"), "error") });
  const refreshRuns = () => qc.invalidateQueries({ queryKey: ["report-library", "runs"] });
  const [format, setFormat] = useState<ReportFormat>("csv");
  const run = useMutation({
    mutationFn: () => reportLibraryApi.run(key, clean(), format),
    onSuccess: () => (refreshRuns(), toast("Export queued. You will be notified when it is ready.")),
    onError: (e) => toast(errorMessage(e, "Export failed"), "error"),
  });
  const save = useMutation({
    mutationFn: () => reportLibraryApi.save({ name: name.trim(), report_key: key, filters: clean(), schedule }, editingId),
    onSuccess: () => (qc.invalidateQueries({ queryKey: ["report-library", "saved"] }), toast("Report saved."), setEditingId(undefined)),
    onError: (e) => toast(errorMessage(e, "The report could not be saved"), "error"),
  });
  const removeSaved = useMutation({ mutationFn: reportLibraryApi.removeSaved, onSuccess: () => qc.invalidateQueries({ queryKey: ["report-library", "saved"] }) });
  const runSaved = useMutation({ mutationFn: reportLibraryApi.runSaved, onSuccess: () => (refreshRuns(), toast("Export queued.")), onError: (e) => toast(errorMessage(e, "Export failed"), "error") });
  const load = (s: SavedReport) => {
    setKey(s.report_key);
    setFilters(s.filters);
    setName(s.name);
    setSchedule(s.schedule);
    setEditingId(s.id);
    preview.reset();
  };
  const exporter = can(Perm.REPORTS_EXPORT);
  return (
    <>
      <PageHeader title="Report library" description="Approved reports with filters. Data follows your permissions when you preview, export or download — including scheduled runs." />
      {defs.isLoading ? <LoadingState /> : defs.error ? <ErrorState error={defs.error} /> : (
        <div className="grid gap-6 lg:grid-cols-3">
          <div className="space-y-6 lg:col-span-2">
            <Card title="Build a report">
              <div className="space-y-4">
                <Field label="Report" htmlFor="rl-key">
                  <Select id="rl-key" value={key} onChange={(e) => (setKey(e.target.value), setFilters({}), setEditingId(undefined), preview.reset())}>
                    <option value="">Choose a report…</option>
                    {defs.data!.map((d) => <option key={d.key} value={d.key} disabled={!d.available}>{d.title}{!d.available ? (d.reason === "not_in_plan" ? " (not in plan)" : " (no access)") : ""}</option>)}
                  </Select>
                </Field>
                {def && (
                  <>
                    <p className="text-sm text-slate-600">{def.description}</p>
                    <FilterForm def={def} filters={filters} setFilters={setFilters} />
                    <div className="flex flex-wrap gap-2">
                      <Button variant="secondary" loading={preview.isPending} onClick={() => preview.mutate()}>Preview</Button>
                      {exporter && (
                        <>
                          <Select aria-label="Export format" value={format} onChange={(e) => setFormat(e.target.value as ReportFormat)} className="w-auto">
                            <option value="csv">CSV</option>
                            <option value="xlsx">Excel</option>
                            <option value="pdf">PDF (up to 2,000 rows)</option>
                          </Select>
                          <Button loading={run.isPending} onClick={() => run.mutate()}><Download className="size-4" aria-hidden="true" /> Export</Button>
                        </>
                      )}
                    </div>
                    {exporter && (
                      <div className="grid gap-3 border-t border-slate-100 pt-4 sm:grid-cols-[1fr_12rem_auto] sm:items-end">
                        <Field label="Save as" htmlFor="rl-name"><Input id="rl-name" maxLength={120} value={name} onChange={(e) => setName(e.target.value)} /></Field>
                        <Field label="Schedule" htmlFor="rl-sched">
                          <Select id="rl-sched" value={schedule} onChange={(e) => setSchedule(e.target.value as SavedReport["schedule"])}>
                            {Object.entries(SCHEDULES).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                          </Select>
                        </Field>
                        <Button variant="secondary" disabled={name.trim().length < 2} loading={save.isPending} onClick={() => save.mutate()}><Save className="size-4" aria-hidden="true" /> {editingId ? "Update" : "Save"}</Button>
                      </div>
                    )}
                  </>
                )}
              </div>
            </Card>
            {preview.data && <Card title="Preview" className="overflow-hidden [&>div]:p-0"><PreviewTable preview={preview.data} /></Card>}
            <Card title="My exports" className="overflow-hidden [&>div]:p-0">
              {runs.isLoading ? <TableSkeleton /> : !runs.data?.items.length ? <EmptyState title="No exports yet" /> : (
                <>
                  <div className="overflow-x-auto">
                    <table className="min-w-full divide-y divide-slate-200 text-sm">
                      <thead className="bg-slate-50"><tr><th scope="col" className={tableHeader}>Report</th><th scope="col" className={tableHeader}>Status</th><th scope="col" className={tableHeader}>Requested</th><th scope="col" className={tableHeader}><span className="sr-only">Download</span></th></tr></thead>
                      <tbody className="divide-y divide-slate-100 bg-white">
                        {runs.data.items.map((r: ReportRun) => (
                          <tr key={r.id}>
                            <td className="px-4 py-3">{r.saved_report_name ?? r.report_title}<p className="text-xs text-slate-500">{r.trigger === "schedule" ? "Scheduled" : "Manual"}{r.row_count != null && ` · ${r.row_count} rows`}</p>{r.error && <p className="text-xs text-danger">{r.error}</p>}</td>
                            <td className="px-4 py-3"><StatusPill status={r.status} map={RUN_STATUS} /></td>
                            <td className="px-4 py-3 text-xs text-slate-500">{formatDateTime(r.created_at)}</td>
                            <td className="px-4 py-3 text-right">{r.downloadable && <Button variant="ghost" onClick={() => reportLibraryApi.download(r).catch((e) => toast(errorMessage(e, "Download failed"), "error"))}>Download</Button>}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  <Pagination page={runsPage} pages={runs.data.pages} total={runs.data.total} pageSize={25} onPageChange={setRunsPage} />
                </>
              )}
            </Card>
          </div>
          <Card title="Saved reports">
            {!saved.data?.length ? <p className="text-sm text-slate-500">None yet.</p> : (
              <ul className="divide-y divide-slate-100">
                {saved.data.map((s) => (
                  <li key={s.id} className="py-3 text-sm">
                    <button type="button" className="font-medium text-brand-700 hover:underline" onClick={() => load(s)}>{s.name}</button>
                    <p className="text-xs text-slate-500">{s.report_title} · {SCHEDULES[s.schedule]}{s.next_run_at && ` · next ${formatDateTime(s.next_run_at)}`}</p>
                    <div className="mt-1 flex gap-1">
                      {exporter && <Button variant="ghost" aria-label={`Run ${s.name}`} onClick={() => runSaved.mutate(s.id)}><Play className="size-4" aria-hidden="true" /></Button>}
                      <Button variant="ghost" aria-label={`Delete ${s.name}`} onClick={() => removeSaved.mutate(s.id)}><Trash2 className="size-4" aria-hidden="true" /></Button>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </div>
      )}
    </>
  );
}

// --- Reminder rules ---------------------------------------------------------------------

const RULE_TITLES: Record<string, string> = {
  onboarding_task_due: "Onboarding and offboarding tasks",
  pending_approvals: "Pending approvals",
  document_expiry: "Expiring documents",
  asset_return_due: "Asset returns",
  survey_due: "Unanswered surveys",
  travel_upcoming: "Upcoming trips",
};

function RuleCard({ rule }: { rule: ReminderRule }) {
  const qc = useQueryClient();
  const [enabled, setEnabled] = useState(rule.enabled);
  const [days, setDays] = useState(rule.days_before);
  const [repeat, setRepeat] = useState(rule.repeat_every_days ?? 0);
  const [max, setMax] = useState(rule.max_reminders);
  const save = useMutation({
    mutationFn: () => remindersApi.save(rule.kind, { enabled, days_before: days, repeat_every_days: repeat || null, max_reminders: repeat ? max : 1 }),
    onSuccess: () => (qc.invalidateQueries({ queryKey: ["reminder-rules"] }), toast("Reminder saved.")),
    onError: (e) => toast(errorMessage(e, "The rule could not be saved"), "error"),
  });
  const approvals = rule.kind === "pending_approvals";
  return (
    <Card title={RULE_TITLES[rule.kind] ?? rule.kind} actions={rule.enabled ? <Badge tone="green">On</Badge> : <Badge>Off</Badge>}>
      <p className="text-sm text-slate-600">{rule.description}</p>
      <div className="mt-4 grid gap-3 sm:grid-cols-3">
        <Field label={approvals ? "After waiting (days)" : "Days before due"} htmlFor={`${rule.kind}-days`}><Input id={`${rule.kind}-days`} type="number" min={0} max={60} value={days} onChange={(e) => setDays(Number(e.target.value))} /></Field>
        <Field label="Repeat every (days)" htmlFor={`${rule.kind}-rep`} hint="0 = once"><Input id={`${rule.kind}-rep`} type="number" min={0} max={30} value={repeat} onChange={(e) => setRepeat(Number(e.target.value))} /></Field>
        <Field label="At most" htmlFor={`${rule.kind}-max`}><Input id={`${rule.kind}-max`} type="number" min={1} max={10} value={max} disabled={!repeat} onChange={(e) => setMax(Number(e.target.value))} /></Field>
      </div>
      <div className="mt-4 flex items-center justify-between gap-3">
        <label className="flex items-center gap-2 text-sm text-slate-700"><input type="checkbox" className="size-4 rounded border-slate-300" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} /> Send these reminders</label>
        <Button variant="secondary" loading={save.isPending} onClick={() => save.mutate()}>Save</Button>
      </div>
      {rule.last_run_on && <p className="mt-2 text-xs text-slate-500">Last evaluated {formatDate(rule.last_run_on)}</p>}
    </Card>
  );
}

export function RemindersPage() {
  const rules = useQuery({ queryKey: ["reminder-rules"], queryFn: remindersApi.list });
  return (
    <>
      <PageHeader title="Reminders" description="Automatic in-app (and, where people chose it, e-mail) reminders. Each reminder is sent once per scheduled day; e-mail subjects never contain names or details." />
      <Alert tone="green">Reminders respect each person's notification preferences. Delivery by e-mail is retried on failure and recorded as reported by the mail server.</Alert>
      {rules.isLoading ? <LoadingState /> : rules.error ? <ErrorState error={rules.error} /> : (
        <div className="mt-6 grid gap-6 lg:grid-cols-2">{rules.data!.map((r) => <RuleCard key={r.kind} rule={r} />)}</div>
      )}
    </>
  );
}
