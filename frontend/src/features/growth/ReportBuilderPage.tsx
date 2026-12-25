import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Copy, Download, Plus, Save, Share2, Trash2 } from "lucide-react";
import { useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Line,
  LineChart,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { rolesApi } from "@/api/endpoints";
import { reportBuilderApi } from "@/api/growth";
import { Pagination } from "@/components/Pagination";
import { ConfirmDialog, TableSkeleton, toast } from "@/components/feedback";
import { Dialog } from "@/components/subscription";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select, StatTile } from "@/components/ui";
import { errorMessage, tableHeader } from "@/features/admin/components";
import { useAuth } from "@/features/auth/AuthProvider";
import { useRefOptions } from "@/features/growth/shared";
import { StatusPill } from "@/features/strength/shared";
import type { Chart, CustomReport, RbDefinition, RbField, RbResult, RbSource } from "@/types/growth";
import type { ReportRun } from "@/types/strength";
import { formatDate, formatDateTime, formatNumber } from "@/utils/format";
import { Perm } from "@/utils/permissions";

/** Categorical slots in fixed order (index.css); never cycled — extra pie slices fold into "Other". */
export const SERIES = [1, 2, 3, 4, 5, 6].map((n) => `var(--color-series-${n})`);
const GRID = "var(--color-chart-grid)";
const AXIS_TEXT = { fill: "#52514e", fontSize: 12 };

const OP_LABELS: Record<string, string> = {
  eq: "equals",
  ne: "does not equal",
  in: "is one of",
  contains: "contains",
  starts_with: "starts with",
  gt: "greater than",
  gte: "at least",
  lt: "less than",
  lte: "at most",
  before: "before",
  after: "after",
  on_or_before: "on or before",
  on_or_after: "on or after",
  present: "is present",
  absent: "is empty",
};
const AGG_LABELS: Record<string, string> = { count: "Count", count_distinct: "Count distinct", sum: "Sum", avg: "Average", min: "Minimum", max: "Maximum" };
const PERIODS: Record<string, string> = {
  last_30_days: "Last 30 days",
  last_90_days: "Last 90 days",
  last_12_months: "Last 12 months",
  this_month: "This month",
  last_month: "Last month",
  this_quarter: "This quarter",
  last_quarter: "Last quarter",
  this_year: "This year",
  last_year: "Last year",
  custom: "Custom dates",
};
const CHARTS: Record<Chart, string> = { table: "Table", bar: "Bar chart", line: "Line chart", pie: "Pie chart", kpi: "KPI (single number)" };
const RUN_STATUS = {
  queued: { label: "Queued", tone: "amber" as const },
  running: { label: "Running", tone: "amber" as const },
  succeeded: { label: "Ready", tone: "green" as const },
  failed: { label: "Failed", tone: "red" as const },
  expired: { label: "Expired", tone: "gray" as const },
};

const empty = (source = ""): RbDefinition => ({ source, fields: [], filters: [], group_by: [], aggregations: [], sort: [], date_range: null, chart: "table" });

function display(v: string | number | null, type: string): string {
  if (v === null || v === "") return "—";
  if (type === "date" && typeof v === "string") return formatDate(v);
  if (typeof v === "number") return formatNumber(v);
  return String(v);
}

// --- Result rendering -----------------------------------------------------------------------

function ResultTable({ result }: { result: RbResult }) {
  return (
    <div className="overflow-x-auto">
      <table className="min-w-full divide-y divide-slate-200 text-sm">
        <thead className="bg-slate-50"><tr>{result.columns.map((c) => <th key={c.key} scope="col" className={tableHeader}>{c.label}</th>)}</tr></thead>
        <tbody className="divide-y divide-slate-100 bg-white">
          {result.rows.map((r, i) => (
            <tr key={i}>{r.map((v, j) => <td key={j} className={`px-4 py-2 whitespace-nowrap ${result.columns[j].type === "number" ? "text-right tabular-nums" : ""}`}>{display(v, result.columns[j].type)}</td>)}</tr>
          ))}
        </tbody>
      </table>
      {!result.rows.length && <p className="p-4 text-sm text-slate-500">No rows match.</p>}
    </div>
  );
}

