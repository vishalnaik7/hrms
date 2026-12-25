import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";

import { timelineApi } from "@/api/strength";
import { Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select } from "@/components/ui";
import { formatDateTime } from "@/utils/format";

const TYPE_LABELS: Record<string, string> = {
  employee: "Record",
  employment: "Employment",
  document: "Documents",
  onboarding: "Onboarding",
  offboarding: "Offboarding",
  leave: "Leave",
  attendance: "Attendance",
  asset: "Assets",
  travel: "Travel",
};

/** An employee's recorded events, newest first. Each event type follows the viewer's
 *  permissions on the API; nothing is inferred. */
export function TimelinePanel({ employeeId }: { employeeId?: string }) {
  const [type, setType] = useState("");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [page, setPage] = useState(1);
  const query = { type: type || undefined, start: start || undefined, end: end || undefined, page, page_size: 20 };
  const data = useQuery({
    queryKey: ["timeline", employeeId ?? "me", query],
    queryFn: () => (employeeId ? timelineApi.employee(employeeId, query) : timelineApi.mine(query)),
  });
  return (
    <Card>
      <div className="mb-4 grid gap-3 sm:grid-cols-3">
        <Field label="Type" htmlFor="tl-type">
          <Select id="tl-type" value={type} onChange={(e) => (setType(e.target.value), setPage(1))}>
            <option value="">All events</option>
            {Object.entries(TYPE_LABELS).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </Select>
        </Field>
        <Field label="From" htmlFor="tl-start"><Input id="tl-start" type="date" value={start} onChange={(e) => (setStart(e.target.value), setPage(1))} /></Field>
        <Field label="To" htmlFor="tl-end"><Input id="tl-end" type="date" value={end} onChange={(e) => (setEnd(e.target.value), setPage(1))} /></Field>
      </div>
      {data.isLoading ? (
        <LoadingState />
      ) : data.error ? (
        <ErrorState error={data.error} onRetry={() => data.refetch()} />
      ) : !data.data?.items.length ? (
        <EmptyState title="No events" description="Nothing recorded for these filters." />
      ) : (
        <>
          <ol className="relative space-y-4 border-l border-slate-200 pl-5">
            {data.data.items.map((e) => (
              <li key={e.id}>
                <span className="absolute -left-[5px] mt-1.5 size-2.5 rounded-full bg-brand-500" aria-hidden="true" />
                <p className="text-sm font-medium text-slate-900">
                  {e.link ? <Link to={e.link} className="hover:text-brand-800">{e.title}</Link> : e.title}
                  <span className="ml-2 text-xs font-normal text-slate-500">{TYPE_LABELS[e.type] ?? e.type}</span>
                </p>
                {e.detail && <p className="text-sm text-slate-600">{e.detail}</p>}
                <p className="text-xs text-slate-500">{formatDateTime(e.occurred_at)}{e.actor && ` · ${e.actor}`}</p>
              </li>
            ))}
          </ol>
          <div className="mt-4 flex justify-between">
            <Button variant="secondary" disabled={page === 1} onClick={() => setPage((p) => p - 1)}>Newer</Button>
            <Button variant="secondary" disabled={!data.data.has_more} onClick={() => setPage((p) => p + 1)}>Older</Button>
          </div>
        </>
      )}
    </Card>
  );
}

export function MyTimelinePage() {
  return (
    <>
      <PageHeader title="My timeline" description="Events recorded about your employment, in one place." />
      <TimelinePanel />
    </>
  );
}
