import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { recruitmentAnalyticsApi, type AnalyticsQuery, type DayStats } from "@/api/phase18";
import { Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, StatTile } from "@/components/ui";
import { formatNumber, todayIso } from "@/utils/format";

import { ExportButtons } from "./shared";

const days = (s: DayStats) => (s.count ? `${s.median_days} days` : "—");
const pct = (v: string | null) => (v == null ? "—" : `${v}%`);

function yearAgo(): string {
  const d = new Date();
  d.setFullYear(d.getFullYear() - 1);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

/** Recruitment analytics (Phase 18), computed from the company's real applications, stage events,
 * offers, interviews and requisitions. Hiring managers see their own requisitions only. */
export function RecruitmentAnalyticsPage() {
  const [q, setQ] = useState<AnalyticsQuery>({ from: yearAgo(), to: todayIso() });
  const rangeError = q.to < q.from ? "End before start" : undefined;
  const data = useQuery({ queryKey: ["recruitment-analytics", q], queryFn: () => recruitmentAnalyticsApi.get(q), enabled: !rangeError });
  const a = data.data;
  const max = a ? Math.max(1, a.applications.total, ...a.funnel.map((f) => f.count)) : 1;
  return (
    <div className="space-y-6">
      <PageHeader
        title="Recruitment analytics"
        description="Funnel, sources, time to hire and offers for applications received in the chosen range."
        actions={<ExportButtons path={(f) => recruitmentAnalyticsApi.exportPath(q, f)} name="recruitment-analytics" />}
      />
      <Card>
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <Field label="Applications from" htmlFor="ra-from">
            <Input id="ra-from" type="date" value={q.from} onChange={(e) => setQ({ ...q, from: e.target.value })} />
          </Field>
          <Field label="To" htmlFor="ra-to" error={rangeError}>
            <Input id="ra-to" type="date" value={q.to} aria-invalid={!!rangeError} onChange={(e) => setQ({ ...q, to: e.target.value })} />
          </Field>
        </div>
      </Card>
      {data.isLoading ? (
        <LoadingState />
      ) : data.isError ? (
        <ErrorState error={data.error} onRetry={() => void data.refetch()} />
      ) : (
        a && (
          <>
            <p className="text-xs text-slate-500">
              {a.scope === "my_requisitions" ? "Showing your requisitions only. " : ""}
              {a.note}
            </p>
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <StatTile label="Applications" value={a.applications.total} hint={`${a.applications.active} active · ${a.applications.rejected} rejected`} />
              <StatTile label="Hired" value={a.applications.hired} />
              <StatTile label="Median time to hire" value={days(a.time_to_hire)} hint={a.time_to_hire.count ? `Average ${a.time_to_hire.average_days} days · ${a.time_to_hire.count} hires` : "No hires in range"} />
              <StatTile label="Offer acceptance" value={pct(a.offers.acceptance_rate_pct)} hint={`${a.offers.accepted} accepted · ${a.offers.declined} declined · ${a.offers.pending} pending`} />
            </div>
            {a.applications.total === 0 ? (
              <Card>
                <EmptyState title="No applications in this range" description="Choose a wider range, or check back once candidates apply." />
              </Card>
            ) : (
              <div className="grid gap-6 lg:grid-cols-2">
                <Card title="Hiring funnel">
                  <p className="mb-3 text-xs text-slate-500">Applications that reached each stage; conversion is from the previous stage.</p>
                  <table className="min-w-full text-sm">
                    <thead className="sr-only">
                      <tr>
                        <th>Stage</th>
                        <th>Applications</th>
                        <th>Conversion</th>
                      </tr>
                    </thead>
                    <tbody>
                      {a.funnel.map((f) => (
                        <tr key={f.key} title={`${f.label}: ${f.count} (${pct(f.conversion_pct)} of previous stage)`}>
                          <td className="w-32 py-1.5 pr-3 align-middle text-slate-700">{f.label}</td>
                          <td className="py-1.5 align-middle">
                            <div className="flex items-center gap-2">
                              <div className="h-3 rounded-r bg-brand-500" style={{ width: `${Math.max(f.count ? 2 : 0, (f.count / max) * 100)}%` }} aria-hidden="true" />
                              <span className="tabular-nums text-slate-900">{formatNumber(f.count)}</span>
                            </div>
                          </td>
                          <td className="w-16 py-1.5 text-right text-xs text-slate-500 tabular-nums">{pct(f.conversion_pct)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </Card>
                <Card title="Sources">
                  {!a.sources.length ? (
                    <EmptyState title="No sources recorded" />
                  ) : (
                    <table className="min-w-full text-sm">
                      <thead className="text-left text-xs text-slate-500">
                        <tr>
                          <th className="py-2 pr-3">Source</th>
                          <th className="pr-3 text-right">Applications</th>
                          <th className="pr-3 text-right">Hired</th>
                          <th className="text-right">Hire rate</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {a.sources.map((s) => (
                          <tr key={s.source}>
                            <td className="py-1.5 pr-3">{s.source.replaceAll("_", " ")}</td>
                            <td className="pr-3 text-right tabular-nums">{s.applications}</td>
                            <td className="pr-3 text-right tabular-nums">{s.hired}</td>
                            <td className="text-right tabular-nums">{pct(s.hire_rate_pct)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}
                </Card>
              </div>
            )}
            <div className="grid gap-6 lg:grid-cols-3">
              <Card title="Requisitions">
                <dl className="space-y-1 text-sm">
                  <div className="flex justify-between"><dt>Open</dt><dd className="tabular-nums">{a.requisitions.open}</dd></div>
                  <div className="flex justify-between"><dt>Open vacancies</dt><dd className="tabular-nums">{a.requisitions.open_vacancies}</dd></div>
                  <div className="flex justify-between"><dt>Median age of open requisitions</dt><dd>{days(a.requisitions.open_age)}</dd></div>
                  <div className="flex justify-between"><dt>Median time to fill</dt><dd>{days(a.time_to_fill)}</dd></div>
                </dl>
              </Card>
              <Card title="Interviews">
                <dl className="space-y-1 text-sm">
                  <div className="flex justify-between"><dt>Total</dt><dd className="tabular-nums">{a.interviews.total}</dd></div>
                  <div className="flex justify-between"><dt>Completed</dt><dd className="tabular-nums">{a.interviews.completed}</dd></div>
                  <div className="flex justify-between"><dt>No-shows</dt><dd className="tabular-nums">{a.interviews.no_show}</dd></div>
                  <div className="flex justify-between"><dt>Per hire</dt><dd className="tabular-nums">{a.interviews.per_hire ?? "—"}</dd></div>
                </dl>
              </Card>
              <Card title="Hires by department">
                {!a.hires_by_department.length ? (
                  <p className="text-sm text-slate-500">No hires in range.</p>
                ) : (
                  <ul className="space-y-1 text-sm">
                    {a.hires_by_department.map((d) => (
                      <li key={d.department_id ?? "none"} className="flex justify-between">
                        <span>{d.department}</span>
                        <span className="tabular-nums">{d.hires}</span>
                      </li>
                    ))}
                  </ul>
                )}
              </Card>
            </div>
            {a.top_rejection_reasons.length > 0 && (
              <Card title="Top rejection reasons">
                <ul className="space-y-1 text-sm">
                  {a.top_rejection_reasons.map((r) => (
                    <li key={r.reason} className="flex justify-between">
                      <span>{r.reason}</span>
                      <span className="tabular-nums">{r.count}</span>
                    </li>
                  ))}
                </ul>
              </Card>
            )}
          </>
        )
      )}
    </div>
  );
}