function ChartTooltip({ active, payload, label }: { active?: boolean; payload?: { name?: string; value?: number; color?: string }[]; label?: string }) {
  if (!active || !payload?.length) return null;
  return (
    <div className="rounded-md bg-white px-3 py-2 text-xs shadow-md ring-1 ring-slate-200">
      {label && <p className="font-medium text-slate-900">{label}</p>}
      {payload.map((p, i) => (
        <p key={i} className="flex items-center gap-2 text-slate-600">
          <span className="inline-block size-2 rounded-full" style={{ background: p.color }} aria-hidden="true" />
          {p.name}: <span className="tabular-nums text-slate-900">{formatNumber(Number(p.value ?? 0))}</span>
        </p>
      ))}
    </div>
  );
}

export function ResultView({ result }: { result: RbResult }) {
  const [view, setView] = useState<"chart" | "table">("chart");
  const aggs = result.columns.map((c, i) => ({ ...c, i })).filter((c) => c.key.startsWith("agg:"));
  if (result.chart === "kpi") {
    const col = result.columns[0];
    return <div className="p-4"><StatTile label={col.label} value={display(result.rows[0]?.[0] ?? null, col.type)} /></div>;
  }
  const chartable = result.chart !== "table" && result.rows.length > 0;
  const labelOf = (r: (string | number | null)[]) => display(r[0], result.columns[0].type);
  const data = result.rows.map((r) => Object.fromEntries([["label", labelOf(r)], ...aggs.map((a) => [a.key, Number(r[a.i] ?? 0)])]));
  const toggle = chartable && (
    <div className="flex justify-end gap-1 px-4 pt-3" role="group" aria-label="View">
      {(["chart", "table"] as const).map((v) => (
        <Button key={v} variant={view === v ? "secondary" : "ghost"} aria-pressed={view === v} onClick={() => setView(v)}>{v === "chart" ? "Chart" : "Table"}</Button>
      ))}
    </div>
  );
  if (!chartable || view === "table") return <>{toggle}<ResultTable result={result} /></>;
  if (result.chart === "pie") {
    const agg = aggs[0];
    const sorted = [...data].sort((a, b) => Number(b[agg.key]) - Number(a[agg.key]));
    const top = sorted.slice(0, 5);
    const rest = sorted.slice(5).reduce((s, d) => s + Number(d[agg.key]), 0);
    const slices = rest > 0 ? [...top, { label: "Other", [agg.key]: rest }] : top;
    const total = slices.reduce((s, d) => s + Number(d[agg.key]), 0);
    return (
      <>
        {toggle}
        <div className="grid gap-4 p-4 sm:grid-cols-[16rem_1fr] sm:items-center">
          <div className="h-56" role="img" aria-label={`${agg.label} by ${result.columns[0].label}`}>
            <ResponsiveContainer width="100%" height="100%">
              <PieChart>
                <Pie data={slices} dataKey={agg.key} nameKey="label" innerRadius="55%" outerRadius="90%" stroke="white" strokeWidth={2} isAnimationActive={false}>
                  {slices.map((_, i) => <Cell key={i} fill={SERIES[i]} />)}
                </Pie>
                <Tooltip content={<ChartTooltip />} />
              </PieChart>
            </ResponsiveContainer>
          </div>
          <ul className="space-y-1 text-sm">
            {slices.map((s, i) => (
              <li key={String(s.label)} className="flex items-center gap-2">
                <span className="inline-block size-3 rounded-sm" style={{ background: SERIES[i] }} aria-hidden="true" />
                <span className="text-slate-700">{String(s.label)}</span>
                <span className="ml-auto tabular-nums text-slate-900">{formatNumber(Number(s[agg.key]))}</span>
                <span className="w-12 text-right text-xs tabular-nums text-slate-500">{total ? Math.round((Number(s[agg.key]) / total) * 100) : 0}%</span>
              </li>
            ))}
          </ul>
        </div>
      </>
    );
  }
  // One chart per total (one axis each — totals of different scale are never mixed on one axis).
  return (
    <>
      {toggle}
      <div className={`grid gap-4 p-4 ${aggs.length > 1 ? "lg:grid-cols-2" : ""}`}>
        {aggs.map((a, n) => (
          <figure key={a.key}>
            <figcaption className="mb-2 text-sm font-medium text-slate-700">{a.label}</figcaption>
            <div className="h-64" role="img" aria-label={`${a.label} by ${result.columns[0].label}`}>
              <ResponsiveContainer width="100%" height="100%">
                {result.chart === "line" ? (
                  <LineChart data={data} margin={{ top: 8, right: 16, bottom: 0, left: 0 }}>
                    <CartesianGrid stroke={GRID} vertical={false} />
                    <XAxis dataKey="label" tick={AXIS_TEXT} tickLine={false} axisLine={{ stroke: GRID }} />
                    <YAxis tick={AXIS_TEXT} tickLine={false} axisLine={false} width={56} />
                    <Tooltip content={<ChartTooltip />} cursor={{ stroke: GRID }} />
                    <Line type="monotone" dataKey={a.key} name={a.label} stroke={SERIES[n]} strokeWidth={2} dot={{ r: 4, fill: SERIES[n], stroke: "white", strokeWidth: 2 }} isAnimationActive={false} />
                  </LineChart>
                ) : (
                  <BarChart data={data} margin={{ top: 8, right: 16, bottom: 0, left: 0 }}>
                    <CartesianGrid stroke={GRID} vertical={false} />
                    <XAxis dataKey="label" tick={AXIS_TEXT} tickLine={false} axisLine={{ stroke: GRID }} />
                    <YAxis tick={AXIS_TEXT} tickLine={false} axisLine={false} width={56} />
                    <Tooltip content={<ChartTooltip />} cursor={{ fill: "rgba(0,0,0,0.04)" }} />
                    <Bar dataKey={a.key} name={a.label} fill={SERIES[n]} radius={[4, 4, 0, 0]} maxBarSize={48} isAnimationActive={false} />
                  </BarChart>
                )}
              </ResponsiveContainer>
            </div>
          </figure>
        ))}
      </div>
    </>
  );
}

