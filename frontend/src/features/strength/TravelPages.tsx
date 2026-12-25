import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Paperclip, Plane, Plus } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";

import { ApiError } from "@/api/client";
import { travelApi } from "@/api/strength";
import { Pagination } from "@/components/Pagination";
import { ConfirmDialog, FileUpload, TableSkeleton, TabPanel, Tabs, toast, type TabItem } from "@/components/feedback";
import { Dialog } from "@/components/subscription";
import { Alert, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select, StatTile, Textarea } from "@/components/ui";
import { errorMessage, tableHeader } from "@/features/admin/components";
import { useAuth } from "@/features/auth/AuthProvider";
import { StatusPill, useOrgOptions } from "@/features/strength/shared";
import { NotFoundPage } from "@/pages/StatusPages";
import type { TravelDetail, TravelRequest, TravelStatus, TravelWrite } from "@/types/strength";
import { formatDate, formatDateTime, formatMoney, todayIso } from "@/utils/format";
import { Perm } from "@/utils/permissions";

export const TRAVEL_STATUS: Record<TravelStatus, { label: string; tone: "gray" | "indigo" | "green" | "red" | "amber" }> = {
  draft: { label: "Draft", tone: "gray" },
  submitted: { label: "Submitted", tone: "amber" },
  under_review: { label: "Under review", tone: "amber" },
  approved: { label: "Approved", tone: "green" },
  rejected: { label: "Rejected", tone: "red" },
  cancelled: { label: "Withdrawn", tone: "gray" },
  completed: { label: "Completed", tone: "indigo" },
};

