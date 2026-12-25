import { useQuery } from "@tanstack/react-query";
import clsx from "clsx";
import { Info } from "lucide-react";
import { useState } from "react";
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis, type TooltipContentProps } from "recharts";

import { analyticsApi } from "@/api/strength";
import { Alert, Card, ErrorState, Field, Input, LoadingState, PageHeader, Select, StatTile } from "@/components/ui";
import { useOrgOptions } from "@/features/strength/shared";
import type { AnalyticsSection, GroupCount, PeopleAnalytics } from "@/types/strength";
import { downloadCsv, formatDate, formatMoney, formatNumber } from "@/utils/format";

const SERIES = "var(--color-series-1)";
const GRID = "var(--color-chart-grid)";
const AXIS_TEXT = { fill: "#52514e", fontSize: 12 };

const REASONS: Record<string, string> = {
  no_permission: "You do not have permission to see this module's figures.",
  not_in_plan: "This module is not in your company's plan.",
};

function ViewToggle({ title, view, setView }: { title: string; view: "chart" | "table"; setView: (v: "chart" | "table") => void }) {
  return (
    <div className="flex rounded-lg ring-1 ring-slate-200" role="group" aria-label={`${title} view`}>
      {(["chart", "table"] as const).map((v) => (
        <button
          key={v}
          type="button"
          aria-pressed={view === v}
          onClick={() => setView(v)}
          className={clsx("px-2.5 py-1 text-xs font-medium capitalize first:rounded-l-lg last:rounded-r-lg", view === v ? "bg-slate-900 text-white" : "text-slate-600 hover:bg-slate-50")}
        >
          {v}
        </button>
      ))}
    </div>
  );
}

