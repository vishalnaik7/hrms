/** Workflow intelligence (Phase 17): read-only run statistics, approval bottlenecks and version
 * comparison. Nothing here changes a workflow; improvements are made by a person in the editor. */
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { workflowInsightsApi, type VersionDiff } from "@/api/phase17";
import { Badge, Card, EmptyState, ErrorState, Field, LoadingState, Select, StatTile } from "@/components/ui";

const pct = (v: number | null) => (v === null ? "—" : `${v}%`);
const secs = (v: number | null) => (v === null ? "—" : v < 120 ? `${v}s` : `${Math.round(v / 60)} min`);
const hours = (v: number | null) => (v === null ? "—" : `${v} h`);
const show = (v: unknown) => (v === null || v === undefined ? "—" : typeof v === "string" ? v : JSON.stringify(v));

function Compare({ workflowId }: { workflowId: string }) {
  const versions = useQuery({ queryKey: ["workflow-versions", workflowId], queryFn: () => workflowInsightsApi.versions(workflowId) });
  const [from, setFrom] = useState<number | null>(null);
  const [to, setTo] = useState<number | null>(null);
  const list = versions.data ?? [];
  const a = from ?? (list.length > 1 ? list[1].version : null);
  const b = to ?? (list.length ? list[0].version : null);
  const diff = useQuery({
    queryKey: ["workflow-compare", workflowId, a, b],
    queryFn: () => workflowInsightsApi.compare(workflowId, a as number, b as number),
    enabled: a !== null && b !== null && a !== b,
  });
  if (versions.isLoading) return <LoadingState />;
  if (versions.isError) return <ErrorState error={versions.error} />;
  if (list.length < 2) return <p className="text-sm text-slate-500">Only one published version: nothing to compare.</p>;
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-3">
        <Field label="From version" htmlFor="cmp-from">
          <Select id="cmp-from" value={a ?? ""} onChange={(e) => setFrom(Number(e.target.value))}>
            {list.map((v) => <option key={v.id} value={v.version}>v{v.version} · {v.runs} runs</option>)}
          </Select>
        </Field>
        <Field label="To version" htmlFor="cmp-to">
          <Select id="cmp-to" value={b ?? ""} onChange={(e) => setTo(Number(e.target.value))}>
            {list.map((v) => <option key={v.id} value={v.version}>v{v.version}{v.current ? " (current)" : ""}</option>)}
          </Select>
        </Field>
      </div>
      {a === b ? <p className="text-sm text-slate-500">Choose two different versions.</p> : diff.isLoading ? <LoadingState /> : diff.isError ? <ErrorState error={diff.error} /> : diff.data && <DiffView diff={diff.data} />}
    </div>
  );
}

function DiffView({ diff }: { diff: VersionDiff }) {
  if (diff.identical) return <p className="text-sm text-slate-600">v{diff.from_version} and v{diff.to_version} are identical.</p>;
  return (
    <ul className="space-y-2 text-sm">
      {diff.trigger && <li>Trigger: <span className="line-through text-slate-500">{diff.trigger.from}</span> → {diff.trigger.to}</li>}
      {diff.conditions && <li>Conditions changed ({diff.conditions.from.length} → {diff.conditions.to.length})</li>}
      {diff.steps.map((s) => (
        <li key={`${s.step}-${s.change}`}>
          <Badge tone={s.change === "added" ? "green" : s.change === "removed" ? "red" : "amber"}>{s.change}</Badge>{" "}
          Step {s.step}{s.type ? ` (${s.type})` : ""}
          {s.fields.length > 0 && (
            <ul className="ml-5 list-disc text-slate-600">
              {s.fields.map((f) => <li key={f.field}>{f.field}: {show(f.from)} → {show(f.to)}</li>)}
            </ul>
          )}
        </li>
      ))}
    </ul>
  );
}

