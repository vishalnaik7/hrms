import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";

import { downloadFile } from "@/api/client";
import {
  aiOpsApi,
  companyNotificationsApi,
  operationsApi,
  type CategorySetting,
  type OperationsOverview,
  type OpsFilters,
} from "@/api/phase15";
import { toast } from "@/components/feedback";
import { Alert, Badge, Button, Card, ErrorState, Field, Input, LoadingState, PageHeader, Select, StatTile, Textarea } from "@/components/ui";
import { useAuth } from "@/features/auth/AuthProvider";
import { BarChartCard } from "@/features/dashboard/BarChartCard";
import { useOrgOptions } from "@/features/strength/shared";
import { formatDate, formatDateTime, formatNumber } from "@/utils/format";
import { Perm } from "@/utils/permissions";

const pct = (v: number | null) => (v === null ? "—" : `${v}%`);
const counts = (m: Record<string, number>) =>
  Object.entries(m)
    .map(([k, v]) => `${k.replaceAll("_", " ")}: ${formatNumber(v)}`)
    .join(" · ") || "None";

const JOB_LABELS: Record<string, string> = {
  report_runs: "Report runs",
  user_imports: "User imports",
  payroll_batches: "Payroll batch jobs",
  file_scans: "File malware scans",
  workflow_runs: "Workflow runs",
};

// --- Operations dashboard ------------------------------------------------------------------------