/** Horizontal bars (one series). Hidden small groups show "fewer than N" and no bar. */
function GroupBars({ title, rows, min, unit = "employees", definition, exportName }: { title: string; rows: GroupCount[]; min: number; unit?: string; definition?: string; exportName: string }) {
  const [view, setView] = useState<"chart" | "table">("chart");
  const max = Math.max(1, ...rows.map((r) => r.count ?? 0));
  const value = (r: GroupCount) => (r.count == null ? `fewer than ${min}` : formatNumber(r.count));
  return (
    <Card
      title={title}
      actions={
        <>
          <ViewToggle title={title} view={view} setView={setView} />
          <button type="button" className="text-xs font-medium text-brand-700 hover:underline" onClick={() => downloadCsv(`${exportName}.csv`, [["Group", unit], ...rows.map((r) => [r.label, r.count == null ? `<${min}` : r.count])])}>
            CSV
          </button>
        </>
      }
    >
      {definition && <p className="mb-3 text-xs text-slate-500">{definition}</p>}
      {!rows.length ? (
        <p className="text-sm text-slate-500">No data for this period.</p>
      ) : view === "table" ? (
        <table className="min-w-full text-sm">
          <thead><tr><th scope="col" className="py-1 text-left text-xs text-slate-500">Group</th><th scope="col" className="py-1 text-right text-xs text-slate-500">{unit}</th></tr></thead>
          <tbody>{rows.map((r) => <tr key={r.label} className="border-t border-slate-100"><td className="py-1.5">{r.label}</td><td className="py-1.5 text-right tabular-nums">{value(r)}</td></tr>)}</tbody>
        </table>
      ) : (
        <ul className="space-y-2">
          {rows.map((r) => (
            <li key={r.label} className="grid grid-cols-[minmax(6rem,10rem)_1fr_auto] items-center gap-3 text-sm" title={`${r.label}: ${value(r)}`}>
              <span className="truncate text-slate-700">{r.label}</span>
              <span className="h-3 rounded-sm bg-slate-100">
                {r.count != null && <span className="block h-3 rounded-r-[4px] rounded-l-sm" style={{ width: `${(100 * r.count) / max}%`, background: SERIES }} />}
              </span>
              <span className={clsx("tabular-nums", r.count == null ? "text-xs text-slate-500 italic" : "text-slate-900")}>{value(r)}</span>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

function HeadcountTooltip({ active, payload }: TooltipContentProps) {
  if (!active || !payload?.length) return null;
  const p = payload[0]!.payload as { month: string; headcount: number };
  return (
    <div className="rounded-lg bg-white px-3 py-2 text-sm shadow-lg ring-1 ring-slate-200">
      <p className="font-medium text-slate-900">{p.month}</p>
      <p className="text-slate-600">Headcount: <span className="font-semibold text-slate-900">{formatNumber(p.headcount)}</span></p>
    </div>
  );
}

function HeadcountTrend({ section }: { section: AnalyticsSection }) {
  const [view, setView] = useState<"chart" | "table">("chart");
  const series = (section.data.series as { month: string; headcount: number }[]) ?? [];
  return (
    <Card title="Headcount at month end" actions={<ViewToggle title="Headcount" view={view} setView={setView} />}>
      <p className="mb-3 text-xs text-slate-500">{section.definition}</p>
      {view === "table" ? (
        <table className="min-w-full text-sm">
          <thead><tr><th scope="col" className="py-1 text-left text-xs text-slate-500">Month</th><th scope="col" className="py-1 text-right text-xs text-slate-500">Headcount</th></tr></thead>
          <tbody>{series.map((r) => <tr key={r.month} className="border-t border-slate-100"><td className="py-1.5">{r.month}</td><td className="py-1.5 text-right tabular-nums">{formatNumber(r.headcount)}</td></tr>)}</tbody>
        </table>
      ) : (
        <div className="h-64" role="img" aria-label={`Headcount from ${series[0]?.month} to ${series.at(-1)?.month}`}>
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={series} margin={{ top: 8, right: 16, bottom: 0, left: 0 }}>
              <CartesianGrid stroke={GRID} vertical={false} />
              <XAxis dataKey="month" tick={AXIS_TEXT} tickLine={false} axisLine={{ stroke: GRID }} />
              <YAxis tick={AXIS_TEXT} tickLine={false} axisLine={false} allowDecimals={false} width={40} />
              <Tooltip content={(p) => <HeadcountTooltip {...p} />} cursor={{ stroke: GRID }} />
              <Line type="monotone" dataKey="headcount" stroke={SERIES} strokeWidth={2} dot={{ r: 4, fill: SERIES, stroke: "white", strokeWidth: 2 }} activeDot={{ r: 5 }} />
            </LineChart>
          </ResponsiveContainer>
        </div>
      )}
    </Card>
  );
}

type AttritionMonth = { month: string; opening: number; closing: number; average: number; rate_pct: number | null; suppressed: boolean };
type Retention = { cohort_date: string; cohort: number | null; retained: number | null; rate_pct: number | null; suppressed: boolean };

const pct = (v: unknown) => (v == null ? "—" : `${Number(v).toFixed(2)}%`);

function Attrition({ section, min }: { section: AnalyticsSection; min: number }) {
  const d = section.data as { monthly: AttritionMonth[]; months: number; exits: number; period_rate_pct: number | null; annualised_rate_pct: number | null; retention: Retention };
  const r = d.retention;
  return (
    <Card
      title={section.title}
      actions={
        <button type="button" className="text-xs font-medium text-brand-700 hover:underline" onClick={() => downloadCsv("attrition.csv", [["Month", "Opening", "Closing", "Average", "Attrition %"], ...d.monthly.map((m) => [m.month, m.opening, m.closing, m.average, m.rate_pct ?? (m.suppressed ? `hidden (<${min} exits)` : "")])])}>
          CSV
        </button>
      }
    >
      <p className="mb-3 text-xs text-slate-500">{section.definition}</p>
      <div className="mb-4 grid gap-4 sm:grid-cols-3">
        <StatTile label={`Attrition (${d.months} month${d.months === 1 ? "" : "s"})`} value={pct(d.period_rate_pct)} hint={`${formatNumber(d.exits)} exit(s)`} />
        <StatTile label="Annualised attrition" value={pct(d.annualised_rate_pct)} hint="Straight-line projection" />
        <StatTile
          label="Retention"
          value={r.suppressed ? `Hidden` : pct(r.rate_pct)}
          hint={r.suppressed ? `Group smaller than ${min} or too few leavers` : `${formatNumber(r.retained ?? 0)} of ${formatNumber(r.cohort ?? 0)} employed on ${formatDate(r.cohort_date)}`}
        />
      </div>
      <div className="overflow-x-auto">
        <table className="min-w-full text-sm">
          <caption className="sr-only">Monthly attrition</caption>
          <thead>
            <tr>
              {["Month", "Opening", "Closing", "Attrition"].map((h, i) => (
                <th key={h} scope="col" className={clsx("py-1 text-xs text-slate-500", i ? "text-right" : "text-left")}>{h}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {d.monthly.map((m) => (
              <tr key={m.month} className="border-t border-slate-100">
                <td className="py-1.5">{m.month}</td>
                <td className="py-1.5 text-right tabular-nums">{formatNumber(m.opening)}</td>
                <td className="py-1.5 text-right tabular-nums">{formatNumber(m.closing)}</td>
                <td className={clsx("py-1.5 text-right tabular-nums", m.suppressed && "text-xs text-slate-500 italic")}>{m.suppressed ? `hidden (<${min} exits)` : pct(m.rate_pct)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

function Unavailable({ section }: { section: AnalyticsSection }) {
  return (
    <Card title={section.title}>
      <p className="flex items-start gap-2 text-sm text-slate-500"><Info className="mt-0.5 size-4 shrink-0" aria-hidden="true" /> {REASONS[section.reason ?? ""] ?? "Not available."}</p>
    </Card>
  );
}

function Sections({ data }: { data: PeopleAnalytics }) {
  const s = Object.fromEntries(data.sections.map((x) => [x.key, x]));
  const min = data.min_group_size;
  const months = (rows: { month: string; count: number | null }[]) => rows.map((r) => ({ label: r.month, count: r.count }));
  const onb = s.onboarding?.data as Record<string, number | null> | undefined;
  return (
    <div className="space-y-6">
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatTile label="Headcount" value={formatNumber(data.headcount)} hint={`On ${formatDate(data.end)}`} />
        <StatTile label="Joiners" value={formatNumber(Number(s.movement?.data.total_joiners ?? 0))} hint="In the period" />
        <StatTile label="Exits" value={formatNumber(Number(s.movement?.data.total_exits ?? 0))} hint="Recorded exit dates in the period" />
        <StatTile label="Onboarding completed on time" value={onb?.on_time_rate == null ? "—" : `${onb.on_time_rate}%`} hint={onb?.completed ? `Of ${onb.completed} completed` : "None completed"} />
      </div>
      {data.data_quality.exited_without_exit_date > 0 && (
        <Alert tone="red">
          {data.data_quality.exited_without_exit_date} employee(s) are marked exited without a completed offboarding, so their exit date is unknown. They are left out of trends rather than guessed.
        </Alert>
      )}
      {s.headcount_trend && <HeadcountTrend section={s.headcount_trend} />}
      {s.movement && (
        <div className="grid gap-6 lg:grid-cols-2">
          <GroupBars title="Joiners by month" rows={months(s.movement.data.joiners as { month: string; count: number | null }[])} min={min} definition={s.movement.definition} exportName="joiners" />
          <GroupBars title="Exits by month" rows={months(s.movement.data.exits as { month: string; count: number | null }[])} min={min} exportName="exits" />
        </div>
      )}
      {s.attrition && <Attrition section={s.attrition} min={min} />}
      {s.breakdown && (
        <div className="grid gap-6 lg:grid-cols-3">
          <GroupBars title="By department" rows={s.breakdown.data.by_department as GroupCount[]} min={min} definition={s.breakdown.definition} exportName="by-department" />
          <GroupBars title="By location" rows={s.breakdown.data.by_location as GroupCount[]} min={min} exportName="by-location" />
          <GroupBars title="By employment type" rows={(s.breakdown.data.by_employment_type as GroupCount[]).map((r) => ({ ...r, label: r.label.replace("_", "-") }))} min={min} exportName="by-type" />
        </div>
      )}
      <div className="grid gap-6 lg:grid-cols-2">
        {s.tenure && <GroupBars title="Tenure" rows={s.tenure.data.buckets as GroupCount[]} min={min} definition={s.tenure.definition} exportName="tenure" />}
        {s.onboarding && (
          <Card title="Onboarding">
            <p className="mb-3 text-xs text-slate-500">{s.onboarding.definition}</p>
            <dl className="grid grid-cols-2 gap-3 text-sm">
              <div><dt className="text-slate-500">Started</dt><dd className="text-lg font-semibold tabular-nums">{onb?.started ?? 0}</dd></div>
              <div><dt className="text-slate-500">Completed</dt><dd className="text-lg font-semibold tabular-nums">{onb?.completed ?? 0}</dd></div>
              <div><dt className="text-slate-500">Still open</dt><dd className="text-lg font-semibold tabular-nums">{onb?.open ?? 0}</dd></div>
              <div><dt className="text-slate-500">Average days to complete</dt><dd className="text-lg font-semibold tabular-nums">{onb?.average_days_to_complete ?? "—"}</dd></div>
            </dl>
          </Card>
        )}
      </div>
      <div className="grid gap-6 lg:grid-cols-2">
        {s.leave && (s.leave.available ? (
          <GroupBars
            title="Leave days taken by type"
            unit="days"
            rows={(s.leave.data.by_type as { label: string; days: string | null; count: number | null; suppressed: boolean }[]).map((r) => ({ label: r.label, count: r.days == null ? null : Number(r.days) }))}
            min={min}
            definition={`${s.leave.definition} Types used by fewer than ${min} people are hidden.`}
            exportName="leave-by-type"
          />
        ) : <Unavailable section={s.leave} />)}
        {s.attendance && (s.attendance.available ? (
          <GroupBars
            title="Attendance rate by month"
            unit="% present"
            rows={(s.attendance.data.series as { month: string; present_rate: number | null }[]).map((r) => ({ label: r.month, count: r.present_rate }))}
            min={min}
            definition={s.attendance.definition}
            exportName="attendance-rate"
          />
        ) : <Unavailable section={s.attendance} />)}
        {s.overtime && (s.overtime.available ? (
          <GroupBars title="Approved overtime (hours) by month" unit="hours" rows={(s.overtime.data.series as { month: string; hours: number | null }[]).map((r) => ({ label: r.month, count: r.hours }))} min={min} definition={s.overtime.definition} exportName="overtime" />
        ) : <Unavailable section={s.overtime} />)}
        {s.expenses && (s.expenses.available ? (
          <Card title="Expenses">
            <p className="mb-3 text-xs text-slate-500">{s.expenses.definition}</p>
            <table className="min-w-full text-sm">
              <thead><tr><th scope="col" className="py-1 text-left text-xs text-slate-500">Month</th><th scope="col" className="py-1 text-right text-xs text-slate-500">Approved</th><th scope="col" className="py-1 text-right text-xs text-slate-500">Reimbursed</th></tr></thead>
              <tbody>
                {(s.expenses.data.series as { month: string; currency: string; approved_amount: string; reimbursed_amount: string }[]).map((r) => (
                  <tr key={`${r.month}-${r.currency}`} className="border-t border-slate-100">
                    <td className="py-1.5">{r.month}</td>
                    <td className="py-1.5 text-right tabular-nums">{formatMoney(r.approved_amount, r.currency)}</td>
                    <td className="py-1.5 text-right tabular-nums">{formatMoney(r.reimbursed_amount, r.currency)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>
        ) : <Unavailable section={s.expenses} />)}
        {s.assets && (s.assets.available ? (
          <GroupBars title="Assets by status" unit="assets" rows={Object.entries(s.assets.data.by_status as Record<string, number>).map(([k, v]) => ({ label: k.replace("_", " "), count: v }))} min={1} definition={s.assets.definition} exportName="assets" />
        ) : <Unavailable section={s.assets} />)}
      </div>
    </div>
  );
}

export function AnalyticsPage() {
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [departmentId, setDepartmentId] = useState("");
  const [locationId, setLocationId] = useState("");
  const { departments, locations } = useOrgOptions();
  const query = { start: start || undefined, end: end || undefined, department_id: departmentId || undefined, location_id: locationId || undefined };
  const data = useQuery({ queryKey: ["people-analytics", query], queryFn: () => analyticsApi.people(query) });
  return (
    <>
      <PageHeader
        title="People analytics"
        description="Descriptive, aggregated figures from your HR records. Nothing here scores or predicts individuals; decisions about people stay with people."
      />
      <Card className="mb-6">
        <div className="grid gap-3 sm:grid-cols-4">
          <Field label="From" htmlFor="pa-start"><Input id="pa-start" type="date" value={start} onChange={(e) => setStart(e.target.value)} /></Field>
          <Field label="To" htmlFor="pa-end"><Input id="pa-end" type="date" value={end} onChange={(e) => setEnd(e.target.value)} /></Field>
          <Field label="Department" htmlFor="pa-dept">
            <Select id="pa-dept" value={departmentId} onChange={(e) => setDepartmentId(e.target.value)}>
              <option value="">All departments</option>
              {departments.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
            </Select>
          </Field>
          <Field label="Location" htmlFor="pa-loc">
            <Select id="pa-loc" value={locationId} onChange={(e) => setLocationId(e.target.value)}>
              <option value="">All locations</option>
              {locations.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}
            </Select>
          </Field>
        </div>
        {data.data && (
          <p className="mt-3 text-xs text-slate-500">
            {formatDate(data.data.start)} – {formatDate(data.data.end)} · {data.data.timezone} · groups smaller than {data.data.min_group_size} are hidden · department and location are employees' current ones.
          </p>
        )}
      </Card>
      {data.isLoading ? (
        <LoadingState />
      ) : data.error || !data.data ? (
        <ErrorState error={data.error} onRetry={() => data.refetch()} />
      ) : data.data.headcount_hidden ? (
        <Card><p className="text-sm text-slate-600">Fewer than {data.data.min_group_size} employees match these filters, so no figures are shown to protect their privacy. Widen the filters.</p></Card>
      ) : (
        <Sections data={data.data} />
      )}
    </>
  );
}
