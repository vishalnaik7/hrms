import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { leaveYearApi, type AccrualEntry } from "@/api/phase18";
import { ConfirmDialog, toast } from "@/components/feedback";
import { Badge, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select } from "@/components/ui";
import { useAuth } from "@/features/auth/AuthProvider";
import { EmployeePicker } from "@/features/growth/shared";
import { formatDate, formatDateTime } from "@/utils/format";
import { Perm } from "@/utils/permissions";

import { errorText, MONTHS } from "./shared";

function YearConfig({ manage }: { manage: boolean }) {
  const qc = useQueryClient();
  const year = useQuery({ queryKey: ["leave-year"], queryFn: leaveYearApi.overview });
  const [month, setMonth] = useState(4);
  const [from, setFrom] = useState("");
  const [note, setNote] = useState("");
  const [removing, setRemoving] = useState<string | null>(null);
  const fromError = from && (Number(from.slice(5, 7)) !== month || from.slice(8) !== "01") ? `Must be 1 ${MONTHS[month - 1]}` : undefined;
  const add = useMutation({
    mutationFn: () => leaveYearApi.addConfig({ start_month: month, effective_from: from, note: note.trim() || null }),
    onSuccess: () => {
      toast("Leave year change scheduled.");
      setFrom("");
      setNote("");
      void qc.invalidateQueries({ queryKey: ["leave-year"] });
    },
    onError: (e) => toast(errorText(e, "Could not save the leave year"), "error"),
  });
  const remove = useMutation({
    mutationFn: (id: string) => leaveYearApi.deleteConfig(id),
    onSuccess: () => {
      toast("Scheduled change withdrawn.");
      setRemoving(null);
      void qc.invalidateQueries({ queryKey: ["leave-year"] });
    },
    onError: (e) => toast(errorText(e, "Could not withdraw"), "error"),
  });
  if (year.isLoading) return <LoadingState />;
  if (year.isError) return <ErrorState error={year.error} onRetry={() => void year.refetch()} />;
  const y = year.data!;
  return (
    <div className="grid gap-6 lg:grid-cols-2">
      <Card title="Leave year">
        <dl className="grid gap-3 text-sm sm:grid-cols-2">
          <div>
            <dt className="text-slate-500">Current</dt>
            <dd className="font-medium text-slate-900">
              {y.current.label} <Badge tone="indigo">{y.current.kind}</Badge> {y.current.transition && <Badge tone="amber">Transition</Badge>}
            </dd>
            <dd className="text-xs text-slate-500">{formatDate(y.current.start)} – {formatDate(y.current.end)}</dd>
          </div>
          <div>
            <dt className="text-slate-500">Next</dt>
            <dd className="font-medium text-slate-900">
              {y.next.label} {y.next.transition && <Badge tone="amber">Transition</Badge>}
            </dd>
            <dd className="text-xs text-slate-500">{formatDate(y.next.start)} – {formatDate(y.next.end)}</dd>
          </div>
        </dl>
        <h3 className="mt-5 text-sm font-semibold text-slate-900">Configurations</h3>
        {y.configs.length === 0 ? (
          <p className="mt-1 text-sm text-slate-500">Calendar year (January–December), the default.</p>
        ) : (
          <ul className="mt-2 divide-y divide-slate-100 text-sm">
            {y.configs.map((c) => (
              <li key={c.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
                <span>
                  Starts in <span className="font-medium">{c.start_month_name}</span> from {formatDate(c.effective_from)}
                  {c.note && <span className="block text-xs text-slate-500">{c.note}</span>}
                </span>
                {c.future ? (
                  manage && (
                    <Button variant="ghost" onClick={() => setRemoving(c.id)}>
                      Withdraw
                    </Button>
                  )
                ) : (
                  <Badge tone="green">In force</Badge>
                )}
              </li>
            ))}
          </ul>
        )}
        {y.history.length > 0 && (
          <>
            <h3 className="mt-5 text-sm font-semibold text-slate-900">Past and present leave years</h3>
            <ul className="mt-2 divide-y divide-slate-100 text-sm">
              {y.history.map((h) => (
                <li key={h.id} className="flex justify-between gap-2 py-1.5">
                  <span>{h.label}</span>
                  <span className="text-xs text-slate-500">
                    {h.status}
                    {h.closed_at ? ` · closed ${formatDateTime(h.closed_at)}` : ""}
                  </span>
                </li>
              ))}
            </ul>
          </>
        )}
      </Card>
      {manage && (
        <Card title="Change the leave year">
          <p className="mb-3 text-sm text-slate-600">
            A change takes effect on the 1st of its start month. The year in between becomes a shorter transition year; entitlements for it
            are prorated and year-end carry forward runs at its end. Past leave years are never recalculated.
          </p>
          <form
            className="grid gap-3"
            onSubmit={(e) => {
              e.preventDefault();
              add.mutate();
            }}
          >
            <Field label="Year starts in" htmlFor="ly-month" required>
              <Select id="ly-month" value={month} onChange={(e) => setMonth(Number(e.target.value))}>
                {MONTHS.map((m, i) => (
                  <option key={m} value={i + 1}>
                    {m}
                    {i === 0 ? " (calendar year)" : i === 3 ? " (financial year)" : ""}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Effective from" htmlFor="ly-from" required error={fromError}>
              <Input id="ly-from" type="date" value={from} aria-invalid={!!fromError} onChange={(e) => setFrom(e.target.value)} />
            </Field>
            <Field label="Note" htmlFor="ly-note">
              <Input id="ly-note" maxLength={500} value={note} onChange={(e) => setNote(e.target.value)} />
            </Field>
            <div>
              <Button type="submit" loading={add.isPending} disabled={!from || !!fromError}>
                Schedule change
              </Button>
            </div>
          </form>
        </Card>
      )}
      {removing && (
        <ConfirmDialog title="Withdraw this leave year change?" confirmLabel="Withdraw" busy={remove.isPending} onConfirm={() => remove.mutate(removing)} onCancel={() => setRemoving(null)}>
          The leave year stays as it is now.
        </ConfirmDialog>
      )}
    </div>
  );
}

function Runs() {
  const qc = useQueryClient();
  const runs = useQuery({ queryKey: ["accrual-runs"], queryFn: () => leaveYearApi.runs() });
  const run = useMutation({
    mutationFn: leaveYearApi.runAccruals,
    onSuccess: (r) => {
      toast(`Accrual run finished: ${r.credited} credited, ${r.capped} capped.`);
      void qc.invalidateQueries({ queryKey: ["accrual-runs"] });
      void qc.invalidateQueries({ queryKey: ["accrual-history"] });
    },
    onError: (e) => toast(errorText(e, "Could not run accruals"), "error"),
  });
  return (
    <Card
      title="Accrual runs"
      actions={
        <Button variant="secondary" loading={run.isPending} onClick={() => run.mutate()}>
          Run accruals now
        </Button>
      }
    >
      <p className="mb-3 text-sm text-slate-600">Accruals run daily. A run credits only periods not yet credited, so running again never credits twice.</p>
      {runs.isLoading ? (
        <LoadingState />
      ) : runs.isError ? (
        <ErrorState error={runs.error} />
      ) : !runs.data?.items.length ? (
        <EmptyState title="No accrual runs yet" />
      ) : (
        <div className="overflow-x-auto">
          <table className="min-w-full text-sm">
            <thead className="text-left text-xs text-slate-500">
              <tr>
                <th className="py-2 pr-4">As of</th>
                <th className="pr-4">Trigger</th>
                <th className="pr-4">Status</th>
                <th className="pr-4">Credited</th>
                <th className="pr-4">Capped</th>
                <th className="pr-4">Year end</th>
                <th>Finished</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {runs.data.items.map((r) => (
                <tr key={r.id}>
                  <td className="py-2 pr-4">{formatDate(r.as_of)}</td>
                  <td className="pr-4">{r.trigger}</td>
                  <td className="pr-4">
                    <Badge tone={r.status === "failed" ? "red" : r.status === "completed" ? "green" : "gray"}>{r.status}</Badge>
                    {r.error && <span className="block text-xs text-red-600">{r.error}</span>}
                  </td>
                  <td className="pr-4 tabular-nums">{r.credited}</td>
                  <td className="pr-4 tabular-nums">{r.capped}</td>
                  <td className="pr-4 tabular-nums">{r.year_end_entries}</td>
                  <td>{formatDateTime(r.finished_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}

function HistoryTable({ items }: { items: AccrualEntry[] }) {
  return (
    <div className="overflow-x-auto">
      <table className="min-w-full text-sm">
        <thead className="text-left text-xs text-slate-500">
          <tr>
            <th className="py-2 pr-4">Leave type</th>
            <th className="pr-4">Period</th>
            <th className="pr-4">Basis</th>
            <th className="pr-4">Entitled</th>
            <th className="pr-4">Credited</th>
            <th>Recorded</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {items.map((e) => (
            <tr key={e.id}>
              <td className="py-2 pr-4">{e.leave_type}</td>
              <td className="pr-4">
                {e.period_key} <span className="text-xs text-slate-500">from {formatDate(e.period_start)}</span>
              </td>
              <td className="pr-4">{e.basis.replace("_", " ")}</td>
              <td className="pr-4 tabular-nums">{e.entitled}</td>
              <td className="pr-4 tabular-nums">
                {e.credited} {e.capped && <Badge tone="amber">Capped</Badge>}
              </td>
              <td>{formatDateTime(e.created_at)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function History({ canPick }: { canPick: boolean }) {
  const { user } = useAuth();
  const [employee, setEmployee] = useState("");
  const target = employee || undefined;
  const hasSelf = !!user?.employee;
  const history = useQuery({
    queryKey: ["accrual-history", target],
    queryFn: () => leaveYearApi.history({ employee_id: target }),
    enabled: !!target || hasSelf,
  });
  return (
    <Card title={target ? "Accrual history" : "My accrual history"}>
      {canPick && (
        <Field label="Employee" htmlFor="acc-emp" hint="Leave empty for your own record" className="mb-3">
          <EmployeePicker id="acc-emp" value={employee} onChange={setEmployee} />
        </Field>
      )}
      {!target && !hasSelf ? (
        <EmptyState title="Choose an employee" />
      ) : history.isLoading ? (
        <LoadingState />
      ) : history.isError ? (
        <ErrorState error={history.error} />
      ) : !history.data?.items.length ? (
        <EmptyState title="No accruals recorded yet" description="Credits appear here as each accrual period is processed." />
      ) : (
        <HistoryTable items={history.data.items} />
      )}
    </Card>
  );
}

/** Leave year configuration, accrual runs and accrual history (Phase 18). */
export function LeaveYearPage() {
  const { can, canAny } = useAuth();
  const manage = can(Perm.LEAVE_MANAGE);
  return (
    <div className="space-y-6">
      <PageHeader title="Leave year & accruals" description="When the leave year starts, how leave is credited, and the record of every credit." />
      <YearConfig manage={manage} />
      {manage && <Runs />}
      <History canPick={canAny(Perm.LEAVE_READ_ALL, Perm.LEAVE_APPROVE, Perm.LEAVE_MANAGE)} />
    </div>
  );
}