// --- Builder --------------------------------------------------------------------------------

function FilterValue({ field, op, value, onChange, id }: { field: RbField; op: string; value: unknown; onChange: (v: unknown) => void; id: string }) {
  const refs = useRefOptions(field.ref);
  if (op === "present" || op === "absent") return null;
  const choices: [string, string][] = field.type === "enum" ? field.values.map((v) => [v, v.replaceAll("_", " ")]) : refs;
  if (field.type === "enum" || field.type === "ref") {
    if (op === "in") {
      return (
        <Select id={id} multiple className="min-h-20" value={Array.isArray(value) ? (value as string[]) : []} onChange={(e) => onChange(Array.from(e.target.selectedOptions).map((o) => o.value))}>
          {choices.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
        </Select>
      );
    }
    return (
      <Select id={id} value={(value as string) ?? ""} onChange={(e) => onChange(e.target.value)}>
        <option value="">Choose…</option>
        {choices.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
      </Select>
    );
  }
  if (field.type === "number") return <Input id={id} type="number" value={(value as number | undefined) ?? ""} onChange={(e) => onChange(e.target.value === "" ? null : Number(e.target.value))} />;
  if (field.type === "date") return <Input id={id} type="date" value={(value as string) ?? ""} onChange={(e) => onChange(e.target.value)} />;
  return <Input id={id} maxLength={200} value={(value as string) ?? ""} onChange={(e) => onChange(e.target.value)} />;
}

function Builder({ source, def, setDef }: { source: RbSource; def: RbDefinition; setDef: (d: RbDefinition) => void }) {
  const fields = source.fields.filter((f) => f.available);
  const grouped = def.group_by.length > 0 || def.aggregations.length > 0;
  const field = (id: string) => source.fields.find((f) => f.id === id);
  const outputKeys: [string, string][] = grouped
    ? [...def.group_by.map((g, i) => [`group:${i}`, field(g.field)?.label ?? g.field] as [string, string]), ...def.aggregations.map((a, i) => [`agg:${i}`, `${AGG_LABELS[a.fn]}${a.field ? ` of ${field(a.field)?.label}` : ""}`] as [string, string])]
    : def.fields.map((f) => [f, field(f)?.label ?? f]);
  return (
    <div className="space-y-5">
      <fieldset>
        <legend className="mb-2 text-sm font-medium text-slate-700">Layout</legend>
        <div className="flex flex-wrap gap-4 text-sm">
          <label className="flex items-center gap-2"><input type="radio" name="rb-mode" checked={!grouped} onChange={() => setDef({ ...def, group_by: [], aggregations: [], sort: [], chart: "table" })} /> List of records</label>
          <label className="flex items-center gap-2"><input type="radio" name="rb-mode" checked={grouped} onChange={() => setDef({ ...def, fields: [], sort: [], aggregations: [{ fn: "count" }] })} /> Groups and totals</label>
        </div>
      </fieldset>
      {!grouped ? (
        <fieldset>
          <legend className="mb-2 text-sm font-medium text-slate-700">Columns</legend>
          <div className="grid gap-1 sm:grid-cols-2">
            {source.fields.map((f) => (
              <label key={f.id} className={`flex items-center gap-2 text-sm ${f.available ? "" : "text-slate-400"}`}>
                <input
                  type="checkbox"
                  disabled={!f.available}
                  checked={def.fields.includes(f.id)}
                  onChange={(e) => setDef({ ...def, fields: e.target.checked ? [...def.fields, f.id] : def.fields.filter((x) => x !== f.id), sort: [] })}
                />
                {f.label}
                {f.sensitivity !== "standard" && <Badge tone={f.available ? "amber" : "gray"}>{f.sensitivity === "compensation" ? "Salary" : "Personal"}</Badge>}
                {!f.available && <span className="text-xs">(restricted)</span>}
              </label>
            ))}
          </div>
        </fieldset>
      ) : (
        <div className="grid gap-4 sm:grid-cols-2">
          <fieldset className="space-y-2">
            <legend className="mb-1 text-sm font-medium text-slate-700">Group by</legend>
            {def.group_by.map((g, i) => (
              <div key={i} className="flex gap-2">
                <Select aria-label={`Group ${i + 1}`} value={g.field} onChange={(e) => setDef({ ...def, group_by: def.group_by.map((x, n) => (n === i ? { field: e.target.value, bucket: "none" } : x)), sort: [] })}>
                  {fields.filter((f) => f.groupable).map((f) => <option key={f.id} value={f.id}>{f.label}</option>)}
                </Select>
                {field(g.field)?.type === "date" && (
                  <Select aria-label={`Group ${i + 1} by period`} value={g.bucket} onChange={(e) => setDef({ ...def, group_by: def.group_by.map((x, n) => (n === i ? { ...x, bucket: e.target.value as "none" } : x)) })}>
                    <option value="none">Day</option><option value="month">Month</option><option value="year">Year</option>
                  </Select>
                )}
                <Button variant="ghost" aria-label={`Remove group ${i + 1}`} onClick={() => setDef({ ...def, group_by: def.group_by.filter((_, n) => n !== i), sort: [] })}><Trash2 className="size-4" aria-hidden="true" /></Button>
              </div>
            ))}
            {def.group_by.length < 2 && <Button variant="secondary" onClick={() => setDef({ ...def, group_by: [...def.group_by, { field: fields.find((f) => f.groupable)?.id ?? "", bucket: "none" }], sort: [] })}><Plus className="size-4" aria-hidden="true" /> Add group</Button>}
          </fieldset>
          <fieldset className="space-y-2">
            <legend className="mb-1 text-sm font-medium text-slate-700">Totals</legend>
            {def.aggregations.map((a, i) => {
              const options = a.fn === "count" ? [{ id: "", label: "Records" }, ...fields] : fields.filter((f) => f.aggregations.includes(a.fn));
              return (
                <div key={i} className="flex gap-2">
                  <Select aria-label={`Total ${i + 1} function`} value={a.fn} onChange={(e) => setDef({ ...def, aggregations: def.aggregations.map((x, n) => (n === i ? { fn: e.target.value, field: e.target.value === "count" ? null : fields.find((f) => f.aggregations.includes(e.target.value))?.id } : x)), sort: [] })}>
                    {Object.entries(AGG_LABELS).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                  </Select>
                  <Select aria-label={`Total ${i + 1} field`} value={a.field ?? ""} onChange={(e) => setDef({ ...def, aggregations: def.aggregations.map((x, n) => (n === i ? { ...x, field: e.target.value || null } : x)) })}>
                    {options.map((f) => <option key={f.id} value={f.id}>{f.label}</option>)}
                  </Select>
                  <Button variant="ghost" aria-label={`Remove total ${i + 1}`} onClick={() => setDef({ ...def, aggregations: def.aggregations.filter((_, n) => n !== i), sort: [] })}><Trash2 className="size-4" aria-hidden="true" /></Button>
                </div>
              );
            })}
            {def.aggregations.length < 5 && <Button variant="secondary" onClick={() => setDef({ ...def, aggregations: [...def.aggregations, { fn: "count" }] })}><Plus className="size-4" aria-hidden="true" /> Add total</Button>}
          </fieldset>
        </div>
      )}
      <fieldset className="space-y-2">
        <legend className="mb-1 text-sm font-medium text-slate-700">Filters</legend>
        {def.filters.map((flt, i) => {
          const f = field(flt.field) ?? fields[0];
          const set = (patch: Partial<typeof flt>) => setDef({ ...def, filters: def.filters.map((x, n) => (n === i ? { ...x, ...patch } : x)) });
          return (
            <div key={i} className="grid gap-2 sm:grid-cols-[1fr_9rem_1fr_auto]">
              <Select aria-label={`Filter ${i + 1} field`} value={flt.field} onChange={(e) => { const nf = field(e.target.value)!; set({ field: nf.id, op: nf.operators[0], value: null }); }}>
                {fields.map((x) => <option key={x.id} value={x.id}>{x.label}</option>)}
              </Select>
              <Select aria-label={`Filter ${i + 1} operator`} value={flt.op} onChange={(e) => set({ op: e.target.value, value: null })}>
                {f.operators.map((o) => <option key={o} value={o}>{OP_LABELS[o] ?? o}</option>)}
              </Select>
              <FilterValue id={`rb-fv-${i}`} field={f} op={flt.op} value={flt.value} onChange={(v) => set({ value: v })} />
              <Button variant="ghost" aria-label={`Remove filter ${i + 1}`} onClick={() => setDef({ ...def, filters: def.filters.filter((_, n) => n !== i) })}><Trash2 className="size-4" aria-hidden="true" /></Button>
            </div>
          );
        })}
        {def.filters.length < 10 && fields.length > 0 && <Button variant="secondary" onClick={() => setDef({ ...def, filters: [...def.filters, { field: fields[0].id, op: fields[0].operators[0], value: null }] })}><Plus className="size-4" aria-hidden="true" /> Add filter</Button>}
      </fieldset>
      {source.date_field && (
        <div className="grid gap-3 sm:grid-cols-3">
          <Field label={`Period (${field(source.date_field)?.label})`} htmlFor="rb-period" hint={source.max_days ? `Required; at most ${source.max_days} days.` : undefined}>
            <Select id="rb-period" value={def.date_range?.period ?? ""} onChange={(e) => setDef({ ...def, date_range: e.target.value ? { period: e.target.value } : null })}>
              {!source.max_days && <option value="">Any time</option>}
              {Object.entries(PERIODS).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </Select>
          </Field>
          {def.date_range?.period === "custom" && (
            <>
              <Field label="From" htmlFor="rb-start"><Input id="rb-start" type="date" value={def.date_range.start ?? ""} onChange={(e) => setDef({ ...def, date_range: { ...def.date_range!, start: e.target.value } })} /></Field>
              <Field label="To" htmlFor="rb-end"><Input id="rb-end" type="date" value={def.date_range.end ?? ""} onChange={(e) => setDef({ ...def, date_range: { ...def.date_range!, end: e.target.value } })} /></Field>
            </>
          )}
        </div>
      )}
      <div className="grid gap-3 sm:grid-cols-3">
        <Field label="Sort by" htmlFor="rb-sort">
          <Select id="rb-sort" value={def.sort[0]?.key ?? ""} onChange={(e) => setDef({ ...def, sort: e.target.value ? [{ key: e.target.value, direction: def.sort[0]?.direction ?? "asc" }] : [] })}>
            <option value="">Default</option>
            {outputKeys.map(([k, l]) => <option key={k} value={k}>{l}</option>)}
          </Select>
        </Field>
        <Field label="Direction" htmlFor="rb-dir">
          <Select id="rb-dir" disabled={!def.sort.length} value={def.sort[0]?.direction ?? "asc"} onChange={(e) => setDef({ ...def, sort: def.sort.map((s) => ({ ...s, direction: e.target.value as "asc" | "desc" })) })}>
            <option value="asc">Ascending</option><option value="desc">Descending</option>
          </Select>
        </Field>
        <Field label="Show as" htmlFor="rb-chart" hint={grouped ? "Charts need one group (a line chart a date group); a KPI needs one total and no group." : "Lists show as a table."}>
          <Select id="rb-chart" value={def.chart} onChange={(e) => setDef({ ...def, chart: e.target.value as Chart })}>
            {(Object.keys(CHARTS) as Chart[]).filter((c) => grouped || c === "table").map((c) => <option key={c} value={c}>{CHARTS[c]}</option>)}
          </Select>
        </Field>
      </div>
    </div>
  );
}

function ShareDialog({ report, onClose }: { report: CustomReport; onClose: () => void }) {
  const qc = useQueryClient();
  const roles = useQuery({ queryKey: ["roles", "list"], queryFn: rolesApi.list });
  const [ids, setIds] = useState<number[]>(report.shared_role_ids);
  const share = useMutation({
    mutationFn: () => reportBuilderApi.share(report.id, ids.length ? "shared" : "private", ids),
    onSuccess: () => (qc.invalidateQueries({ queryKey: ["report-builder"] }), toast(ids.length ? "Shared with the chosen roles." : "The report is private again."), onClose()),
    onError: (e) => toast(errorMessage(e, "Sharing failed"), "error"),
  });
  return (
    <Dialog title={`Share “${report.name}”`} description="Only people with these roles see the report, and each of them still sees only data their own permissions allow." onClose={onClose}>
      {roles.isLoading ? <LoadingState /> : roles.error ? <ErrorState error={roles.error} /> : (
        <fieldset className="space-y-1">
          <legend className="sr-only">Roles</legend>
          {roles.data!.map((r) => (
            <label key={r.id} className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={ids.includes(r.id)} onChange={(e) => setIds(e.target.checked ? [...ids, r.id] : ids.filter((x) => x !== r.id))} /> {r.name}
            </label>
          ))}
        </fieldset>
      )}
      <div className="mt-6 flex justify-end gap-3">
        <Button variant="secondary" onClick={onClose}>Cancel</Button>
        <Button loading={share.isPending} onClick={() => share.mutate()}>{ids.length ? "Share" : "Make private"}</Button>
      </div>
    </Dialog>
  );
}

export function ReportBuilderPage() {
  const qc = useQueryClient();
  const { can } = useAuth();
  const sources = useQuery({ queryKey: ["report-builder", "sources"], queryFn: reportBuilderApi.sources });
  const reports = useQuery({ queryKey: ["report-builder", "reports"], queryFn: reportBuilderApi.list });
  const [runsPage, setRunsPage] = useState(1);
  const runs = useQuery({
    queryKey: ["report-builder", "exports", runsPage],
    queryFn: () => reportBuilderApi.exports(runsPage),
    refetchInterval: (q) => (q.state.data?.items.some((r) => r.status === "queued" || r.status === "running") ? 3000 : false),
  });
  const [def, setDef] = useState<RbDefinition>(empty());
  const [name, setName] = useState("");
  const [current, setCurrent] = useState<CustomReport | null>(null);
  const [sharing, setSharing] = useState<CustomReport | null>(null);
  const [deleting, setDeleting] = useState<CustomReport | null>(null);
  const builder = can(Perm.REPORTS_BUILD);
  const source = sources.data?.find((s) => s.key === def.source);
  const editing = !current || current.can_edit;
  const preview = useMutation({ mutationFn: () => reportBuilderApi.preview(def), onError: (e) => toast(errorMessage(e, "Preview failed"), "error") });
  const runSaved = useMutation({ mutationFn: (id: string) => reportBuilderApi.run(id), onError: (e) => toast(errorMessage(e, "The report could not run"), "error") });
  const refresh = () => qc.invalidateQueries({ queryKey: ["report-builder"] });
  const save = useMutation({
    mutationFn: () => reportBuilderApi.save({ name: name.trim(), definition: def }, current?.can_edit ? current.id : undefined),
    onSuccess: (r) => (setCurrent(r), refresh(), toast("Report saved.")),
    onError: (e) => toast(errorMessage(e, "The report could not be saved"), "error"),
  });
  const exportRun = useMutation({
    mutationFn: (id: string) => reportBuilderApi.export(id),
    onSuccess: () => (refresh(), toast("Export queued. You will be notified when it is ready.")),
    onError: (e) => toast(errorMessage(e, "Export failed"), "error"),
  });
  const clone = useMutation({ mutationFn: reportBuilderApi.clone, onSuccess: (r) => (refresh(), open(r), toast("Copied to your reports.")), onError: (e) => toast(errorMessage(e, "Copy failed"), "error") });
  const remove = useMutation({
    mutationFn: (id: string) => reportBuilderApi.remove(id),
    onSuccess: () => (refresh(), setDeleting(null), setCurrent(null), setDef(empty()), toast("Report deleted.")),
    onError: (e) => toast(errorMessage(e, "Delete failed"), "error"),
  });
  function open(r: CustomReport) {
    setCurrent(r);
    setDef(r.definition);
    setName(r.name);
    preview.reset();
    runSaved.mutate(r.id);
  }
  const result = runSaved.data && current && !preview.data ? runSaved.data : preview.data;
  return (
    <>
      <PageHeader
        title="Custom reports"
        description="Build reports from approved fields. Every preview and export reads data with the viewer's own permissions; salary fields need salary access."
        actions={builder && <Button variant="secondary" onClick={() => (setCurrent(null), setDef(empty()), setName(""), preview.reset(), runSaved.reset())}><Plus className="size-4" aria-hidden="true" /> New report</Button>}
      />
      {sources.isLoading ? <LoadingState /> : sources.error ? <ErrorState error={sources.error} /> : (
        <div className="grid gap-6 lg:grid-cols-3">
          <div className="min-w-0 space-y-6 lg:col-span-2">
            {(builder || current) && (
              <Card title={current ? current.name : "Build a report"}>
                <div className="space-y-4">
                  {current && !current.can_edit && <Alert tone="green">Shared with you by {current.owner ?? "a colleague"}. Copy it to change it.</Alert>}
                  <Field label="Data" htmlFor="rb-source">
                    <Select id="rb-source" disabled={!!current || !builder} value={def.source} onChange={(e) => (setDef(empty(e.target.value)), preview.reset())}>
                      <option value="">Choose data…</option>
                      {sources.data!.map((s) => <option key={s.key} value={s.key} disabled={!s.available}>{s.label}{!s.available ? (s.reason === "not_in_plan" ? " (not in plan)" : " (no access)") : ""}</option>)}
                    </Select>
                  </Field>
                  {source && (
                    <>
                      <p className="text-sm text-slate-600">{source.description}</p>
                      {editing && builder ? <Builder source={source} def={def} setDef={(d) => (setDef(d), preview.reset())} /> : null}
                      <div className="flex flex-wrap gap-2 border-t border-slate-100 pt-4">
                        {builder && editing && <Button variant="secondary" loading={preview.isPending} onClick={() => preview.mutate()}>Preview</Button>}
                        {current && can(Perm.REPORTS_EXPORT) && <Button variant="secondary" loading={exportRun.isPending} onClick={() => exportRun.mutate(current.id)}><Download className="size-4" aria-hidden="true" /> Export CSV</Button>}
                        {current && builder && <Button variant="ghost" onClick={() => clone.mutate(current.id)}><Copy className="size-4" aria-hidden="true" /> Copy</Button>}
                        {current?.can_edit && can(Perm.REPORTS_SHARE) && <Button variant="ghost" onClick={() => setSharing(current)}><Share2 className="size-4" aria-hidden="true" /> Share</Button>}
                        {current?.can_edit && <Button variant="ghost" onClick={() => setDeleting(current)}><Trash2 className="size-4" aria-hidden="true" /> Delete</Button>}
                      </div>
                      {builder && editing && (
                        <div className="grid gap-3 sm:grid-cols-[1fr_auto] sm:items-end">
                          <Field label="Report name" htmlFor="rb-name"><Input id="rb-name" maxLength={120} value={name} onChange={(e) => setName(e.target.value)} /></Field>
                          <Button disabled={name.trim().length < 3} loading={save.isPending} onClick={() => save.mutate()}><Save className="size-4" aria-hidden="true" /> {current ? "Save changes" : "Save"}</Button>
                        </div>
                      )}
                    </>
                  )}
                </div>
              </Card>
            )}
            {(preview.isPending || runSaved.isPending) && <LoadingState label="Running the report…" />}
            {result && (
              <Card title="Results" className="overflow-hidden [&>div:last-child]:p-0">
                {result.range_start && <p className="px-4 pt-3 text-xs text-slate-500">{formatDate(result.range_start)} – {formatDate(result.range_end)}</p>}
                <ResultView result={result} />
                {result.truncated && <p className="px-4 py-3 text-xs text-slate-500">Showing the first rows only. Export for everything.</p>}
              </Card>
            )}
          </div>
          <div className="space-y-6">
            <Card title="Reports">
              {reports.isLoading ? <LoadingState /> : !reports.data?.length ? <EmptyState title="No reports yet" description="Reports are private until you share them." /> : (
                <ul className="divide-y divide-slate-100">
                  {reports.data.map((r) => (
                    <li key={r.id} className="py-2">
                      <button type="button" className="text-left text-sm font-medium text-brand-700 hover:underline" onClick={() => open(r)}>{r.name}</button>
                      <p className="flex flex-wrap items-center gap-1 text-xs text-slate-500">
                        {r.source_label} · {CHARTS[r.chart]}
                        {r.visibility === "shared" && <Badge tone="indigo">Shared</Badge>}
                        {!r.is_owner && <span>· by {r.owner}</span>}
                      </p>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
            <Card title="My exports" className="overflow-hidden [&>div:last-child]:p-0">
              {runs.isLoading ? <TableSkeleton rows={3} /> : !runs.data?.items.length ? <EmptyState title="No exports yet" /> : (
                <>
                  <ul className="divide-y divide-slate-100">
                    {runs.data.items.map((r: ReportRun) => (
                      <li key={r.id} className="flex items-start justify-between gap-2 px-4 py-3 text-sm">
                        <div>
                          <p>{r.report_title}</p>
                          <p className="text-xs text-slate-500">{formatDateTime(r.created_at)}{r.row_count != null && ` · ${r.row_count} rows`}</p>
                          {r.error && <p className="text-xs text-danger">{r.error}</p>}
                        </div>
                        <div className="flex flex-col items-end gap-1">
                          <StatusPill status={r.status} map={RUN_STATUS} />
                          {r.downloadable && <Button variant="ghost" onClick={() => reportBuilderApi.download(r).catch((e) => toast(errorMessage(e, "Download failed"), "error"))}>Download</Button>}
                        </div>
                      </li>
                    ))}
                  </ul>
                  <Pagination page={runsPage} pages={runs.data.pages} total={runs.data.total} pageSize={25} onPageChange={setRunsPage} />
                </>
              )}
              <p className="px-4 pb-3 text-xs text-slate-500">Files expire after a few days and can be downloaded only by you.</p>
            </Card>
          </div>
        </div>
      )}
      {sharing && <ShareDialog report={sharing} onClose={() => setSharing(null)} />}
      {deleting && (
        <ConfirmDialog title={`Delete “${deleting.name}”?`} confirmLabel="Delete" busy={remove.isPending} onConfirm={() => remove.mutate(deleting.id)} onCancel={() => setDeleting(null)}>
          People it is shared with lose access. Exports already made stay in their history.
        </ConfirmDialog>
      )}
    </>
  );
}
