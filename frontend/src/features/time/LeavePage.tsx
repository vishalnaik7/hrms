import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CalendarPlus, Download } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { useSearchParams } from "react-router";

import { essExtrasApi } from "@/api/ess";
import { leaveApi, type LeaveRequestBody } from "@/api/time";
import { ConfirmDialog, TableSkeleton, TabPanel, Tabs, toast, type TabItem } from "@/components/feedback";
import { Dialog } from "@/components/subscription";
import { Alert, Button, buttonClass, Card, EmptyState, ErrorState, Field, Input, PageHeader, Select, Textarea } from "@/components/ui";
import { errorMessage, tableHeader } from "@/features/admin/components";
import { useAuth } from "@/features/auth/AuthProvider";
import { ApprovalHistory, DateRange, REQUEST_STATUS, SESSION_LABELS, StatusBadge, monthRange } from "@/features/time/shared";
import { useDebouncedValue } from "@/hooks/useDebouncedValue";
import type { LeaveRequest, LeaveSession } from "@/types/time";
import { formatDate, todayIso } from "@/utils/format";
import { Perm } from "@/utils/permissions";

function Balances() {
  const balances = useQuery({ queryKey: ["leave", "balances", "mine"], queryFn: () => leaveApi.balances() });
  if (balances.isLoading) return <TableSkeleton rows={2} />;
  if (balances.error) return <ErrorState error={balances.error} onRetry={() => balances.refetch()} />;
  if (!balances.data?.length) return <EmptyState title="No leave types yet" description="Your HR team has not set up leave types." />;
  return (
    <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
      {balances.data.map((b) => (
        <div key={b.leave_type.id} className="rounded-xl bg-white p-5 shadow-xs ring-1 ring-slate-200">
          <p className="text-sm text-slate-500">
            {b.leave_type.name}
            {!b.leave_type.is_paid && " (unpaid)"}
          </p>
          <p className="mt-2 text-3xl font-semibold tracking-tight text-slate-900 tabular-nums">{b.available}</p>
          <p className="mt-1 text-xs text-slate-500">
            available · {b.balance} balance · {b.pending} pending · {b.taken_this_year} taken this year
          </p>
        </div>
      ))}
    </div>
  );
}

