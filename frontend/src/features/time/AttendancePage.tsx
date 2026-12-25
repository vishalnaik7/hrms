import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Clock, Download, LogIn, LogOut, Timer } from "lucide-react";
import { useState, type FormEvent } from "react";
import { useSearchParams } from "react-router";

import { attendanceApi, overtimeApi } from "@/api/time";
import { Pagination } from "@/components/Pagination";
import { TableSkeleton, TabPanel, Tabs, toast, type TabItem } from "@/components/feedback";
import { Dialog } from "@/components/subscription";
import { Alert, Button, Card, EmptyState, ErrorState, Field, Input, PageHeader, Select, StatTile, Textarea } from "@/components/ui";
import { errorMessage, tableHeader } from "@/features/admin/components";
import { usePunch } from "@/features/strength/VerifiedPunch";
import { useAuth } from "@/features/auth/AuthProvider";
import {
  ATTENDANCE_STATUS,
  DateRange,
  REQUEST_STATUS,
  StatusBadge,
  formatMinutes,
  formatTime,
  monthRange,
} from "@/features/time/shared";
import type { DailyAttendance, TodayStatus } from "@/types/time";
import { formatDate, todayIso } from "@/utils/format";
import { Perm } from "@/utils/permissions";

/** A wall-clock time in ``timeZone`` on ``day`` as an ISO instant (UTC). */
export function zonedIso(day: string, time: string, timeZone: string): string {
  const [y, m, d] = day.split("-").map(Number) as [number, number, number];
  const [hh, mm] = time.split(":").map(Number) as [number, number];
  const guess = Date.UTC(y, m - 1, d, hh, mm);
  const parts = Object.fromEntries(
    new Intl.DateTimeFormat("en-US", { timeZone, hourCycle: "h23", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" })
      .formatToParts(new Date(guess))
      .map((p) => [p.type, p.value]),
  );
  const asZone = Date.UTC(Number(parts.year), Number(parts.month) - 1, Number(parts.day), Number(parts.hour), Number(parts.minute));
  return new Date(guess - (asZone - guess)).toISOString();
}

function useToday(enabled: boolean) {
  return useQuery({ queryKey: ["attendance", "today"], queryFn: attendanceApi.today, enabled, refetchInterval: 60_000 });
}

function ClockCard({ today }: { today: TodayStatus }) {
  const qc = useQueryClient();
  const punch = usePunch((data, kind) => {
    qc.setQueryData(["attendance", "today"], data);
    qc.invalidateQueries({ queryKey: ["attendance"] });
    toast(kind === "in" ? "Clocked in." : "Clocked out.");
  });
  const s = today.schedule;
  const tz = today.time_zone;
  return (
    <>
    <Card>
      <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <p className="text-sm text-slate-500">
            {formatDate(today.work_date)} · times in {tz}
          </p>
          <p className="mt-1 text-lg font-semibold text-slate-900">
            {s.day_type === "holiday" ? `Holiday: ${s.holiday_name}` : s.day_type === "weekly_off" ? "Weekly off" : s.shift_name ?? "Standard schedule"}
          </p>
          {s.is_working_day && (
            <p className="text-sm text-slate-600">
              Scheduled {formatTime(s.scheduled_start, tz)}–{formatTime(s.scheduled_end, tz)} ({formatMinutes(s.scheduled_minutes)})
            </p>
          )}
          {today.summary && (
            <p className="mt-2 flex items-center gap-2 text-sm text-slate-700">
              <StatusBadge map={ATTENDANCE_STATUS} value={today.summary.status} />
              Worked {formatMinutes(today.summary.worked_minutes)}
              {today.summary.late_minutes > 0 && <span className="text-warning">· {today.summary.late_minutes} min late</span>}
            </p>
          )}
        </div>
        <div className="flex flex-col items-start gap-2 sm:items-end">
          {today.can_clock_in ? (
            <Button onClick={() => punch.start("in")} loading={punch.isPending}>
              <LogIn className="size-4" aria-hidden="true" /> Clock in
            </Button>
          ) : (
            <Button variant="secondary" onClick={() => punch.start("out")} loading={punch.isPending}>
              <LogOut className="size-4" aria-hidden="true" /> Clock out
            </Button>
          )}
          {today.punches.length > 0 && (
            <ul className="text-right text-xs text-slate-500" aria-label="Today's punches">
              {today.punches.map((p) => (
                <li key={p.id} className={p.voided_at ? "line-through" : undefined}>
                  {p.kind === "in" ? "In" : "Out"} {formatTime(p.occurred_at, tz)}
                  {p.source === "correction" && " (corrected)"}
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </Card>
    {punch.element}
    </>
  );
}

function CorrectionDialog({ day, timeZone, onClose }: { day: string; timeZone: string; onClose: () => void }) {
  const qc = useQueryClient();
  const [inTime, setIn] = useState("");
  const [outTime, setOut] = useState("");
  const [nextDay, setNextDay] = useState(false);
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  const save = useMutation({
    mutationFn: () => {
      const outDay = nextDay ? new Date(new Date(`${day}T00:00:00Z`).getTime() + 86_400_000).toISOString().slice(0, 10) : day;
      return attendanceApi.requestCorrection({
        work_date: day,
        requested_in: inTime ? zonedIso(day, inTime, timeZone) : null,
        requested_out: outTime ? zonedIso(outDay, outTime, timeZone) : null,
        reason: reason.trim(),
      });
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["attendance"] });
      toast("Correction requested. Your manager will review it.");
      onClose();
    },
    onError: (err) => setError(errorMessage(err, "Could not request the correction")),
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!inTime && !outTime) return setError("Give a corrected clock-in time, clock-out time or both.");
    if (reason.trim().length < 3) return setError("Explain why the correction is needed.");
    setError(null);
    save.mutate();
  };
  return (
    <Dialog title={`Correct attendance for ${formatDate(day)}`} description={`Times are in ${timeZone}. Original punches are kept.`} onClose={onClose}>
      <form onSubmit={submit} className="space-y-4">
        {error && <Alert>{error}</Alert>}
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Clock-in" htmlFor="corr-in">
            <Input id="corr-in" type="time" value={inTime} onChange={(e) => setIn(e.target.value)} />
          </Field>
          <Field label="Clock-out" htmlFor="corr-out">
            <Input id="corr-out" type="time" value={outTime} onChange={(e) => setOut(e.target.value)} />
          </Field>
        </div>
        <label className="flex items-center gap-2 text-sm text-slate-700">
          <input type="checkbox" className="size-4 rounded border-slate-300" checked={nextDay} onChange={(e) => setNextDay(e.target.checked)} />
          Clock-out was the next morning (overnight shift)
        </label>
        <Field label="Reason" htmlFor="corr-reason" required>
          <Textarea id="corr-reason" rows={3} value={reason} onChange={(e) => setReason(e.target.value)} maxLength={1000} />
        </Field>
        <div className="flex justify-end gap-3">
          <Button type="button" variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" loading={save.isPending}>
            Request correction
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

function RecordsTable({ rows, timeZone, showEmployee, onCorrect }: { rows: DailyAttendance[]; timeZone?: string; showEmployee?: boolean; onCorrect?: (day: string) => void }) {
  return (
    <div className="overflow-x-auto">
      <table className="min-w-full divide-y divide-slate-200 text-sm">
        <thead className="bg-slate-50">
          <tr>
            <th scope="col" className={tableHeader}>Date</th>
            {showEmployee && <th scope="col" className={tableHeader}>Employee</th>}
            <th scope="col" className={tableHeader}>Status</th>
            <th scope="col" className={tableHeader}>In</th>
            <th scope="col" className={tableHeader}>Out</th>
            <th scope="col" className={tableHeader}>Worked</th>
            <th scope="col" className={tableHeader}>Late</th>
            <th scope="col" className={tableHeader}>Overtime-eligible</th>
            {onCorrect && <th scope="col" className={tableHeader}><span className="sr-only">Actions</span></th>}
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100 bg-white">
          {rows.map((r) => (
            <tr key={r.id}>
              <td className="px-4 py-3 whitespace-nowrap text-slate-700">{formatDate(r.work_date)}</td>
              {showEmployee && (
                <td className="px-4 py-3">
                  <span className="font-medium text-slate-900">{r.employee?.full_name}</span>
                  <p className="text-xs text-slate-500">{r.employee?.employee_code}</p>
                </td>
              )}
              <td className="px-4 py-3">
                <StatusBadge map={ATTENDANCE_STATUS} value={r.status} />
                {r.has_correction && <span className="ml-1 text-xs text-slate-500">corrected</span>}
              </td>
              <td className="px-4 py-3 tabular-nums">{formatTime(r.first_in, timeZone)}</td>
              <td className="px-4 py-3 tabular-nums">{r.is_open ? "—" : formatTime(r.last_out, timeZone)}</td>
              <td className="px-4 py-3 tabular-nums">{formatMinutes(r.worked_minutes)}</td>
              <td className="px-4 py-3 tabular-nums">{r.late_minutes ? `${r.late_minutes} min` : "—"}</td>
              <td className="px-4 py-3 tabular-nums">{r.overtime_eligible_minutes ? formatMinutes(r.overtime_eligible_minutes) : "—"}</td>
              {onCorrect && (
                <td className="px-4 py-3 text-right">
                  {r.status !== "pending_correction" && (
                    <Button variant="ghost" onClick={() => onCorrect(r.work_date)} aria-label={`Request correction for ${r.work_date}`}>
                      Correct
                    </Button>
                  )}
                </td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function MyAttendance({ today }: { today: TodayStatus | undefined }) {
  const qc = useQueryClient();
  const [range, setRange] = useState(() => monthRange(todayIso()));
  const [page, setPage] = useState(1);
  const [correcting, setCorrecting] = useState<string | null>(null);
  const [otherDay, setOtherDay] = useState("");
  const records = useQuery({
    queryKey: ["attendance", "records", "mine", range, page],
    queryFn: () => attendanceApi.records({ ...range, page, page_size: 31 }),
    placeholderData: keepPreviousData,
  });
  const corrections = useQuery({ queryKey: ["attendance", "corrections", "mine"], queryFn: () => attendanceApi.corrections({ mine: true }) });
  const cancel = useMutation({
    mutationFn: attendanceApi.cancelCorrection,
    onSuccess: () => qc.invalidateQueries({ queryKey: ["attendance"] }),
  });
  const tz = today?.time_zone;
  return (
    <div className="space-y-6">
      {today && <ClockCard today={today} />}
      <Card
        title="My attendance"
        actions={
          <form
            className="flex items-end gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              if (otherDay) setCorrecting(otherDay);
            }}
          >
            <Field label="Correct another day" htmlFor="other-day">
              <Input id="other-day" type="date" max={todayIso()} value={otherDay} onChange={(e) => setOtherDay(e.target.value)} />
            </Field>
            <Button type="submit" variant="secondary" disabled={!otherDay}>
              Correct
            </Button>
          </form>
        }
      >
        <div className="mb-4">
          <DateRange start={range.start} end={range.end} onChange={(r) => (setRange(r), setPage(1))} />
        </div>
        {records.isLoading ? (
          <TableSkeleton />
        ) : records.error ? (
          <ErrorState error={records.error} onRetry={() => records.refetch()} />
        ) : !records.data?.items.length ? (
          <EmptyState title="No attendance in this range" />
        ) : (
          <>
            <RecordsTable rows={records.data.items} timeZone={tz} onCorrect={setCorrecting} />
            <Pagination page={page} pages={records.data.pages} total={records.data.total} pageSize={31} onPageChange={setPage} />
          </>
        )}
      </Card>
      {!!corrections.data?.items.length && (
        <Card title="My correction requests">
          <ul className="divide-y divide-slate-100">
            {corrections.data.items.map((c) => (
              <li key={c.id} className="flex flex-wrap items-center justify-between gap-2 py-2 text-sm">
                <span>
                  <span className="font-medium text-slate-900">{formatDate(c.work_date)}</span>
                  <span className="ml-2 text-slate-600">
                    {c.requested_in && `in ${formatTime(c.requested_in, tz)}`} {c.requested_out && `out ${formatTime(c.requested_out, tz)}`}
                  </span>
                  {c.review_comment && <span className="ml-2 text-slate-500">“{c.review_comment}”</span>}
                </span>
                <span className="flex items-center gap-2">
                  <StatusBadge map={REQUEST_STATUS} value={c.status} />
                  {c.status === "pending" && (
                    <Button variant="ghost" onClick={() => cancel.mutate(c.id)}>
                      Cancel
                    </Button>
                  )}
                </span>
              </li>
            ))}
          </ul>
        </Card>
      )}
      {correcting && <CorrectionDialog day={correcting} timeZone={tz ?? "UTC"} onClose={() => setCorrecting(null)} />}
    </div>
  );
}

function OvertimeClaimDialog({ onClose }: { onClose: () => void }) {
  const qc = useQueryClient();
  const [day, setDay] = useState("");
  const [minutes, setMinutes] = useState("");
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  const eligibility = useQuery({ queryKey: ["overtime", "eligibility", day], queryFn: () => overtimeApi.eligibility(day), enabled: !!day });
  const save = useMutation({
    mutationFn: () => overtimeApi.create({ work_date: day, claimed_minutes: Number(minutes), reason: reason.trim() }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["overtime"] });
      toast("Overtime claimed.");
      onClose();
    },
    onError: (err) => setError(errorMessage(err, "Could not claim overtime")),
  });
  const e = eligibility.data;
  return (
    <Dialog title="Claim overtime" description="Overtime is limited to the time your attendance policy makes eligible." onClose={onClose}>
      <form
        className="space-y-4"
        onSubmit={(ev) => {
          ev.preventDefault();
          if (!day || !Number(minutes) || reason.trim().length < 3) return setError("Choose the day, the minutes and a reason.");
          save.mutate();
        }}
      >
        {error && <Alert>{error}</Alert>}
        <Field label="Work day" htmlFor="ot-day" required>
          <Input id="ot-day" type="date" max={todayIso()} value={day} onChange={(ev) => setDay(ev.target.value)} />
        </Field>
        {e && (
          <p className="text-sm text-slate-600" role="status">
            {e.already_claimed ? "Overtime for this day is already claimed." : e.reason ?? `${formatMinutes(e.eligible_minutes)} eligible.`}
          </p>
        )}
        <Field label="Minutes" htmlFor="ot-minutes" required>
          <Input id="ot-minutes" type="number" min={1} max={e?.eligible_minutes || 1440} value={minutes} onChange={(ev) => setMinutes(ev.target.value)} />
        </Field>
        <Field label="Reason" htmlFor="ot-reason" required>
          <Textarea id="ot-reason" rows={2} value={reason} onChange={(ev) => setReason(ev.target.value)} />
        </Field>
        <div className="flex justify-end gap-3">
          <Button type="button" variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" loading={save.isPending} disabled={!!e && (e.already_claimed || !!e.reason)}>
            Claim
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

function MyOvertime() {
  const qc = useQueryClient();
  const [claiming, setClaiming] = useState(false);
  const list = useQuery({ queryKey: ["overtime", "mine"], queryFn: () => overtimeApi.list({ mine: true }) });
  const cancel = useMutation({ mutationFn: overtimeApi.cancel, onSuccess: () => qc.invalidateQueries({ queryKey: ["overtime"] }) });
  return (
    <Card title="My overtime" actions={<Button onClick={() => setClaiming(true)}><Timer className="size-4" aria-hidden="true" /> Claim overtime</Button>}>
      {list.isLoading ? (
        <TableSkeleton />
      ) : !list.data?.items.length ? (
        <EmptyState title="No overtime claims" />
      ) : (
        <table className="min-w-full divide-y divide-slate-200 text-sm">
          <thead className="bg-slate-50">
            <tr>
              <th scope="col" className={tableHeader}>Day</th>
              <th scope="col" className={tableHeader}>Claimed</th>
              <th scope="col" className={tableHeader}>Approved</th>
              <th scope="col" className={tableHeader}>Status</th>
              <th scope="col" className={tableHeader}><span className="sr-only">Actions</span></th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {list.data.items.map((o) => (
              <tr key={o.id}>
                <td className="px-4 py-3">{formatDate(o.work_date)}</td>
                <td className="px-4 py-3 tabular-nums">{formatMinutes(o.claimed_minutes)}</td>
                <td className="px-4 py-3 tabular-nums">{o.approved_minutes != null ? formatMinutes(o.approved_minutes) : "—"}</td>
                <td className="px-4 py-3">
                  <StatusBadge map={REQUEST_STATUS} value={o.status} />
                  {o.payroll_run_id && <span className="ml-1 text-xs text-slate-500">in payroll</span>}
                </td>
                <td className="px-4 py-3 text-right">
                  {o.status === "pending" && (
                    <Button variant="ghost" onClick={() => cancel.mutate(o.id)}>
                      Cancel
                    </Button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {claiming && <OvertimeClaimDialog onClose={() => setClaiming(false)} />}
    </Card>
  );
}

function TeamAttendance({ timeZone }: { timeZone?: string }) {
  const { canAny } = useAuth();
  const [range, setRange] = useState(() => ({ start: todayIso(), end: todayIso() }));
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(1);
  const dashboard = useQuery({ queryKey: ["attendance", "dashboard"], queryFn: attendanceApi.dashboard, refetchInterval: 60_000 });
  const records = useQuery({
    queryKey: ["attendance", "records", "team", range, status, page],
    queryFn: () => attendanceApi.records({ ...range, status: status || undefined, page, page_size: 50 }),
    placeholderData: keepPreviousData,
  });
  const d = dashboard.data;
  return (
    <div className="space-y-6">
      {d && (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <StatTile label="Present today" value={d.present} hint={`${d.clocked_in_now} clocked in now`} />
          <StatTile label="Late" value={d.late} />
          <StatTile label="On leave" value={d.on_leave} />
          <StatTile label="Not clocked in" value={d.not_clocked_in} hint={`${d.holiday_or_off} off or on holiday`} />
          <StatTile label="Missing punches yesterday" value={d.missing_punch_yesterday} />
          <StatTile label="Corrections waiting" value={d.pending_corrections} />
          <StatTile label="Leave requests waiting" value={d.pending_leave} />
          <StatTile label="Overtime claims waiting" value={d.pending_overtime} />
        </div>
      )}
      <Card
        title="Attendance records"
        actions={
          canAny(Perm.ATTENDANCE_READ_ALL, Perm.ATTENDANCE_READ_TEAM) && (
            <Button variant="secondary" onClick={() => attendanceApi.exportCsv(range.start, range.end).catch((e) => toast(errorMessage(e, "Export failed"), "error"))}>
              <Download className="size-4" aria-hidden="true" /> Export CSV
            </Button>
          )
        }
      >
        <div className="mb-4 flex flex-wrap items-end gap-3">
          <DateRange start={range.start} end={range.end} onChange={(r) => (setRange(r), setPage(1))} />
          <Field label="Status" htmlFor="att-status">
            <Select id="att-status" value={status} onChange={(e) => (setStatus(e.target.value), setPage(1))}>
              <option value="">All</option>
              {Object.entries(ATTENDANCE_STATUS).map(([v, m]) => (
                <option key={v} value={v}>
                  {m.label}
                </option>
              ))}
            </Select>
          </Field>
        </div>
        {records.isLoading ? (
          <TableSkeleton />
        ) : records.error ? (
          <ErrorState error={records.error} onRetry={() => records.refetch()} />
        ) : !records.data?.items.length ? (
          <EmptyState title="No records" description="Days are recorded when people clock in, take leave, or after the day is finalised." />
        ) : (
          <>
            <RecordsTable rows={records.data.items} timeZone={timeZone} showEmployee />
            <Pagination page={page} pages={records.data.pages} total={records.data.total} pageSize={50} onPageChange={setPage} />
          </>
        )}
      </Card>
    </div>
  );
}

export function AttendancePage() {
  const { can, canAny } = useAuth();
  const [params, setParams] = useSearchParams();
  const self = can(Perm.ATTENDANCE_PUNCH);
  const team = canAny(Perm.ATTENDANCE_READ_ALL, Perm.ATTENDANCE_READ_TEAM);
  const today = useToday(self);
  const tabs: TabItem[] = [
    ...(self ? [{ id: "mine", label: "My attendance" }] : []),
    ...(can(Perm.OVERTIME_REQUEST) ? [{ id: "overtime", label: "Overtime" }] : []),
    ...(team ? [{ id: "team", label: "Team" }] : []),
  ];
  const active = tabs.find((t) => t.id === params.get("tab"))?.id ?? tabs[0]?.id ?? "mine";
  return (
    <>
      <PageHeader
        title="Attendance"
        description={
          <span className="flex items-center gap-1">
            <Clock className="size-4" aria-hidden="true" /> Days follow your company's time zone. Overnight shifts count on the day they start.
          </span>
        }
      />
      {today.error && <ErrorState error={today.error} onRetry={() => today.refetch()} />}
      <Tabs tabs={tabs} active={active} onChange={(id) => setParams({ tab: id }, { replace: true })} label="Attendance sections" />
      <TabPanel id={active}>
        {active === "mine" && <MyAttendance today={today.data} />}
        {active === "overtime" && <MyOvertime />}
        {active === "team" && <TeamAttendance timeZone={today.data?.time_zone} />}
      </TabPanel>
    </>
  );
}
