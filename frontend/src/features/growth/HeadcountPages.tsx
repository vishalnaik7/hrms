import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Archive, Copy, Pencil, Plus, Send, Trash2, UserPlus, X } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import { headcountApi, type ScenarioWrite } from "@/api/growth";
import { ConfirmDialog, TabPanel, Tabs, toast } from "@/components/feedback";
import { Dialog } from "@/components/subscription";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select, StatTile, Textarea } from "@/components/ui";
import { errorMessage, tableHeader } from "@/features/admin/components";
import { useAuth } from "@/features/auth/AuthProvider";
import { EmployeePicker } from "@/features/growth/shared";
import { StatusPill, useOrgOptions } from "@/features/strength/shared";
import type { CompareRow, HeadcountSummary, MetricRow, PlannedPosition, PositionWrite, ScenarioDetail } from "@/types/growth";
import { EMPLOYMENT_TYPE_LABELS, formatDate, formatDateTime, formatMoney, formatNumber } from "@/utils/format";
import { Perm } from "@/utils/permissions";

export const SCENARIO_STATUS = {
  draft: { label: "Draft", tone: "gray" as const },
  submitted: { label: "Waiting for approval", tone: "amber" as const },
  approved: { label: "Approved", tone: "green" as const },
  rejected: { label: "Rejected", tone: "red" as const },
  archived: { label: "Archived", tone: "gray" as const },
};
const POSITION_STATUS = {
  planned: { label: "Planned", tone: "indigo" as const },
  on_hold: { label: "On hold", tone: "amber" as const },
  cancelled: { label: "Cancelled", tone: "gray" as const },
};
const ACTUAL = "var(--color-series-1)";
const FORECAST = "var(--color-series-2)";
const GRID = "var(--color-chart-grid)";
const AXIS_TEXT = { fill: "#52514e", fontSize: 12 };
const month = (iso: string) => new Date(`${iso}T00:00:00`).toLocaleDateString(undefined, { month: "short", year: "2-digit" });
const n = (v: number | null) => (v == null ? "—" : formatNumber(v));

// --- Dashboard ----------------------------------------------------------------------------

export function HeadcountPage() {
  const [tab, setTab] = useState("dashboard");
  return (
    <>
      <PageHeader
        title="Headcount planning"
        description="Plan positions and expected departures, get them approved and compare plans with actual headcount. Planning never creates employees or job openings."
      />
      <Tabs
        label="Headcount sections"
        active={tab}
        onChange={setTab}
        tabs={[{ id: "dashboard", label: "Dashboard" }, { id: "scenarios", label: "Scenarios" }, { id: "compare", label: "Compare" }]}
      />
      <TabPanel id={tab}>
        {tab === "dashboard" && <Dashboard />}
        {tab === "scenarios" && <ScenarioList />}
        {tab === "compare" && <Compare />}
      </TabPanel>
    </>
  );
}