function TripTable({ items, showEmployee }: { items: TravelRequest[]; showEmployee: boolean }) {
  return (
    <div className="overflow-x-auto">
      <table className="min-w-full divide-y divide-slate-200 text-sm">
        <thead className="bg-slate-50">
          <tr>
            <th scope="col" className={tableHeader}>Trip</th>
            {showEmployee && <th scope="col" className={tableHeader}>Employee</th>}
            <th scope="col" className={tableHeader}>Dates</th>
            <th scope="col" className={tableHeader}>Estimate</th>
            <th scope="col" className={tableHeader}>Status</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100 bg-white">
          {items.map((t) => (
            <tr key={t.id}>
              <td className="px-4 py-3">
                <Link to={`/travel/${t.id}`} className="font-medium text-slate-900 hover:text-brand-800">{t.destination}</Link>
                <p className="max-w-xs truncate text-xs text-slate-500">{t.purpose}</p>
              </td>
              {showEmployee && (
                <td className="px-4 py-3">{t.employee.full_name}<p className="text-xs text-slate-500">{t.department}</p></td>
              )}
              <td className="px-4 py-3 whitespace-nowrap text-slate-600">{formatDate(t.start_date)} – {formatDate(t.end_date)}<p className="text-xs text-slate-500">{t.days} day{t.days > 1 ? "s" : ""}</p></td>
              <td className="px-4 py-3 tabular-nums">{formatMoney(t.estimated_amount, t.currency)}</td>
              <td className="px-4 py-3"><StatusPill status={t.status} map={TRAVEL_STATUS} /></td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function TripList({ mine }: { mine: boolean }) {
  const [status, setStatus] = useState(mine ? "" : "pending");
  const [departmentId, setDepartmentId] = useState("");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [page, setPage] = useState(1);
  const { departments } = useOrgOptions();
  const query = {
    mine,
    pending: status === "pending" || undefined,
    status: status && status !== "pending" ? status : undefined,
    department_id: departmentId || undefined,
    start: start || undefined,
    end: end || undefined,
    page,
  };
  const list = useQuery({ queryKey: ["travel", "list", query], queryFn: () => travelApi.list(query) });
  return (
    <Card className="overflow-hidden [&>div]:p-0">
      <div className="grid gap-3 border-b border-slate-100 p-4 sm:grid-cols-4">
        <Select aria-label="Status" value={status} onChange={(e) => (setStatus(e.target.value), setPage(1))}>
          <option value="">All statuses</option>
          <option value="pending">Waiting for a decision</option>
          {Object.entries(TRAVEL_STATUS).map(([v, m]) => <option key={v} value={v}>{m.label}</option>)}
        </Select>
        {!mine && (
          <Select aria-label="Department" value={departmentId} onChange={(e) => (setDepartmentId(e.target.value), setPage(1))}>
            <option value="">All departments</option>
            {departments.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
          </Select>
        )}
        <Input type="date" aria-label="Travelling from" value={start} onChange={(e) => (setStart(e.target.value), setPage(1))} />
        <Input type="date" aria-label="Travelling until" value={end} onChange={(e) => (setEnd(e.target.value), setPage(1))} />
      </div>
      {list.isLoading ? (
        <TableSkeleton />
      ) : list.error ? (
        <div className="p-4"><ErrorState error={list.error} onRetry={() => list.refetch()} /></div>
      ) : !list.data?.items.length ? (
        <EmptyState title="No travel requests" description={mine ? "Request a trip with “New trip”." : undefined} />
      ) : (
        <>
          <TripTable items={list.data.items} showEmployee={!mine} />
          <Pagination page={page} pages={list.data.pages} total={list.data.total} pageSize={25} onPageChange={setPage} />
        </>
      )}
    </Card>
  );
}

function Budgets() {
  const [year, setYear] = useState(new Date().getFullYear());
  const s = useQuery({ queryKey: ["travel", "summary", year], queryFn: () => travelApi.summary(year) });
  return (
    <div className="space-y-4">
      <Select aria-label="Year" className="w-32" value={year} onChange={(e) => setYear(Number(e.target.value))}>
        {[0, 1, 2].map((d) => <option key={d} value={new Date().getFullYear() - d}>{new Date().getFullYear() - d}</option>)}
      </Select>
      {s.isLoading ? (
        <LoadingState />
      ) : s.error || !s.data ? (
        <ErrorState error={s.error} />
      ) : (
        <>
          <div className="grid gap-4 sm:grid-cols-3">
            {s.data.totals.length ? (
              s.data.totals.map((t) => <StatTile key={t.currency} label={`Approved estimates (${t.currency})`} value={formatMoney(t.estimated_amount, t.currency)} hint={`${t.trips} trips`} />)
            ) : (
              <StatTile label="Approved estimates" value="—" hint="No approved trips" />
            )}
            <StatTile label="Waiting for a decision" value={s.data.pending} />
          </div>
          <p className="text-sm text-slate-500">Estimated budgets of approved and completed trips by start month. These are estimates entered by employees, not bookings or actual spend.</p>
          <Card title="By department" className="overflow-hidden [&>div]:p-0">
            <div className="overflow-x-auto">
              <table className="min-w-full divide-y divide-slate-200 text-sm">
                <thead className="bg-slate-50">
                  <tr>
                    <th scope="col" className={tableHeader}>Department</th>
                    <th scope="col" className={tableHeader}>Trips</th>
                    <th scope="col" className={tableHeader}>Estimated</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 bg-white">
                  {s.data.by_department.map((r) => (
                    <tr key={`${r.key}-${r.currency}`}>
                      <td className="px-4 py-3">{r.key}</td>
                      <td className="px-4 py-3 tabular-nums">{r.trips}</td>
                      <td className="px-4 py-3 tabular-nums">{formatMoney(r.estimated_amount, r.currency)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>
        </>
      )}
    </div>
  );
}

export function TravelPage() {
  const { can } = useAuth();
  const [params, setParams] = useSearchParams();
  const [creating, setCreating] = useState(false);
  const tabs: TabItem[] = [
    ...(can(Perm.TRAVEL_REQUEST) ? [{ id: "mine", label: "My trips" }] : []),
    ...(can(Perm.TRAVEL_APPROVE) || can(Perm.TRAVEL_READ_ALL) ? [{ id: "team", label: can(Perm.TRAVEL_READ_ALL) ? "All requests" : "My team" }] : []),
    ...(can(Perm.TRAVEL_READ_ALL) ? [{ id: "budgets", label: "Budgets" }] : []),
  ];
  const active = tabs.some((t) => t.id === params.get("tab")) ? params.get("tab")! : tabs[0]?.id ?? "mine";
  return (
    <>
      <PageHeader
        title="Travel"
        description="Request work trips and track approvals. Approval records permission and an estimated budget; ConnectHiveCRM does not book flights, hotels or transport."
        actions={can(Perm.TRAVEL_REQUEST) && <Button onClick={() => setCreating(true)}><Plus className="size-4" aria-hidden="true" /> New trip</Button>}
      />
      <Tabs tabs={tabs} active={active} onChange={(id) => setParams({ tab: id })} label="Travel views" />
      <TabPanel id={active}>
        {active === "mine" && <TripList mine />}
        {active === "team" && <TripList mine={false} />}
        {active === "budgets" && <Budgets />}
      </TabPanel>
      {creating && <TripDialog onClose={() => setCreating(false)} />}
    </>
  );
}

function TripDialog({ trip, onClose }: { trip?: TravelDetail; onClose: () => void }) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const [form, setForm] = useState<TravelWrite>({
    purpose: trip?.purpose ?? "",
    origin: trip?.origin ?? "",
    destination: trip?.destination ?? "",
    start_date: trip?.start_date ?? "",
    end_date: trip?.end_date ?? "",
    estimated_amount: trip?.estimated_amount ?? "0",
    currency: trip?.currency ?? "INR",
    notes: trip?.notes ?? "",
  });
  const [error, setError] = useState<string | null>(null);
  const set = (k: keyof TravelWrite) => (v: string) => setForm((f) => ({ ...f, [k]: v }));
  const save = useMutation({
    mutationFn: (submit: boolean) => {
      const body = { ...form, origin: form.origin || null, notes: form.notes || null, currency: form.currency.toUpperCase() };
      return trip ? travelApi.update(trip.id, { ...body, version: trip.version }) : travelApi.create({ ...body, submit });
    },
    onSuccess: (t) => {
      qc.invalidateQueries({ queryKey: ["travel"] });
      toast(t.status === "draft" ? "Draft saved." : "Trip submitted for approval.");
      onClose();
      navigate(`/travel/${t.id}`);
    },
    onError: (e) => setError(errorMessage(e, "The trip could not be saved")),
  });
  const submit = (e: FormEvent, send: boolean) => {
    e.preventDefault();
    setError(null);
    if (!form.destination.trim() || form.purpose.trim().length < 3) return setError("Enter the destination and the purpose.");
    if (!form.start_date || !form.end_date) return setError("Enter the travel dates.");
    if (form.end_date < form.start_date) return setError("The trip must end on or after its start date.");
    if (send && form.start_date < todayIso()) return setError("A trip in the past cannot be submitted.");
    save.mutate(send);
  };
  return (
    <Dialog title={trip ? "Edit trip" : "New trip"} onClose={onClose} wide>
      <form onSubmit={(e) => submit(e, false)} noValidate className="grid gap-4 sm:grid-cols-2">
        {error && <div className="sm:col-span-2"><Alert>{error}</Alert></div>}
        <Field label="Destination" htmlFor="tr-dest" required>
          <Input id="tr-dest" maxLength={120} value={form.destination} onChange={(e) => set("destination")(e.target.value)} />
        </Field>
        <Field label="From (optional)" htmlFor="tr-origin">
          <Input id="tr-origin" maxLength={120} value={form.origin ?? ""} onChange={(e) => set("origin")(e.target.value)} />
        </Field>
        <Field label="Purpose" htmlFor="tr-purpose" required className="sm:col-span-2">
          <Input id="tr-purpose" maxLength={300} value={form.purpose} onChange={(e) => set("purpose")(e.target.value)} />
        </Field>
        <Field label="Start date" htmlFor="tr-start" required>
          <Input id="tr-start" type="date" value={form.start_date} onChange={(e) => set("start_date")(e.target.value)} />
        </Field>
        <Field label="End date" htmlFor="tr-end" required>
          <Input id="tr-end" type="date" value={form.end_date} min={form.start_date || undefined} onChange={(e) => set("end_date")(e.target.value)} />
        </Field>
        <Field label="Estimated cost" htmlFor="tr-amount">
          <Input id="tr-amount" type="number" min="0" step="0.01" inputMode="decimal" value={form.estimated_amount} onChange={(e) => set("estimated_amount")(e.target.value)} />
        </Field>
        <Field label="Currency" htmlFor="tr-cur">
          <Input id="tr-cur" maxLength={3} value={form.currency} onChange={(e) => set("currency")(e.target.value.toUpperCase())} />
        </Field>
        <Field label="Notes" htmlFor="tr-notes" className="sm:col-span-2">
          <Textarea id="tr-notes" rows={3} maxLength={5000} value={form.notes ?? ""} onChange={(e) => set("notes")(e.target.value)} />
        </Field>
        <div className="flex flex-wrap justify-end gap-3 sm:col-span-2">
          <Button variant="secondary" onClick={onClose}>Cancel</Button>
          <Button type="submit" variant="secondary" loading={save.isPending && save.variables === false}>Save draft</Button>
          {!trip && <Button onClick={(e) => submit(e as unknown as FormEvent, true)} loading={save.isPending && save.variables === true}>Submit for approval</Button>}
        </div>
      </form>
    </Dialog>
  );
}

export function TravelDetailPage() {
  const { id = "" } = useParams();
  const trip = useQuery({ queryKey: ["travel", "one", id], queryFn: () => travelApi.get(id) });
  if (trip.isLoading) return <LoadingState />;
  if (trip.error instanceof ApiError && trip.error.status === 404) return <NotFoundPage />;
  if (trip.error || !trip.data) return <ErrorState error={trip.error} onRetry={() => trip.refetch()} />;
  return <TripView trip={trip.data} />;
}

function TripView({ trip }: { trip: TravelDetail }) {
  const qc = useQueryClient();
  const [editing, setEditing] = useState(false);
  const [decision, setDecision] = useState<"approve" | "reject" | "withdraw" | null>(null);
  const [comment, setComment] = useState("");
  const act = useMutation({
    mutationFn: (fn: () => Promise<TravelDetail>) => fn(),
    onSuccess: (t) => {
      qc.setQueryData(["travel", "one", t.id], t);
      qc.invalidateQueries({ queryKey: ["travel", "list"] });
      setDecision(null);
      setComment("");
    },
    onError: (e) => toast(errorMessage(e, "The action failed"), "error"),
  });
  const upload = useMutation({
    mutationFn: (file: File) => travelApi.attach(trip.id, file),
    onSuccess: (t) => (qc.setQueryData(["travel", "one", t.id], t), toast("Document added.")),
    onError: (e) => toast(errorMessage(e, "The file could not be uploaded"), "error"),
  });
  const decide = () => {
    if (decision === "approve") act.mutate(() => travelApi.approve(trip.id, comment));
    else if (decision === "reject") act.mutate(() => travelApi.reject(trip.id, comment));
    else if (decision === "withdraw") act.mutate(() => travelApi.withdraw(trip.id, comment));
  };
  const undecided = trip.status === "draft" || trip.status === "submitted" || trip.status === "under_review";
  return (
    <>
      <PageHeader
        title={`Trip to ${trip.destination}`}
        description={<span className="flex flex-wrap items-center gap-2"><StatusPill status={trip.status} map={TRAVEL_STATUS} /> {trip.employee.full_name} · {formatDate(trip.start_date)} – {formatDate(trip.end_date)}</span>}
        actions={<Link to="/travel" className="text-sm font-medium text-brand-700 hover:underline">← Travel</Link>}
      />
      <div className="grid gap-6 lg:grid-cols-3">
        <div className="space-y-6 lg:col-span-2">
          <Card title="Details">
            <dl className="grid gap-4 text-sm sm:grid-cols-2">
              <div><dt className="text-slate-500">Purpose</dt><dd className="text-slate-900">{trip.purpose}</dd></div>
              <div><dt className="text-slate-500">Route</dt><dd className="text-slate-900">{trip.origin ? `${trip.origin} → ` : ""}{trip.destination}</dd></div>
              <div><dt className="text-slate-500">Dates</dt><dd className="text-slate-900">{formatDate(trip.start_date)} – {formatDate(trip.end_date)} ({trip.days} days)</dd></div>
              <div><dt className="text-slate-500">Estimated cost</dt><dd className="text-slate-900 tabular-nums">{formatMoney(trip.estimated_amount, trip.currency)}</dd></div>
              {trip.notes && <div className="sm:col-span-2"><dt className="text-slate-500">Notes</dt><dd className="whitespace-pre-line text-slate-900">{trip.notes}</dd></div>}
              {trip.decision_comment && <div className="sm:col-span-2"><dt className="text-slate-500">Reviewer comment</dt><dd className="text-slate-900">{trip.decision_comment}{trip.decided_by && ` — ${trip.decided_by}`}</dd></div>}
            </dl>
            {trip.status === "approved" && <p className="mt-4 flex items-center gap-2 rounded-lg bg-brand-50 p-3 text-sm text-slate-700"><Plane className="size-4 text-brand-700" aria-hidden="true" /> Approved. Book travel through your company's usual process; nothing has been booked by ConnectHiveCRM.</p>}
          </Card>
          <Card title="Supporting documents">
            {trip.attachments.length === 0 ? (
              <p className="text-sm text-slate-500">No documents.</p>
            ) : (
              <ul className="space-y-2 text-sm">
                {trip.attachments.map((a) => (
                  <li key={a.id}>
                    <button type="button" className="inline-flex items-center gap-2 font-medium text-brand-700 hover:underline" onClick={() => travelApi.download(trip.id, a.id, a.name ?? "document").catch((e) => toast(errorMessage(e, "Download failed"), "error"))}>
                      <Paperclip className="size-4" aria-hidden="true" /> {a.name ?? "Document"}
                    </button>
                    <span className="ml-2 text-xs text-slate-500">{formatDateTime(a.uploaded_at)}</span>
                  </li>
                ))}
              </ul>
            )}
            {trip.can_withdraw && undecided && (
              <div className="mt-4">
                <FileUpload label="Add a document" accept="application/pdf,image/png,image/jpeg,image/webp,.docx,.xlsx" hint="PDF, image, DOCX or XLSX, up to 5 MB" maxBytes={5 * 1024 * 1024} disabled={upload.isPending} onFile={(f) => upload.mutate(f)} />
              </div>
            )}
          </Card>
        </div>
        <div className="space-y-6">
          <Card title="Actions">
            <div className="flex flex-wrap gap-2">
              {trip.can_edit && <Button variant="secondary" onClick={() => setEditing(true)}>Edit</Button>}
              {trip.can_submit && <Button loading={act.isPending} onClick={() => act.mutate(() => travelApi.submit(trip.id))}>Submit for approval</Button>}
              {trip.can_review && trip.status === "submitted" && <Button variant="secondary" onClick={() => act.mutate(() => travelApi.review(trip.id))}>Start review</Button>}
              {trip.can_review && <Button onClick={() => setDecision("approve")}>Approve</Button>}
              {trip.can_review && <Button variant="secondary" onClick={() => setDecision("reject")}>Reject</Button>}
              {trip.can_complete && <Button variant="secondary" onClick={() => act.mutate(() => travelApi.complete(trip.id))}>Mark completed</Button>}
              {trip.can_withdraw && <Button variant="ghost" onClick={() => setDecision("withdraw")}>Withdraw</Button>}
            </div>
            {!trip.can_edit && !trip.can_review && !trip.can_withdraw && !trip.can_complete && <p className="text-sm text-slate-500">No actions available.</p>}
          </Card>
          <Card title="History">
            <ol className="space-y-2 text-sm">
              {trip.history.map((h, i) => (
                <li key={i}>
                  <span className="font-medium capitalize text-slate-800">{h.action.replaceAll("_", " ")}</span>
                  <span className="block text-xs text-slate-500">{formatDateTime(h.at)}{h.actor && ` · ${h.actor}`}</span>
                  {h.comment && <span className="block text-xs text-slate-600">“{h.comment}”</span>}
                </li>
              ))}
              {trip.history.length === 0 && <li className="text-slate-500">Not submitted yet.</li>}
            </ol>
          </Card>
        </div>
      </div>
      {editing && <TripDialog trip={trip} onClose={() => setEditing(false)} />}
      {decision && (
        <ConfirmDialog
          title={{ approve: "Approve this trip?", reject: "Reject this trip?", withdraw: "Withdraw this request?" }[decision]}
          confirmLabel={{ approve: "Approve", reject: "Reject", withdraw: "Withdraw" }[decision]}
          busy={act.isPending}
          onCancel={() => setDecision(null)}
          onConfirm={() => {
            if (decision === "reject" && !comment.trim()) return toast("Give a reason for the rejection.", "error");
            decide();
          }}
        >
          <Field label={decision === "reject" ? "Reason (required)" : "Comment (optional)"} htmlFor="tr-comment">
            <Textarea id="tr-comment" rows={3} maxLength={1000} value={comment} onChange={(e) => setComment(e.target.value)} />
          </Field>
        </ConfirmDialog>
      )}
    </>
  );
}