export function WorkflowInsights() {
  const [days, setDays] = useState(30);
  const [selected, setSelected] = useState("");
  const insights = useQuery({ queryKey: ["workflow-insights", days], queryFn: () => workflowInsightsApi.insights(days) });
  const bottlenecks = useQuery({ queryKey: ["workflow-bottlenecks", days], queryFn: () => workflowInsightsApi.bottlenecks(days) });
  const data = insights.data;
  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <p className="max-w-2xl text-sm text-slate-600">Figures come from recorded runs and approvals only. Use them to decide what to improve; changes are made by a person in the workflow editor and published as a new version.</p>
        <Field label="Period" htmlFor="wi-days">
          <Select id="wi-days" value={days} onChange={(e) => setDays(Number(e.target.value))}>
            {[7, 30, 90, 180].map((d) => <option key={d} value={d}>Last {d} days</option>)}
          </Select>
        </Field>
      </div>
      {insights.isLoading ? <LoadingState /> : insights.isError ? <ErrorState error={insights.error} /> : data && (
        <>
          <div className="grid gap-4 sm:grid-cols-4">
            <StatTile label="Runs" value={data.totals.runs} />
            <StatTile label="Succeeded" value={data.totals.succeeded} />
            <StatTile label="Failed" value={data.totals.failed} />
            <StatTile label="In progress" value={data.totals.in_progress} />
          </div>
          <Card title="Workflow performance">
            <p className="mb-3 text-xs text-slate-500">{data.definition}</p>
            {!data.workflows.length ? <EmptyState title="No workflow runs in this period" /> : (
              <div className="overflow-x-auto">
                <table className="min-w-full text-sm">
                  <caption className="sr-only">Workflow performance</caption>
                  <thead>
                    <tr className="text-left text-xs text-slate-500">
                      <th scope="col" className="py-1 pr-3">Workflow</th><th scope="col" className="py-1 pr-3">Runs</th><th scope="col" className="py-1 pr-3">Success</th>
                      <th scope="col" className="py-1 pr-3">Retried</th><th scope="col" className="py-1 pr-3">p50 / p95</th><th scope="col" className="py-1">Most common failures</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.workflows.map((w) => (
                      <tr key={w.workflow_id} className="border-t border-slate-100 align-top">
                        <td className="py-1.5 pr-3">
                          <button type="button" className="text-left text-brand-700 hover:underline" onClick={() => setSelected(w.workflow_id)}>{w.name}</button>
                        </td>
                        <td className="py-1.5 pr-3 tabular-nums">{w.runs}</td>
                        <td className="py-1.5 pr-3 tabular-nums">{pct(w.success_rate_pct)}</td>
                        <td className="py-1.5 pr-3 tabular-nums">{w.retried_runs}</td>
                        <td className="py-1.5 pr-3 tabular-nums">{secs(w.duration_p50_s)} / {secs(w.duration_p95_s)}</td>
                        <td className="py-1.5 text-slate-600">
                          {w.error_groups.length ? w.error_groups.map((g) => `${g.pattern} (${g.count})`).join("; ") : "—"}
                          {w.failing_steps.length > 0 && <span className="block text-xs">Failing steps: {w.failing_steps.map((s) => `#${s.step} ${s.type} (${s.failures})`).join(", ")}</span>}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>
        </>
      )}
      <Card title="Approval bottlenecks">
        {bottlenecks.isLoading ? <LoadingState /> : bottlenecks.isError ? <ErrorState error={bottlenecks.error} /> : !bottlenecks.data?.steps.length ? (
          <EmptyState title="No approval steps in this period" />
        ) : (
          <>
            <p className="mb-3 text-xs text-slate-500">{bottlenecks.data.definition}</p>
            <div className="overflow-x-auto">
              <table className="min-w-full text-sm">
                <caption className="sr-only">Approval bottlenecks</caption>
                <thead>
                  <tr className="text-left text-xs text-slate-500">
                    <th scope="col" className="py-1 pr-3">Workflow · step</th><th scope="col" className="py-1 pr-3">Decided</th><th scope="col" className="py-1 pr-3">Avg / p95 wait</th>
                    <th scope="col" className="py-1 pr-3">Pending</th><th scope="col" className="py-1 pr-3">Overdue</th><th scope="col" className="py-1">Escalated / expired</th>
                  </tr>
                </thead>
                <tbody>
                  {bottlenecks.data.steps.map((s) => (
                    <tr key={`${s.workflow_id}-${s.step}`} className="border-t border-slate-100">
                      <td className="py-1.5 pr-3">{s.workflow} · #{s.step} {s.title}</td>
                      <td className="py-1.5 pr-3 tabular-nums">{s.decided}</td>
                      <td className="py-1.5 pr-3 tabular-nums">{hours(s.avg_hours)} / {hours(s.p95_hours)}</td>
                      <td className="py-1.5 pr-3 tabular-nums">{s.pending}</td>
                      <td className="py-1.5 pr-3 tabular-nums">{s.overdue}</td>
                      <td className="py-1.5 tabular-nums">{s.escalated_or_expired}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
      </Card>
      {selected && (
        <Card title={`Compare versions · ${data?.workflows.find((w) => w.workflow_id === selected)?.name ?? ""}`}>
          <Compare key={selected} workflowId={selected} />
        </Card>
      )}
    </div>
  );
}