function OverviewBody({ data }: { data: OperationsOverview }) {
  const w = data.workflows;
  const a = data.approvals;
  return (
    <div className="space-y-6">
      <section aria-labelledby="ops-workflows" className="space-y-3">
        <h2 id="ops-workflows" className="text-base font-semibold text-slate-900">Workflows and approvals</h2>
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
          <StatTile label="Workflow runs" value={w.runs} hint={counts(w.by_status)} />
          <StatTile label="Run success rate" value={pct(w.success_rate)} hint="Of runs that finished" />
          <StatTile label="Pending approvals" value={a.pending} hint={a.oldest_pending_at ? `Oldest since ${formatDate(a.oldest_pending_at)}` : "None waiting"} />
          <StatTile label="Past their SLA" value={a.overdue} hint={`${formatNumber(a.escalated)} escalated · ${pct(a.decided_on_time_rate)} of ${formatNumber(a.decided)} decided on time`} />
        </div>
        {w.most_failing.length > 0 && (
          <Card title="Workflows with the most failed runs">
            <ul className="divide-y divide-slate-100 text-sm">
              {w.most_failing.map((f) => (
                <li key={f.workflow_id} className="flex justify-between py-2">
                  <Link to={`/workflows/${f.workflow_id}`} className="text-brand-700 hover:underline">{f.name}</Link>
                  <span className="tabular-nums text-slate-700">{formatNumber(f.failed)} failed</span>
                </li>
              ))}
            </ul>
          </Card>
        )}
      </section>

      <section aria-labelledby="ops-delivery" className="space-y-3">
        <h2 id="ops-delivery" className="text-base font-semibold text-slate-900">Integrations, webhooks and notifications</h2>
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
          <StatTile label="Integration connections" value={data.integrations.connections} hint={`${counts(data.integrations.by_status)} · ${formatNumber(data.integrations.disabled)} disabled`} />
          <StatTile label="Webhook success rate" value={pct(data.webhooks.success_rate)} hint={`${formatNumber(data.webhooks.deliveries)} deliveries · ${counts(data.webhooks.by_status)}`} />
          <StatTile label="E-mail failure rate" value={pct(data.notifications.email_failure_rate)} hint={counts(data.notifications.email)} />
          <StatTile label="In-app notifications" value={data.notifications.in_app} hint={`Push: ${counts(data.notifications.push)}`} />
        </div>
      </section>

      <section aria-labelledby="ops-jobs" className="space-y-3">
        <h2 id="ops-jobs" className="text-base font-semibold text-slate-900">Background jobs and API</h2>
        <div className="grid gap-4 lg:grid-cols-2">
          <Card title={`Failed background jobs (${formatNumber(data.background_jobs.total_failed)})`}>
            <dl className="grid grid-cols-2 gap-2 text-sm">
              {Object.entries(data.background_jobs.failed).map(([k, v]) => (
                <div key={k}>
                  <dt className="text-xs text-slate-500">{JOB_LABELS[k] ?? k}</dt>
                  <dd className={v ? "font-semibold text-danger" : "text-slate-700"}>{formatNumber(v)}</dd>
                </div>
              ))}
            </dl>
          </Card>
          <Card title="API requests">
            <dl className="grid grid-cols-3 gap-2 text-sm">
              <div><dt className="text-xs text-slate-500">Requests</dt><dd className="tabular-nums">{formatNumber(data.api.requests)}</dd></div>
              <div><dt className="text-xs text-slate-500">Server errors</dt><dd className="tabular-nums">{formatNumber(data.api.server_errors)}</dd></div>
              <div><dt className="text-xs text-slate-500">Error rate</dt><dd>{pct(data.api.server_error_rate)}</dd></div>
            </dl>
            {data.api.collected_since === null && <p className="mt-2 text-xs text-slate-500">No API metrics recorded for your company yet.</p>}
          </Card>
        </div>
        {data.api.trend.length > 0 && (
          <BarChartCard
            title="API requests per day"
            orientation="vertical"
            valueLabel="Requests"
            exportName="api-requests"
            data={data.api.trend.map((t) => ({ label: formatDate(t.date), count: t.requests }))}
          />
        )}
        {data.api.slowest_routes.length > 0 && (
          <Card title="Slowest endpoints">
            <div className="overflow-x-auto">
              <table className="min-w-full text-sm">
                <thead>
                  <tr className="text-left text-xs text-slate-500">
                    <th scope="col" className="py-1 pr-3">Endpoint</th>
                    <th scope="col" className="py-1 pr-3">Requests</th>
                    <th scope="col" className="py-1 pr-3">Average</th>
                    <th scope="col" className="py-1 pr-3">Slowest</th>
                    <th scope="col" className="py-1">Server errors</th>
                  </tr>
                </thead>
                <tbody>
                  {data.api.slowest_routes.map((r) => (
                    <tr key={`${r.method} ${r.route}`} className="border-t border-slate-100">
                      <td className="py-1.5 pr-3 font-mono text-xs">{r.method} {r.route}</td>
                      <td className="py-1.5 pr-3 tabular-nums">{formatNumber(r.requests)}</td>
                      <td className="py-1.5 pr-3 tabular-nums">{r.avg_ms === null ? "—" : `${r.avg_ms} ms`}</td>
                      <td className="py-1.5 pr-3 tabular-nums">{r.max_ms === null ? "—" : `${r.max_ms} ms`}</td>
                      <td className="py-1.5 tabular-nums">{formatNumber(r.server_errors)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>
        )}
      </section>
      <ul className="list-disc space-y-1 pl-5 text-xs text-slate-500">
        {data.notes.map((n) => <li key={n}>{n}</li>)}
      </ul>
    </div>
  );
}

export function OperationsDashboardPage() {
  const { can } = useAuth();
  const { departments } = useOrgOptions();
  const [filters, setFilters] = useState<OpsFilters>({});
  const data = useQuery({ queryKey: ["operations", filters], queryFn: () => operationsApi.overview(filters) });
  const exporting = useMutation({
    mutationFn: () => downloadFile(operationsApi.csvPath(filters), "operations-overview.csv"),
    onError: (e: Error) => toast(e.message, "error"),
  });
  const set = (k: keyof OpsFilters) => (v: string) => setFilters((f) => ({ ...f, [k]: v || undefined }));
  return (
    <>
      <PageHeader
        title="Operations"
        description="Workflow runs, approvals against their SLA, integration and webhook health, notification delivery, failed background jobs and API errors, from your company's own records."
        actions={
          can(Perm.REPORTS_EXPORT) && (
            <Button variant="secondary" onClick={() => exporting.mutate()} loading={exporting.isPending}>
              <Download className="size-4" aria-hidden="true" /> Export CSV
            </Button>
          )
        }
      />
      <Card className="mb-6">
        <div className="grid gap-3 sm:grid-cols-3">
          <Field label="From" htmlFor="ops-from">
            <Input id="ops-from" type="date" value={filters.date_from ?? ""} max={filters.date_to} onChange={(e) => set("date_from")(e.target.value)} />
          </Field>
          <Field label="To" htmlFor="ops-to">
            <Input id="ops-to" type="date" value={filters.date_to ?? ""} min={filters.date_from} onChange={(e) => set("date_to")(e.target.value)} />
          </Field>
          <Field label="Department" htmlFor="ops-dept" hint="Applies to workflow runs and approvals">
            <Select id="ops-dept" value={filters.department_id ?? ""} onChange={(e) => set("department_id")(e.target.value)}>
              <option value="">All departments</option>
              {departments.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
            </Select>
          </Field>
        </div>
        <p className="mt-2 text-xs text-slate-500">Up to 92 days; the last 30 days when no dates are chosen.</p>
      </Card>
      {data.isLoading ? (
        <LoadingState />
      ) : data.error || !data.data ? (
        <ErrorState error={data.error} onRetry={() => data.refetch()} />
      ) : (
        <>
          <p className="mb-4 text-sm text-slate-600">
            {formatDate(data.data.date_from)} – {formatDate(data.data.date_to)} · generated {formatDateTime(data.data.generated_at)}
          </p>
          <OverviewBody data={data.data} />
        </>
      )}
    </>
  );
}

// --- Company notification settings ---------------------------------------------------------------

const CATEGORY_LABELS: Record<string, string> = {
  attendance: "Attendance",
  leave: "Leave",
  payroll: "Payroll",
  expenses: "Expenses",
  documents: "Documents",
  onboarding: "Onboarding and exits",
  announcements: "Announcements",
  other: "Everything else",
};

function CategoryRow({ row, onSaved }: { row: CategorySetting; onSaved: (rows: CategorySetting[]) => void }) {
  const [email, setEmail] = useState(row.email_enabled);
  const [push, setPush] = useState(row.push_enabled);
  const [subject, setSubject] = useState(row.email_subject ?? "");
  const [intro, setIntro] = useState(row.email_intro ?? "");
  const dirty =
    email !== row.email_enabled || push !== row.push_enabled || subject !== (row.email_subject ?? "") || intro !== (row.email_intro ?? "");
  const save = useMutation({
    mutationFn: () =>
      companyNotificationsApi.save([
        { category: row.category, email_enabled: email, push_enabled: push, email_subject: subject.trim() || null, email_intro: intro.trim() || null },
      ]),
    onSuccess: (rows) => {
      onSaved(rows);
      toast("Notification settings saved");
    },
    onError: (e: Error) => toast(e.message, "error"),
  });
  const id = `ncat-${row.category}`;
  return (
    <Card title={CATEGORY_LABELS[row.category] ?? row.category}>
      <div className="flex flex-wrap gap-6 text-sm">
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={email} onChange={(e) => setEmail(e.target.checked)} /> Send e-mails
        </label>
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={push} onChange={(e) => setPush(e.target.checked)} /> Send push notifications
        </label>
      </div>
      <p className="mt-1 text-xs text-slate-500">In-app notifications are always kept. People can still turn e-mail off for themselves.</p>
      <div className="mt-3 grid gap-3 lg:grid-cols-2">
        <Field label="E-mail subject" htmlFor={`${id}-subject`} hint={`Default: ${row.default_subject}. Only {company} may be used.`}>
          <Input id={`${id}-subject`} value={subject} maxLength={200} onChange={(e) => setSubject(e.target.value)} disabled={!email} />
        </Field>
        <Field label="Opening paragraph" htmlFor={`${id}-intro`} hint="Optional; shown above the notification text.">
          <Textarea id={`${id}-intro`} value={intro} maxLength={1000} rows={2} onChange={(e) => setIntro(e.target.value)} disabled={!email} />
        </Field>
      </div>
      <div className="mt-3 flex items-center gap-3">
        <Button onClick={() => save.mutate()} loading={save.isPending} disabled={!dirty}>Save</Button>
        {row.updated_at && <span className="text-xs text-slate-500">Last changed {formatDateTime(row.updated_at)}</span>}
      </div>
    </Card>
  );
}

export function NotificationSettingsPage() {
  const qc = useQueryClient();
  const data = useQuery({ queryKey: ["company-notification-settings"], queryFn: companyNotificationsApi.list });
  return (
    <>
      <PageHeader
        title="Notification settings"
        description="Which channels your company uses for each kind of notification, and the wording of notification e-mails. Subjects never include the notification itself, which may name a person or a decision."
      />
      {data.isLoading ? (
        <LoadingState />
      ) : data.error || !data.data ? (
        <ErrorState error={data.error} onRetry={() => data.refetch()} />
      ) : (
        <div className="space-y-4">
          {data.data.map((row) => (
            <CategoryRow
              key={`${row.category}-${row.updated_at ?? "default"}`}
              row={row}
              onSaved={(rows) => qc.setQueryData(["company-notification-settings"], rows)}
            />
          ))}
        </div>
      )}
    </>
  );
}

// --- AI-assisted operations ----------------------------------------------------------------------

function AiNotice({ status, notice }: { status: string; notice: string }) {
  return (
    <p className="mt-3 text-xs text-slate-500">
      <Badge tone={status === "answered" ? "indigo" : "gray"}>{status === "answered" ? "AI-generated" : "Built without AI"}</Badge> {notice}
    </p>
  );
}

function ApprovalSummaryCard() {
  const run = useMutation({ mutationFn: aiOpsApi.approvalSummary, onError: (e: Error) => toast(e.message, "error") });
  const r = run.data;
  return (
    <Card title="My approval queue" actions={<Button variant="secondary" onClick={() => run.mutate()} loading={run.isPending}>Summarise</Button>}>
      <p className="text-sm text-slate-600">Counts and ages of approvals waiting for you. Nothing is approved or rejected here.</p>
      {r && (
        <div className="mt-3 text-sm">
          <p className="font-medium text-slate-900">{r.summary.headline}</p>
          {r.summary.priorities.length > 0 && (
            <ul className="mt-2 list-disc space-y-1 pl-5">{r.summary.priorities.map((p) => <li key={p}>{p}</li>)}</ul>
          )}
          {r.summary.notes.map((n) => <p key={n} className="mt-1 text-slate-600">{n}</p>)}
          <Link to="/workflow-approvals" className="mt-2 inline-block text-brand-700 hover:underline">Open my approvals</Link>
          <AiNotice status={r.status} notice={r.notice} />
        </div>
      )}
    </Card>
  );
}

function ClassifierCard() {
  const [text, setText] = useState("");
  const run = useMutation({ mutationFn: () => aiOpsApi.classify(text), onError: (e: Error) => toast(e.message, "error") });
  const r = run.data;
  return (
    <Card title="Where should this question go?">
      <Field label="Question or request" htmlFor="ai-classify" hint="Nothing is submitted; you get a suggested place to go.">
        <Textarea id="ai-classify" rows={3} maxLength={2000} value={text} onChange={(e) => setText(e.target.value)} />
      </Field>
      <div className="mt-3"><Button onClick={() => run.mutate()} loading={run.isPending} disabled={text.trim().length < 3}>Suggest</Button></div>
      {r && (
        <div className="mt-3 text-sm">
          {r.needs_human ? (
            <Alert>{r.guidance}</Alert>
          ) : (
            <p>
              Category: <span className="font-medium">{r.classification.category.replaceAll("_", " ")}</span>
              {r.classification.urgency === "high" && <> · <Badge tone="amber">urgent</Badge></>}
              {r.route && <> · <Link to={r.route} className="text-brand-700 hover:underline">Go there</Link></>}
            </p>
          )}
          <AiNotice status={r.status} notice={r.notice} />
        </div>
      )}
    </Card>
  );
}

function ReportAssistCard() {
  const [text, setText] = useState("");
  const run = useMutation({ mutationFn: () => aiOpsApi.reportRequest(text), onError: (e: Error) => toast(e.message, "error") });
  const r = run.data;
  return (
    <Card title="Describe a report">
      <Field label="What do you want to see?" htmlFor="ai-report" hint="For example: employees by department with their designation">
        <Textarea id="ai-report" rows={2} maxLength={1000} value={text} onChange={(e) => setText(e.target.value)} />
      </Field>
      <div className="mt-3"><Button onClick={() => run.mutate()} loading={run.isPending} disabled={text.trim().length < 5}>Suggest a definition</Button></div>
      {r && (
        <div className="mt-3 text-sm">
          <p>{r.explanation}</p>
          <dl className="mt-2 grid gap-1">
            <div><dt className="inline text-slate-500">Source: </dt><dd className="inline font-mono text-xs">{r.definition.source}</dd></div>
            <div><dt className="inline text-slate-500">Fields: </dt><dd className="inline font-mono text-xs">{r.definition.fields.join(", ")}</dd></div>
          </dl>
          <Link to="/reports/builder" className="mt-2 inline-block text-brand-700 hover:underline">Open the report builder</Link>
          <AiNotice status={r.status} notice={r.notice} />
        </div>
      )}
    </Card>
  );
}

export function AiOperationsPage() {
  const { can } = useAuth();
  return (
    <>
      <PageHeader
        title="Assistant tools"
        description="Summaries and suggestions built from data you can already see. They never approve, reject or change anything; decisions stay with people."
      />
      <div className="grid gap-4 lg:grid-cols-2">
        <ApprovalSummaryCard />
        <ClassifierCard />
        {can(Perm.REPORTS_BUILD) && <ReportAssistCard />}
      </div>
    </>
  );
}