function MetricTable({ title, rows }: { title: string; rows: MetricRow[] }) {
  return (
    <Card title={title} className="overflow-hidden [&>div:last-child]:p-0">
      {!rows.length ? <EmptyState title="No data" /> : (
        <div className="overflow-x-auto">
          <table className="min-w-full divide-y divide-slate-200 text-sm">
            <thead className="bg-slate-50">
              <tr>
                <th scope="col" className={tableHeader}>Name</th>
                <th scope="col" className={`${tableHeader} text-right`}>Active</th>
                <th scope="col" className={`${tableHeader} text-right`}>Planned</th>
                <th scope="col" className={`${tableHeader} text-right`}>Filled</th>
                <th scope="col" className={`${tableHeader} text-right`}>Open</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 bg-white">
              {rows.map((r) => (
                <tr key={r.key}>
                  <td className="px-4 py-2">{r.label}</td>
                  <td className="px-4 py-2 text-right tabular-nums">{n(r.active_employees)}</td>
                  <td className="px-4 py-2 text-right tabular-nums">{n(r.planned_positions)}</td>
                  <td className="px-4 py-2 text-right tabular-nums">{n(r.filled_positions)}</td>
                  <td className="px-4 py-2 text-right tabular-nums">{n(r.open_positions)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}

function PlanVsActual({ summary }: { summary: HeadcountSummary }) {
  const [view, setView] = useState<"chart" | "table">("chart");
  const data = summary.months.map((m) => ({ ...m, label: month(m.month) }));
  return (
    <Card
      title="Plan versus actual"
      actions={
        <div className="flex gap-1" role="group" aria-label="View">
          {(["chart", "table"] as const).map((v) => <Button key={v} variant={view === v ? "secondary" : "ghost"} aria-pressed={view === v} onClick={() => setView(v)}>{v === "chart" ? "Chart" : "Table"}</Button>)}
        </div>
      }
    >
      <p className="mb-3 text-xs text-slate-500">Actual: {summary.definitions.actual} Forecast: {summary.definitions.forecast}</p>
      {view === "table" ? (
        <div className="overflow-x-auto">
          <table className="min-w-full text-sm">
            <thead>
              <tr>
                {["Month", "Actual", "Forecast", "Planned hires", "Expected departures"].map((h, i) => <th key={h} scope="col" className={`py-1 text-xs text-slate-500 ${i ? "text-right" : "text-left"}`}>{h}</th>)}
              </tr>
            </thead>
            <tbody>
              {data.map((m) => (
                <tr key={m.month} className="border-t border-slate-100">
                  <td className="py-1.5">{m.label}</td>
                  <td className="py-1.5 text-right tabular-nums">{n(m.actual)}</td>
                  <td className="py-1.5 text-right tabular-nums">{n(m.forecast)}</td>
                  <td className="py-1.5 text-right tabular-nums">{m.planned_hires}</td>
                  <td className="py-1.5 text-right tabular-nums">{m.expected_departures}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <>
          <ul className="mb-2 flex gap-4 text-xs text-slate-600" aria-label="Legend">
            <li className="flex items-center gap-1.5"><span className="inline-block h-0.5 w-4" style={{ background: ACTUAL }} aria-hidden="true" /> Actual</li>
            <li className="flex items-center gap-1.5"><span className="inline-block h-0.5 w-4 border-t-2 border-dashed" style={{ borderColor: FORECAST }} aria-hidden="true" /> Forecast</li>
          </ul>
          <div className="h-64" role="img" aria-label={`Actual and forecast headcount from ${data[0]?.label} to ${data.at(-1)?.label}`}>
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={data} margin={{ top: 8, right: 16, bottom: 0, left: 0 }}>
                <CartesianGrid stroke={GRID} vertical={false} />
                <XAxis dataKey="label" tick={AXIS_TEXT} tickLine={false} axisLine={{ stroke: GRID }} />
                <YAxis tick={AXIS_TEXT} tickLine={false} axisLine={false} allowDecimals={false} width={40} />
                <Tooltip cursor={{ stroke: GRID }} />
                <Line type="monotone" dataKey="forecast" name="Forecast" stroke={FORECAST} strokeWidth={2} strokeDasharray="6 4" dot={false} isAnimationActive={false} />
                <Line type="monotone" dataKey="actual" name="Actual" stroke={ACTUAL} strokeWidth={2} dot={{ r: 4, fill: ACTUAL, stroke: "white", strokeWidth: 2 }} connectNulls={false} isAnimationActive={false} />
              </LineChart>
            </ResponsiveContainer>
          </div>
        </>
      )}
    </Card>
  );
}

function Dashboard() {
  const scenarios = useQuery({ queryKey: ["headcount", "scenarios", "all"], queryFn: () => headcountApi.list() });
  const [scenarioId, setScenarioId] = useState("");
  const summary = useQuery({ queryKey: ["headcount", "summary", scenarioId], queryFn: () => headcountApi.summary(scenarioId || undefined) });
  if (summary.isLoading) return <LoadingState />;
  if (summary.error) return <ErrorState error={summary.error} />;
  const s = summary.data!;
  const t = s.totals;
  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end gap-3">
        <Field label="Plan" htmlFor="hc-scenario">
          <Select id="hc-scenario" value={scenarioId} onChange={(e) => setScenarioId(e.target.value)}>
            <option value="">Approved plan covering today</option>
            {scenarios.data?.map((x) => <option key={x.id} value={x.id}>{x.name} ({SCENARIO_STATUS[x.status].label})</option>)}
          </Select>
        </Field>
        <p className="pb-2 text-sm text-slate-500">{s.scenario_name ? `Showing “${s.scenario_name}”` : "No approved plan covers today — showing actual headcount only."} As of {formatDate(s.as_of)}.</p>
      </div>
      <div className="grid gap-4 sm:grid-cols-3 lg:grid-cols-6">
        <StatTile label="Approved headcount" value={n(t.approved_headcount)} hint="Baseline at approval + planned positions" />
        <StatTile label="Active employees" value={n(t.active_employees)} hint="Joined and not left" />
        <StatTile label="Planned positions" value={n(t.planned_positions)} />
        <StatTile label="Filled" value={n(t.filled_positions)} hint="Employees linked by HR" />
        <StatTile label="Open" value={n(t.open_positions)} />
        <StatTile label="Remaining capacity" value={n(t.remaining_capacity)} hint={t.remaining_capacity != null && t.remaining_capacity < 0 ? "Over plan" : undefined} />
      </div>
      {s.months.length > 0 && <PlanVsActual summary={s} />}
      <div className="grid gap-6 lg:grid-cols-2">
        <MetricTable title="By department" rows={s.by_department} />
        <MetricTable title="By location" rows={s.by_location} />
      </div>
      {!s.recruitment_pipeline_unavailable && (
        <Card title="Open hiring (Recruitment)">
          {!s.recruitment_pipeline?.length ? (
            <p className="text-sm text-slate-500">No open requisitions.</p>
          ) : (
            <table className="min-w-full text-sm">
              <thead>
                <tr className="text-left text-xs text-slate-500">
                  <th scope="col" className="py-1 pr-3">Department</th><th scope="col" className="py-1 pr-3 text-right">Open requisitions</th>
                  <th scope="col" className="py-1 pr-3 text-right">Open vacancies</th><th scope="col" className="py-1 text-right">Accepted offers not yet in pre-boarding</th>
                </tr>
              </thead>
              <tbody>
                {s.recruitment_pipeline.map((r) => (
                  <tr key={r.department_id ?? "none"} className="border-t border-slate-100">
                    <td className="py-1.5 pr-3">{r.department}</td>
                    <td className="py-1.5 pr-3 text-right tabular-nums">{r.open_requisitions}</td>
                    <td className="py-1.5 pr-3 text-right tabular-nums">{r.open_vacancies}</td>
                    <td className="py-1.5 text-right tabular-nums">{r.accepted_offers_not_handed_over}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
      )}
      <Card title="How these numbers are calculated">
        <dl className="grid gap-2 text-sm sm:grid-cols-2">
          {Object.entries(s.definitions).map(([k, v]) => (
            <div key={k}><dt className="font-medium capitalize">{k.replaceAll("_", " ")}</dt><dd className="text-slate-600">{v}</dd></div>
          ))}
        </dl>
      </Card>
    </div>
  );
}

// --- Scenario list, create, compare ---------------------------------------------------------

function ScenarioList() {
  const { can } = useAuth();
  const [status, setStatus] = useState("");
  const [creating, setCreating] = useState(false);
  const list = useQuery({ queryKey: ["headcount", "scenarios", status], queryFn: () => headcountApi.list(status || undefined) });
  return (
    <Card
      title="Scenarios"
      className="overflow-hidden [&>div:last-child]:p-0"
      actions={
        <div className="flex gap-2">
          <Select aria-label="Filter by status" value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="">All statuses</option>
            {Object.entries(SCENARIO_STATUS).map(([v, s]) => <option key={v} value={v}>{s.label}</option>)}
          </Select>
          {can(Perm.HEADCOUNT_MANAGE) && <Button onClick={() => setCreating(true)}><Plus className="size-4" aria-hidden="true" /> New scenario</Button>}
        </div>
      }
    >
      {list.isLoading ? <LoadingState /> : list.error ? <ErrorState error={list.error} /> : !list.data?.length ? <EmptyState title="No scenarios" /> : (
        <div className="overflow-x-auto">
          <table className="min-w-full divide-y divide-slate-200 text-sm">
            <thead className="bg-slate-50">
              <tr>
                <th scope="col" className={tableHeader}>Name</th>
                <th scope="col" className={tableHeader}>Period</th>
                <th scope="col" className={tableHeader}>Status</th>
                <th scope="col" className={`${tableHeader} text-right`}>Planned</th>
                {list.data[0]?.budget_visible && <th scope="col" className={`${tableHeader} text-right`}>Budget</th>}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 bg-white">
              {list.data.map((s) => (
                <tr key={s.id}>
                  <td className="px-4 py-3"><Link className="font-medium text-brand-700 hover:underline" to={`/headcount/scenarios/${s.id}`}>{s.name}</Link>{s.can_decide && <Badge tone="amber">Needs your decision</Badge>}</td>
                  <td className="px-4 py-3 text-xs">{formatDate(s.period_start)} – {formatDate(s.period_end)}</td>
                  <td className="px-4 py-3"><StatusPill status={s.status} map={SCENARIO_STATUS} /></td>
                  <td className="px-4 py-3 text-right tabular-nums">{s.planned_total}</td>
                  {s.budget_visible && <td className="px-4 py-3 text-right tabular-nums">{s.budget_total ?? "—"}</td>}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {creating && <ScenarioDialog onClose={() => setCreating(false)} />}
    </Card>
  );
}

function ScenarioDialog({ scenario, onClose }: { scenario?: ScenarioDetail; onClose: () => void }) {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { departments, locations } = useOrgOptions();
  const year = new Date().getFullYear();
  const [form, setForm] = useState<ScenarioWrite>({
    name: scenario?.name ?? "",
    description: scenario?.description ?? "",
    assumptions: scenario?.assumptions ?? "",
    period_start: scenario?.period_start ?? `${year}-01-01`,
    period_end: scenario?.period_end ?? `${year}-12-31`,
    department_ids: scenario?.department_ids ?? [],
    location_ids: scenario?.location_ids ?? [],
  });
  const save = useMutation({
    mutationFn: () => (scenario ? headcountApi.update(scenario.id, form) : headcountApi.create(form)),
    onSuccess: (d) => {
      qc.invalidateQueries({ queryKey: ["headcount"] });
      if (scenario) {
        qc.setQueryData(["headcount", "scenario", d.id], d);
        onClose();
      } else navigate(`/headcount/scenarios/${d.id}`);
    },
    onError: (e) => toast(errorMessage(e, "The scenario could not be saved"), "error"),
  });
  const multi = (e: React.ChangeEvent<HTMLSelectElement>) => Array.from(e.target.selectedOptions).map((o) => o.value);
  return (
    <Dialog title={scenario ? "Edit scenario" : "New scenario"} onClose={onClose} wide>
      <form className="grid gap-4 sm:grid-cols-2" onSubmit={(e) => (e.preventDefault(), save.mutate())} noValidate>
        <Field label="Name" htmlFor="sc-name" required className="sm:col-span-2"><Input id="sc-name" maxLength={120} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></Field>
        <Field label="From" htmlFor="sc-start" required><Input id="sc-start" type="date" value={form.period_start} onChange={(e) => setForm({ ...form, period_start: e.target.value })} /></Field>
        <Field label="To" htmlFor="sc-end" required><Input id="sc-end" type="date" value={form.period_end} onChange={(e) => setForm({ ...form, period_end: e.target.value })} /></Field>
        <Field label="Departments" htmlFor="sc-depts" hint="None selected = whole company."><Select id="sc-depts" multiple className="min-h-24" value={form.department_ids} onChange={(e) => setForm({ ...form, department_ids: multi(e) })}>{departments.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</Select></Field>
        <Field label="Locations" htmlFor="sc-locs" hint="None selected = all locations."><Select id="sc-locs" multiple className="min-h-24" value={form.location_ids} onChange={(e) => setForm({ ...form, location_ids: multi(e) })}>{locations.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}</Select></Field>
        <Field label="Description" htmlFor="sc-desc" className="sm:col-span-2"><Textarea id="sc-desc" rows={2} maxLength={1000} value={form.description ?? ""} onChange={(e) => setForm({ ...form, description: e.target.value })} /></Field>
        <Field label="Assumptions" htmlFor="sc-ass" className="sm:col-span-2" hint="E.g. growth targets, expected attrition. Shown to approvers."><Textarea id="sc-ass" rows={3} maxLength={5000} value={form.assumptions ?? ""} onChange={(e) => setForm({ ...form, assumptions: e.target.value })} /></Field>
        <div className="flex justify-end gap-3 sm:col-span-2">
          <Button variant="secondary" onClick={onClose}>Cancel</Button>
          <Button type="submit" disabled={form.name.trim().length < 3} loading={save.isPending}>Save</Button>
        </div>
      </form>
    </Dialog>
  );
}

function Compare() {
  const list = useQuery({ queryKey: ["headcount", "scenarios", "all"], queryFn: () => headcountApi.list() });
  const [ids, setIds] = useState<string[]>([]);
  const compare = useQuery({ queryKey: ["headcount", "compare", ids], queryFn: () => headcountApi.compare(ids), enabled: ids.length >= 2 });
  const depts = [...new Set((compare.data ?? []).flatMap((r) => Object.keys(r.by_department)))].sort();
  return (
    <div className="space-y-6">
      <Card title="Choose 2–4 scenarios">
        {list.isLoading ? <LoadingState /> : (
          <div className="grid gap-1 sm:grid-cols-2">
            {list.data?.map((s) => (
              <label key={s.id} className="flex items-center gap-2 text-sm">
                <input type="checkbox" checked={ids.includes(s.id)} disabled={!ids.includes(s.id) && ids.length >= 4} onChange={(e) => setIds(e.target.checked ? [...ids, s.id] : ids.filter((x) => x !== s.id))} />
                {s.name} <StatusPill status={s.status} map={SCENARIO_STATUS} />
              </label>
            ))}
          </div>
        )}
      </Card>
      {compare.error && <ErrorState error={compare.error} />}
      {compare.data && (
        <Card title="Comparison" className="overflow-hidden [&>div:last-child]:p-0">
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 text-sm">
              <thead className="bg-slate-50">
                <tr><th scope="col" className={tableHeader}>Measure</th>{compare.data.map((r) => <th key={r.id} scope="col" className={`${tableHeader} text-right`}>{r.name}</th>)}</tr>
              </thead>
              <tbody className="divide-y divide-slate-100 bg-white">
                {([
                  ["Period", (r) => `${formatDate(r.period_start)} – ${formatDate(r.period_end)}`],
                  ["Baseline", (r) => n(r.baseline)],
                  ["Planned hires", (r) => n(r.planned_hires)],
                  ["Expected departures", (r) => n(r.expected_departures)],
                  ["Forecast at end", (r) => n(r.forecast_end)],
                  ["Budget", (r) => r.budget_total ?? "Restricted"],
                ] as [string, (r: CompareRow) => string][]).map(([label, f]) => (
                  <tr key={label}><th scope="row" className="px-4 py-2 text-left font-medium">{label}</th>{compare.data!.map((r) => <td key={r.id} className="px-4 py-2 text-right tabular-nums">{f(r)}</td>)}</tr>
                ))}
                {depts.map((d) => (
                  <tr key={d}><th scope="row" className="px-4 py-2 text-left font-normal text-slate-600">Hires: {d}</th>{compare.data!.map((r) => <td key={r.id} className="px-4 py-2 text-right tabular-nums">{r.by_department[d] ?? 0}</td>)}</tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}
    </div>
  );
}

// --- Scenario detail ----------------------------------------------------------------------

export function ScenarioPage() {
  const { id = "" } = useParams();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { can } = useAuth();
  const sc = useQuery({ queryKey: ["headcount", "scenario", id], queryFn: () => headcountApi.get(id) });
  const [dialog, setDialog] = useState<null | "edit" | "submit" | "approve" | "reject" | "archive" | { position?: PlannedPosition } | { fill: PlannedPosition }>(null);
  const [comment, setComment] = useState("");
  const set = (d: ScenarioDetail) => (qc.setQueryData(["headcount", "scenario", id], d), qc.invalidateQueries({ queryKey: ["headcount", "scenarios"] }), qc.invalidateQueries({ queryKey: ["headcount", "summary"] }));
  const act = useMutation({
    mutationFn: (a: "submit" | "approve" | "reject" | "archive") =>
      a === "submit" ? headcountApi.submit(id, comment) : a === "archive" ? headcountApi.archive(id) : headcountApi.decide(id, a === "approve", comment),
    onSuccess: (d) => (set(d), setDialog(null), setComment(""), toast(`Scenario ${d.status === "submitted" ? "submitted for approval" : d.status}.`)),
    onError: (e) => toast(errorMessage(e, "That did not work"), "error"),
  });
  const clone = useMutation({ mutationFn: () => headcountApi.clone(id), onSuccess: (d) => navigate(`/headcount/scenarios/${d.id}`), onError: (e) => toast(errorMessage(e, "Copy failed"), "error") });
  const removePosition = useMutation({ mutationFn: (pid: string) => headcountApi.removePosition(id, pid), onSuccess: set, onError: (e) => toast(errorMessage(e, "Delete failed"), "error") });
  const unfill = useMutation({ mutationFn: ({ pid, eid }: { pid: string; eid: string }) => headcountApi.unfill(id, pid, eid), onSuccess: set, onError: (e) => toast(errorMessage(e, "That did not work"), "error") });
  if (sc.isLoading) return <LoadingState />;
  if (sc.error) return <ErrorState error={sc.error} />;
  const s = sc.data!;
  const manage = can(Perm.HEADCOUNT_MANAGE);
  const editable = manage && (s.status === "draft" || s.status === "rejected");
  return (
    <>
      <PageHeader
        title={s.name}
        description={<span className="flex flex-wrap items-center gap-2"><StatusPill status={s.status} map={SCENARIO_STATUS} /> {formatDate(s.period_start)} – {formatDate(s.period_end)} · version {s.version}</span>}
        actions={
          <div className="flex flex-wrap gap-2">
            {manage && <Button variant="secondary" loading={clone.isPending} onClick={() => clone.mutate()}><Copy className="size-4" aria-hidden="true" /> Copy</Button>}
            {editable && <Button variant="secondary" onClick={() => setDialog("edit")}><Pencil className="size-4" aria-hidden="true" /> Edit</Button>}
            {manage && s.status !== "archived" && s.status !== "submitted" && <Button variant="secondary" onClick={() => setDialog("archive")}><Archive className="size-4" aria-hidden="true" /> Archive</Button>}
            {editable && <Button onClick={() => setDialog("submit")}><Send className="size-4" aria-hidden="true" /> Submit for approval</Button>}
            {s.can_decide && <><Button variant="secondary" onClick={() => setDialog("reject")}>Reject</Button><Button onClick={() => setDialog("approve")}>Approve</Button></>}
          </div>
        }
      />
      {s.status === "submitted" && !s.can_decide && can(Perm.HEADCOUNT_APPROVE) && <div className="mb-4"><Alert tone="green">You created or submitted this scenario, so someone else must approve it.</Alert></div>}
      {s.status === "rejected" && s.decision_comment && <div className="mb-4"><Alert>Rejected by {s.decided_by}: {s.decision_comment}</Alert></div>}
      <div className="grid gap-6 lg:grid-cols-3">
        <div className="min-w-0 space-y-6 lg:col-span-2">
          <Card
            title="Planned positions"
            className="overflow-hidden [&>div:last-child]:p-0"
            actions={editable && <Button variant="secondary" onClick={() => setDialog({})}><Plus className="size-4" aria-hidden="true" /> Add position</Button>}
          >
            {!s.positions.length ? <EmptyState title="No positions yet" /> : (
              <div className="overflow-x-auto">
                <table className="min-w-full divide-y divide-slate-200 text-sm">
                  <thead className="bg-slate-50">
                    <tr>
                      <th scope="col" className={tableHeader}>Position</th>
                      <th scope="col" className={tableHeader}>Start</th>
                      <th scope="col" className={`${tableHeader} text-right`}>Filled / planned</th>
                      {s.budget_visible && <th scope="col" className={`${tableHeader} text-right`}>Budget each</th>}
                      <th scope="col" className={tableHeader}><span className="sr-only">Actions</span></th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 bg-white">
                    {s.positions.map((p) => (
                      <tr key={p.id}>
                        <td className="px-4 py-3">
                          <p className="font-medium">{p.title} <StatusPill status={p.status} map={POSITION_STATUS} /></p>
                          <p className="text-xs text-slate-500">{[p.department, p.location, EMPLOYMENT_TYPE_LABELS[p.employment_type as keyof typeof EMPLOYMENT_TYPE_LABELS]].filter(Boolean).join(" · ")}</p>
                          {p.fills.length > 0 && (
                            <ul className="mt-1 space-y-0.5 text-xs">
                              {p.fills.map((f) => (
                                <li key={f.employee_id} className="flex items-center gap-1">
                                  {f.employee_name} ({f.employee_code})
                                  {manage && <button type="button" className="text-slate-400 hover:text-danger" aria-label={`Remove ${f.employee_name}`} onClick={() => unfill.mutate({ pid: p.id, eid: f.employee_id })}><X className="size-3" aria-hidden="true" /></button>}
                                </li>
                              ))}
                            </ul>
                          )}
                        </td>
                        <td className="px-4 py-3 text-xs">{formatDate(p.target_start_date)}</td>
                        <td className="px-4 py-3 text-right tabular-nums">{p.filled_count} / {p.planned_count}</td>
                        {s.budget_visible && <td className="px-4 py-3 text-right tabular-nums">{p.budget_amount ? formatMoney(p.budget_amount, p.budget_currency) : "—"}</td>}
                        <td className="px-4 py-3 text-right whitespace-nowrap">
                          {editable && <Button variant="ghost" aria-label={`Edit ${p.title}`} onClick={() => setDialog({ position: p })}><Pencil className="size-4" aria-hidden="true" /></Button>}
                          {editable && <Button variant="ghost" aria-label={`Delete ${p.title}`} onClick={() => removePosition.mutate(p.id)}><Trash2 className="size-4" aria-hidden="true" /></Button>}
                          {manage && s.status === "approved" && p.status === "planned" && p.filled_count < p.planned_count && <Button variant="ghost" onClick={() => setDialog({ fill: p })}><UserPlus className="size-4" aria-hidden="true" /> Fill</Button>}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>
          <Departures scenario={s} editable={editable} onSaved={set} />
        </div>
        <div className="space-y-6">
          <Card title="Summary">
            <dl className="space-y-2 text-sm">
              <div><dt className="text-slate-500">Planned positions</dt><dd className="font-medium">{s.planned_total}</dd></div>
              {s.budget_visible && <div><dt className="text-slate-500">Planned budget</dt><dd className="font-medium">{s.budget_total}</dd></div>}
              {s.baseline_headcount != null && <div><dt className="text-slate-500">Baseline at approval</dt><dd className="font-medium">{s.baseline_headcount}</dd></div>}
              {s.description && <div><dt className="text-slate-500">Description</dt><dd>{s.description}</dd></div>}
              {s.assumptions && <div><dt className="text-slate-500">Assumptions</dt><dd className="whitespace-pre-line">{s.assumptions}</dd></div>}
            </dl>
          </Card>
          <Card title="History">
            {!s.history.length ? <p className="text-sm text-slate-500">Not submitted yet.</p> : (
              <ol className="space-y-2 text-sm">
                {s.history.map((h, i) => <li key={i}><span className="font-medium capitalize">{h.event}</span> (v{h.version}) by {h.actor ?? "—"}, {formatDateTime(h.created_at)}{h.comment && <p className="text-xs text-slate-600">{h.comment}</p>}</li>)}
              </ol>
            )}
          </Card>
        </div>
      </div>
      {dialog === "edit" && <ScenarioDialog scenario={s} onClose={() => setDialog(null)} />}
      {(dialog === "submit" || dialog === "approve" || dialog === "reject") && (
        <Dialog title={dialog === "submit" ? "Submit for approval?" : dialog === "approve" ? "Approve this plan?" : "Reject this plan?"} onClose={() => setDialog(null)}>
          <form className="space-y-4" onSubmit={(e) => (e.preventDefault(), act.mutate(dialog))}>
            <p className="text-sm text-slate-600">
              {dialog === "submit" && "The scenario is frozen while it waits. Approvers are notified; you cannot approve it yourself."}
              {dialog === "approve" && "Approval records today's active headcount in scope as the baseline. No employees or job openings are created."}
              {dialog === "reject" && "The scenario returns to its authors, who can change and resubmit it."}
            </p>
            <Field label={dialog === "reject" ? "Reason" : "Comment (optional)"} htmlFor="sc-comment" required={dialog === "reject"}>
              <Textarea id="sc-comment" rows={3} maxLength={1000} value={comment} onChange={(e) => setComment(e.target.value)} />
            </Field>
            <div className="flex justify-end gap-3">
              <Button variant="secondary" onClick={() => setDialog(null)}>Cancel</Button>
              <Button type="submit" variant={dialog === "reject" ? "danger" : "primary"} disabled={dialog === "reject" && !comment.trim()} loading={act.isPending}>
                {dialog === "submit" ? "Submit" : dialog === "approve" ? "Approve" : "Reject"}
              </Button>
            </div>
          </form>
        </Dialog>
      )}
      {dialog === "archive" && (
        <ConfirmDialog title="Archive this scenario?" confirmLabel="Archive" busy={act.isPending} onConfirm={() => act.mutate("archive")} onCancel={() => setDialog(null)}>
          It stays visible for reference but can no longer be changed.
        </ConfirmDialog>
      )}
      {dialog && typeof dialog === "object" && "fill" in dialog && <FillDialog scenarioId={s.id} position={dialog.fill} onDone={(d) => (set(d), setDialog(null))} onClose={() => setDialog(null)} />}
      {dialog && typeof dialog === "object" && !("fill" in dialog) && <PositionDialog scenario={s} position={dialog.position} onDone={(d) => (set(d), setDialog(null))} onClose={() => setDialog(null)} />}
    </>
  );
}

function PositionDialog({ scenario, position, onDone, onClose }: { scenario: ScenarioDetail; position?: PlannedPosition; onDone: (d: ScenarioDetail) => void; onClose: () => void }) {
  const { can } = useAuth();
  const { departments, locations } = useOrgOptions();
  const budget = can(Perm.HEADCOUNT_BUDGET);
  const [form, setForm] = useState<PositionWrite>({
    title: position?.title ?? "",
    department_id: position?.department_id ?? null,
    location_id: position?.location_id ?? null,
    employment_type: position?.employment_type ?? "full_time",
    planned_count: position?.planned_count ?? 1,
    target_start_date: position?.target_start_date ?? scenario.period_start,
    budget_amount: position?.budget_amount ?? null,
    budget_currency: position?.budget_currency ?? null,
    status: position?.status ?? "planned",
    notes: position?.notes ?? null,
  });
  const save = useMutation({
    mutationFn: () => {
      const body: PositionWrite = budget ? form : { ...form, budget_amount: undefined, budget_currency: undefined };
      return position ? headcountApi.updatePosition(scenario.id, position.id, body) : headcountApi.addPosition(scenario.id, body);
    },
    onSuccess: onDone,
    onError: (e) => toast(errorMessage(e, "The position could not be saved"), "error"),
  });
  return (
    <Dialog title={position ? "Edit position" : "Add position"} description="A planning line, not a job opening." onClose={onClose} wide>
      <form className="grid gap-4 sm:grid-cols-2" noValidate onSubmit={(e) => (e.preventDefault(), save.mutate())}>
        <Field label="Title" htmlFor="pos-title" required className="sm:col-span-2"><Input id="pos-title" maxLength={120} value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} /></Field>
        <Field label="Department" htmlFor="pos-dept"><Select id="pos-dept" value={form.department_id ?? ""} onChange={(e) => setForm({ ...form, department_id: e.target.value || null })}><option value="">—</option>{departments.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</Select></Field>
        <Field label="Location" htmlFor="pos-loc"><Select id="pos-loc" value={form.location_id ?? ""} onChange={(e) => setForm({ ...form, location_id: e.target.value || null })}><option value="">—</option>{locations.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}</Select></Field>
        <Field label="Employment type" htmlFor="pos-type"><Select id="pos-type" value={form.employment_type} onChange={(e) => setForm({ ...form, employment_type: e.target.value })}>{Object.entries(EMPLOYMENT_TYPE_LABELS).map(([v, l]) => <option key={v} value={v}>{l}</option>)}</Select></Field>
        <Field label="Number of people" htmlFor="pos-count" required><Input id="pos-count" type="number" min={1} max={1000} value={form.planned_count} onChange={(e) => setForm({ ...form, planned_count: Number(e.target.value) })} /></Field>
        <Field label="Target start" htmlFor="pos-start" required hint="Within the scenario period."><Input id="pos-start" type="date" min={scenario.period_start} max={scenario.period_end} value={form.target_start_date} onChange={(e) => setForm({ ...form, target_start_date: e.target.value })} /></Field>
        <Field label="Status" htmlFor="pos-status"><Select id="pos-status" value={form.status} onChange={(e) => setForm({ ...form, status: e.target.value as PositionWrite["status"] })}>{Object.entries(POSITION_STATUS).map(([v, s]) => <option key={v} value={v}>{s.label}</option>)}</Select></Field>
        {budget && (
          <>
            <Field label="Budget per person" htmlFor="pos-budget"><Input id="pos-budget" inputMode="decimal" value={form.budget_amount ?? ""} onChange={(e) => setForm({ ...form, budget_amount: e.target.value || null })} /></Field>
            <Field label="Currency" htmlFor="pos-cur"><Input id="pos-cur" maxLength={3} value={form.budget_currency ?? ""} onChange={(e) => setForm({ ...form, budget_currency: e.target.value.toUpperCase() || null })} /></Field>
          </>
        )}
        <Field label="Notes" htmlFor="pos-notes" className="sm:col-span-2"><Textarea id="pos-notes" rows={2} maxLength={1000} value={form.notes ?? ""} onChange={(e) => setForm({ ...form, notes: e.target.value || null })} /></Field>
        <div className="flex justify-end gap-3 sm:col-span-2">
          <Button variant="secondary" onClick={onClose}>Cancel</Button>
          <Button type="submit" disabled={form.title.trim().length < 2} loading={save.isPending}>Save</Button>
        </div>
      </form>
    </Dialog>
  );
}

function FillDialog({ scenarioId, position, onDone, onClose }: { scenarioId: string; position: PlannedPosition; onDone: (d: ScenarioDetail) => void; onClose: () => void }) {
  const [employee, setEmployee] = useState("");
  const fill = useMutation({ mutationFn: () => headcountApi.fill(scenarioId, position.id, employee), onSuccess: onDone, onError: (e) => toast(errorMessage(e, "That did not work"), "error") });
  return (
    <Dialog title={`Fill “${position.title}”`} description="Link an existing employee who took this position. Nothing else is created or changed." onClose={onClose}>
      <Field label="Employee" htmlFor="fill-emp"><EmployeePicker id="fill-emp" value={employee} onChange={setEmployee} /></Field>
      <div className="mt-6 flex justify-end gap-3">
        <Button variant="secondary" onClick={onClose}>Cancel</Button>
        <Button disabled={!employee} loading={fill.isPending} onClick={() => fill.mutate()}>Link employee</Button>
      </div>
    </Dialog>
  );
}

function Departures({ scenario, editable, onSaved }: { scenario: ScenarioDetail; editable: boolean; onSaved: (d: ScenarioDetail) => void }) {
  const { departments } = useOrgOptions();
  const [rows, setRows] = useState(scenario.departures.map((d) => ({ month: d.month.slice(0, 7), department_id: d.department_id ?? "", departures: d.departures })));
  const save = useMutation({
    mutationFn: () => headcountApi.setDepartures(scenario.id, rows.filter((r) => r.month).map((r) => ({ month: `${r.month}-01`, department_id: r.department_id || null, departures: r.departures }))),
    onSuccess: (d) => (onSaved(d), toast("Expected departures saved.")),
    onError: (e) => toast(errorMessage(e, "Could not save"), "error"),
  });
  return (
    <Card title="Expected departures" actions={editable && <Button variant="secondary" loading={save.isPending} onClick={() => save.mutate()}>Save</Button>}>
      <p className="mb-3 text-xs text-slate-500">Planning numbers you enter (e.g. from last year's attrition). They are never inferred about any person.</p>
      {!rows.length && !editable && <p className="text-sm text-slate-500">None entered.</p>}
      <ul className="space-y-2">
        {rows.map((r, i) => (
          <li key={i} className="grid gap-2 sm:grid-cols-[10rem_1fr_7rem_auto]">
            <Input type="month" aria-label={`Month ${i + 1}`} disabled={!editable} value={r.month} onChange={(e) => setRows(rows.map((x, k) => (k === i ? { ...x, month: e.target.value } : x)))} />
            <Select aria-label={`Department ${i + 1}`} disabled={!editable} value={r.department_id} onChange={(e) => setRows(rows.map((x, k) => (k === i ? { ...x, department_id: e.target.value } : x)))}>
              <option value="">Any department</option>
              {departments.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
            </Select>
            <Input type="number" min={0} aria-label={`Departures ${i + 1}`} disabled={!editable} value={r.departures} onChange={(e) => setRows(rows.map((x, k) => (k === i ? { ...x, departures: Number(e.target.value) } : x)))} />
            {editable && <Button variant="ghost" aria-label={`Remove row ${i + 1}`} onClick={() => setRows(rows.filter((_, k) => k !== i))}><Trash2 className="size-4" aria-hidden="true" /></Button>}
          </li>
        ))}
      </ul>
      {editable && <Button className="mt-3" variant="secondary" onClick={() => setRows([...rows, { month: scenario.period_start.slice(0, 7), department_id: "", departures: 1 }])}><Plus className="size-4" aria-hidden="true" /> Add month</Button>}
    </Card>
  );
}