function RequestDialog({ onClose }: { onClose: () => void }) {
  const qc = useQueryClient();
  const types = useQuery({ queryKey: ["leave", "types"], queryFn: () => leaveApi.types() });
  const [form, setForm] = useState<LeaveRequestBody>({
    leave_type_id: "",
    start_date: "",
    end_date: "",
    start_session: "full",
    end_session: "full",
    reason: "",
  });
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (!form.leave_type_id && types.data?.[0]) setForm((f) => ({ ...f, leave_type_id: types.data![0]!.id }));
  }, [types.data, form.leave_type_id]);
  const set = <K extends keyof LeaveRequestBody>(k: K, v: LeaveRequestBody[K]) => setForm((f) => ({ ...f, [k]: v }));
  const oneDay = form.start_date && form.start_date === form.end_date;
  const body: LeaveRequestBody = { ...form, end_session: oneDay ? form.start_session : form.end_session, reason: form.reason?.trim() || null };
  const ready = !!(form.leave_type_id && form.start_date && form.end_date && form.end_date >= form.start_date);
  const debounced = useDebouncedValue(JSON.stringify(body), 250);
  const preview = useQuery({
    queryKey: ["leave", "preview", debounced],
    queryFn: () => leaveApi.preview(JSON.parse(debounced) as LeaveRequestBody),
    enabled: ready,
    retry: false,
  });
  const save = useMutation({
    mutationFn: () => leaveApi.create(body),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["leave"] });
      toast("Leave requested.");
      onClose();
    },
    onError: (err) => setError(errorMessage(err, "Could not request leave")),
  });
  const selected = types.data?.find((t) => t.id === form.leave_type_id);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!ready) return setError("Choose the leave type and dates.");
    setError(null);
    save.mutate();
  };
  return (
    <Dialog title="Request leave" onClose={onClose} wide>
      <form onSubmit={submit} className="space-y-4">
        {error && <Alert>{error}</Alert>}
        <Field label="Leave type" htmlFor="lv-type" required>
          <Select id="lv-type" value={form.leave_type_id} onChange={(e) => set("leave_type_id", e.target.value)}>
            {types.data?.map((t) => (
              <option key={t.id} value={t.id}>
                {t.name}
              </option>
            ))}
          </Select>
        </Field>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="From" htmlFor="lv-start" required>
            <Input id="lv-start" type="date" value={form.start_date} onChange={(e) => setForm((f) => ({ ...f, start_date: e.target.value, end_date: f.end_date && f.end_date >= e.target.value ? f.end_date : e.target.value }))} />
          </Field>
          <Field label="To" htmlFor="lv-end" required>
            <Input id="lv-end" type="date" min={form.start_date} value={form.end_date} onChange={(e) => set("end_date", e.target.value)} />
          </Field>
        </div>
        {selected?.allow_half_day && (
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label={oneDay ? "Session" : "First day"} htmlFor="lv-s1">
              <Select id="lv-s1" value={form.start_session} onChange={(e) => set("start_session", e.target.value as LeaveSession)}>
                <option value="full">{SESSION_LABELS.full}</option>
                {oneDay && <option value="first_half">{SESSION_LABELS.first_half}</option>}
                <option value="second_half">{oneDay ? SESSION_LABELS.second_half : "From the second half"}</option>
              </Select>
            </Field>
            {!oneDay && (
              <Field label="Last day" htmlFor="lv-s2">
                <Select id="lv-s2" value={form.end_session} onChange={(e) => set("end_session", e.target.value as LeaveSession)}>
                  <option value="full">{SESSION_LABELS.full}</option>
                  <option value="first_half">Until the first half</option>
                </Select>
              </Field>
            )}
          </div>
        )}
        <Field label="Reason (optional)" htmlFor="lv-reason">
          <Textarea id="lv-reason" rows={2} value={form.reason ?? ""} onChange={(e) => set("reason", e.target.value)} maxLength={1000} />
        </Field>
        {preview.data && (
          <div className="rounded-lg bg-slate-50 p-3 text-sm" role="status" aria-live="polite">
            <p className="font-medium text-slate-900">
              {preview.data.days} day(s) of leave
              {preview.data.balance_after != null && ` · balance after: ${preview.data.balance_after}`}
            </p>
            {preview.data.excluded.length > 0 && (
              <p className="text-slate-600">
                Not counted: {preview.data.excluded.map((x) => `${formatDate(x.date)} (${x.name ?? x.reason.replace("_", " ")})`).join(", ")}
              </p>
            )}
            {preview.data.problems.map((p) => (
              <p key={p} className="text-danger">
                {p}
              </p>
            ))}
          </div>
        )}
        <div className="flex justify-end gap-3">
          <Button type="button" variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" loading={save.isPending} disabled={!ready || !!preview.data?.problems.length}>
            Request leave
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

function RequestsTable({
  rows,
  showEmployee,
  onCancel,
  onOpen,
  onAttached,
}: {
  rows: LeaveRequest[];
  showEmployee?: boolean;
  onCancel?: (r: LeaveRequest) => void;
  onOpen?: (r: LeaveRequest) => void;
  onAttached?: () => void;
}) {
  const today = todayIso();
  return (
    <div className="overflow-x-auto">
      <table className="min-w-full divide-y divide-slate-200 text-sm">
        <thead className="bg-slate-50">
          <tr>
            {showEmployee && <th scope="col" className={tableHeader}>Employee</th>}
            <th scope="col" className={tableHeader}>Type</th>
            <th scope="col" className={tableHeader}>Dates</th>
            <th scope="col" className={tableHeader}>Days</th>
            <th scope="col" className={tableHeader}>Status</th>
            <th scope="col" className={tableHeader}><span className="sr-only">Actions</span></th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100 bg-white">
          {rows.map((r) => (
            <tr key={r.id}>
              {showEmployee && <td className="px-4 py-3 font-medium text-slate-900">{r.employee?.full_name}</td>}
              <td className="px-4 py-3">{r.leave_type?.name}</td>
              <td className="px-4 py-3 whitespace-nowrap">
                {formatDate(r.start_date)}
                {r.end_date !== r.start_date && ` – ${formatDate(r.end_date)}`}
                {r.start_session !== "full" && <span className="text-xs text-slate-500"> ({SESSION_LABELS[r.start_session]})</span>}
              </td>
              <td className="px-4 py-3 tabular-nums">{r.days}</td>
              <td className="px-4 py-3">
                <StatusBadge map={REQUEST_STATUS} value={r.status} />
                {r.review_comment && <p className="text-xs text-slate-500">“{r.review_comment}”</p>}
              </td>
              <td className="px-4 py-3 text-right whitespace-nowrap">
                {r.has_attachment && (
                  <Button variant="ghost" onClick={() => essExtrasApi.downloadLeaveAttachment(r.id).catch((e) => toast(errorMessage(e, "Download failed"), "error"))}>
                    Attachment
                  </Button>
                )}
                {onCancel && r.status === "pending" && !r.has_attachment && (
                  <label className={buttonClass(r.attachment_required ? "secondary" : "ghost", "cursor-pointer")}>
                    {r.attachment_required ? "Attach document (required)" : "Attach document"}
                    <input
                      type="file"
                      className="sr-only"
                      accept="application/pdf,image/png,image/jpeg,image/webp"
                      onChange={(e) => {
                        const file = e.target.files?.[0];
                        e.target.value = "";
                        if (!file) return;
                        if (file.size > 5 * 1024 * 1024) return toast("The file must be at most 5 MB.", "error");
                        essExtrasApi
                          .uploadLeaveAttachment(r.id, file)
                          .then(() => (onAttached?.(), toast("Document attached.")))
                          .catch((err) => toast(errorMessage(err, "Could not attach the document"), "error"));
                      }}
                    />
                  </label>
                )}
                {onOpen && (
                  <Button variant="ghost" onClick={() => onOpen(r)}>
                    History
                  </Button>
                )}
                {onCancel && (r.status === "pending" || (r.status === "approved" && r.start_date > today)) && (
                  <Button variant="ghost" onClick={() => onCancel(r)}>
                    Cancel
                  </Button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function MyLeave() {
  const qc = useQueryClient();
  const [requesting, setRequesting] = useState(false);
  const [cancelling, setCancelling] = useState<LeaveRequest | null>(null);
  const [open, setOpen] = useState<LeaveRequest | null>(null);
  const mine = useQuery({ queryKey: ["leave", "requests", "mine"], queryFn: () => leaveApi.requests({ mine: true, page_size: 50 }) });
  const cancel = useMutation({
    mutationFn: (id: string) => leaveApi.cancel(id),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["leave"] });
      toast("Leave cancelled.");
      setCancelling(null);
    },
    onError: (err) => toast(errorMessage(err, "Could not cancel"), "error"),
  });
  return (
    <div className="space-y-6">
      <div className="flex justify-end">
        <Button onClick={() => setRequesting(true)}>
          <CalendarPlus className="size-4" aria-hidden="true" /> Request leave
        </Button>
      </div>
      <Balances />
      <Card title="My requests" className="overflow-hidden">
        {mine.isLoading ? (
          <TableSkeleton />
        ) : !mine.data?.items.length ? (
          <EmptyState title="No leave requests yet" />
        ) : (
          <RequestsTable rows={mine.data.items} onCancel={setCancelling} onOpen={setOpen} onAttached={() => qc.invalidateQueries({ queryKey: ["leave"] })} />
        )}
      </Card>
      {requesting && <RequestDialog onClose={() => setRequesting(false)} />}
      {cancelling && (
        <ConfirmDialog
          title="Cancel this leave?"
          confirmLabel="Cancel leave"
          busy={cancel.isPending}
          onConfirm={() => cancel.mutate(cancelling.id)}
          onCancel={() => setCancelling(null)}
        >
          {cancelling.status === "approved" ? "The days return to your balance." : "The request is withdrawn."}
        </ConfirmDialog>
      )}
      {open && (
        <Dialog title={`${open.leave_type?.name}: ${formatDate(open.start_date)}`} onClose={() => setOpen(null)}>
          <ApprovalHistory queryKey={["leave", "history", open.id]} load={() => leaveApi.history(open.id)} />
        </Dialog>
      )}
    </div>
  );
}

function TeamLeave() {
  const { canAny } = useAuth();
  const [range, setRange] = useState(() => monthRange(todayIso()));
  const calendar = useQuery({ queryKey: ["leave", "calendar", range], queryFn: () => leaveApi.calendar(range.start, range.end) });
  const days: string[] = [];
  if (range.start && range.end && range.end >= range.start) {
    for (let d = new Date(`${range.start}T00:00:00Z`); d <= new Date(`${range.end}T00:00:00Z`) && days.length < 62; d = new Date(d.getTime() + 86_400_000)) {
      days.push(d.toISOString().slice(0, 10));
    }
  }
  const byEmployee = new Map<string, { name: string; entries: NonNullable<typeof calendar.data>["entries"] }>();
  for (const e of calendar.data?.entries ?? []) {
    const row = byEmployee.get(e.employee.id) ?? { name: e.employee.full_name, entries: [] };
    row.entries.push(e);
    byEmployee.set(e.employee.id, row);
  }
  const holidays = new Set(calendar.data?.holidays.map((h) => h.date));
  return (
    <Card
      title="Team calendar"
      actions={
        canAny(Perm.LEAVE_READ_ALL, Perm.LEAVE_APPROVE) && (
          <Button variant="secondary" onClick={() => leaveApi.exportCsv(range.start, range.end).catch((e) => toast(errorMessage(e, "Export failed"), "error"))}>
            <Download className="size-4" aria-hidden="true" /> Export CSV
          </Button>
        )
      }
    >
      <div className="mb-4">
        <DateRange start={range.start} end={range.end} onChange={setRange} />
      </div>
      {calendar.isLoading ? (
        <TableSkeleton />
      ) : calendar.error ? (
        <ErrorState error={calendar.error} onRetry={() => calendar.refetch()} />
      ) : !byEmployee.size ? (
        <EmptyState title="Nobody is on leave in this range" />
      ) : (
        <div className="overflow-x-auto">
          <table className="text-xs" aria-label="Leave by employee and day">
            <thead>
              <tr>
                <th scope="col" className="sticky left-0 bg-white px-2 py-1 text-left font-semibold text-slate-600">Employee</th>
                {days.map((d) => (
                  <th key={d} scope="col" className={holidays.has(d) ? "px-1 text-brand-700" : "px-1 text-slate-500"} title={d}>
                    {Number(d.slice(8))}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {[...byEmployee.entries()].map(([id, row]) => (
                <tr key={id}>
                  <th scope="row" className="sticky left-0 bg-white px-2 py-1 text-left font-medium whitespace-nowrap text-slate-800">{row.name}</th>
                  {days.map((d) => {
                    const e = row.entries.find((x) => x.start_date <= d && x.end_date >= d);
                    return (
                      <td key={d} className="px-0.5 py-1">
                        {e ? (
                          <span
                            className={`block h-5 w-5 rounded ${e.status === "approved" ? "bg-brand-500" : "bg-brand-200"}`}
                            title={`${e.leave_type.name} (${e.status})`}
                            aria-label={`${row.name}: ${e.leave_type.name} on ${d}, ${e.status}`}
                          />
                        ) : (
                          <span className="block h-5 w-5 rounded bg-slate-50" />
                        )}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
          <p className="mt-3 text-xs text-slate-500">Dark: approved · light: pending · highlighted dates are holidays.</p>
        </div>
      )}
    </Card>
  );
}

export function LeavePage() {
  const { can, canAny } = useAuth();
  const [params, setParams] = useSearchParams();
  const tabs: TabItem[] = [
    ...(can(Perm.LEAVE_REQUEST) ? [{ id: "mine", label: "My leave" }] : []),
    ...(canAny(Perm.LEAVE_APPROVE, Perm.LEAVE_READ_ALL) ? [{ id: "team", label: "Team calendar" }] : []),
  ];
  const active = tabs.find((t) => t.id === params.get("tab"))?.id ?? tabs[0]?.id ?? "mine";
  return (
    <>
      <PageHeader title="Leave" description="Weekly offs and holidays are not counted as leave unless your policy says so." />
      {tabs.length > 1 && <Tabs tabs={tabs} active={active} onChange={(id) => setParams({ tab: id }, { replace: true })} label="Leave sections" />}
      <TabPanel id={active}>{active === "mine" ? <MyLeave /> : <TeamLeave />}</TabPanel>
    </>
  );
}
