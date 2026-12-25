import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router";

import { feedbackApi, oneOnOneApi, type FeedbackEntry, type FeedbackKind, type FeedbackRequest, type MeetingDetail } from "@/api/phase18";
import { Tabs, toast } from "@/components/feedback";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select, Textarea } from "@/components/ui";
import { useAuth } from "@/features/auth/AuthProvider";
import { formatDate, formatDateTime } from "@/utils/format";
import { Perm } from "@/utils/permissions";

import { ColleaguePicker, errorText } from "./shared";

const KIND_TONE: Record<FeedbackKind, "green" | "amber" | "blue"> = { praise: "green", constructive: "amber", general: "blue" };

function GiveFeedback({ request, onDone }: { request?: FeedbackRequest; onDone?: () => void }) {
  const qc = useQueryClient();
  const [recipient, setRecipient] = useState(request?.subject_employee_id ?? "");
  const [kind, setKind] = useState<FeedbackKind>("praise");
  const [visibility, setVisibility] = useState<"shared" | "manager_only">("shared");
  const [body, setBody] = useState("");
  const tooShort = body.trim().length > 0 && body.trim().length < 3;
  const give = useMutation({
    mutationFn: () => feedbackApi.give({ recipient_employee_id: recipient, kind, visibility, body: body.trim(), request_id: request?.id ?? null }),
    onSuccess: () => {
      toast("Feedback sent.");
      setBody("");
      if (!request) setRecipient("");
      void qc.invalidateQueries({ queryKey: ["feedback"] });
      onDone?.();
    },
    onError: (e) => toast(errorText(e, "Could not send feedback"), "error"),
  });
  return (
    <form
      className="grid gap-3 sm:grid-cols-2"
      onSubmit={(e) => {
        e.preventDefault();
        give.mutate();
      }}
    >
      {!request && (
        <Field label="For" htmlFor="fb-to" required className="sm:col-span-2">
          <ColleaguePicker id="fb-to" value={recipient} onChange={setRecipient} />
        </Field>
      )}
      <Field label="Kind" htmlFor="fb-kind">
        <Select id="fb-kind" value={kind} onChange={(e) => setKind(e.target.value as FeedbackKind)}>
          <option value="praise">Praise</option>
          <option value="constructive">Constructive</option>
          <option value="general">General</option>
        </Select>
      </Field>
      <Field label="Who can see it" htmlFor="fb-vis">
        <Select id="fb-vis" value={visibility} onChange={(e) => setVisibility(e.target.value as "shared" | "manager_only")}>
          <option value="shared">The person and their managers</option>
          <option value="manager_only">Only their managers</option>
        </Select>
      </Field>
      <Field label="Feedback" htmlFor="fb-body" required className="sm:col-span-2" error={tooShort ? "At least 3 characters" : undefined}>
        <Textarea id="fb-body" rows={3} maxLength={4000} value={body} aria-invalid={tooShort} onChange={(e) => setBody(e.target.value)} />
      </Field>
      <div>
        <Button type="submit" loading={give.isPending} disabled={!recipient || body.trim().length < 3}>
          Send feedback
        </Button>
      </div>
    </form>
  );
}

function EntryList({ scope, canRemove }: { scope: "received" | "given" | "team" | "all"; canRemove: boolean }) {
  const qc = useQueryClient();
  const list = useQuery({ queryKey: ["feedback", scope], queryFn: () => feedbackApi.list({ scope }) });
  const [removing, setRemoving] = useState<{ id: string; reason: string } | null>(null);
  const remove = useMutation({
    mutationFn: () => feedbackApi.remove(removing!.id, removing!.reason.trim()),
    onSuccess: () => {
      toast("Feedback removed.");
      setRemoving(null);
      void qc.invalidateQueries({ queryKey: ["feedback"] });
    },
    onError: (e) => toast(errorText(e, "Could not remove"), "error"),
  });
  if (list.isLoading) return <LoadingState />;
  if (list.isError) return <ErrorState error={list.error} onRetry={() => void list.refetch()} />;
  const items: FeedbackEntry[] = list.data?.items ?? [];
  return (
    <>
      {list.data?.notice && <p className="mb-3 text-xs text-slate-500">{list.data.notice}</p>}
      {!items.length ? (
        <EmptyState title="No feedback here yet" />
      ) : (
        <ul className="divide-y divide-slate-100 text-sm">
          {items.map((f) => (
            <li key={f.id} className="space-y-1 py-3">
              <div className="flex flex-wrap items-center gap-2">
                <Badge tone={KIND_TONE[f.kind]}>{f.kind}</Badge>
                <span className="text-slate-600">
                  {scope === "given" ? `To ${f.recipient ?? "—"}` : `${f.giver ? `From ${f.giver}` : "From a colleague"}${scope !== "received" ? ` to ${f.recipient ?? "—"}` : ""}`}
                </span>
                {f.visibility === "manager_only" && <Badge tone="gray">Managers only</Badge>}
                <span className="ml-auto text-xs text-slate-500">{formatDateTime(f.created_at)}</span>
              </div>
              <p className="whitespace-pre-wrap text-slate-800">{f.body}</p>
              {canRemove &&
                (removing?.id === f.id ? (
                  <div className="flex flex-wrap items-end gap-2">
                    <Field label="Reason for removal" htmlFor={`rm-${f.id}`}>
                      <Input id={`rm-${f.id}`} maxLength={500} value={removing.reason} onChange={(e) => setRemoving({ id: f.id, reason: e.target.value })} />
                    </Field>
                    <Button variant="danger" loading={remove.isPending} disabled={removing.reason.trim().length < 5} onClick={() => remove.mutate()}>
                      Remove
                    </Button>
                    <Button variant="ghost" onClick={() => setRemoving(null)}>
                      Cancel
                    </Button>
                  </div>
                ) : (
                  <Button variant="ghost" onClick={() => setRemoving({ id: f.id, reason: "" })}>
                    Remove
                  </Button>
                ))}
            </li>
          ))}
        </ul>
      )}
    </>
  );
}

function Requests() {
  const qc = useQueryClient();
  const incoming = useQuery({ queryKey: ["feedback", "requests", "incoming"], queryFn: () => feedbackApi.requests({ direction: "incoming", status: "open" }) });
  const outgoing = useQuery({ queryKey: ["feedback", "requests", "outgoing"], queryFn: () => feedbackApi.requests({ direction: "outgoing" }) });
  const [answering, setAnswering] = useState<string | null>(null);
  const [responder, setResponder] = useState("");
  const [about, setAbout] = useState("");
  const [message, setMessage] = useState("");
  const [due, setDue] = useState("");
  const refresh = () => void qc.invalidateQueries({ queryKey: ["feedback"] });
  const ask = useMutation({
    mutationFn: () => feedbackApi.request({ responder_user_id: responder, subject_employee_id: about || null, message: message.trim() || null, due_date: due || null }),
    onSuccess: () => {
      toast("Feedback requested.");
      setResponder("");
      setAbout("");
      setMessage("");
      setDue("");
      refresh();
    },
    onError: (e) => toast(errorText(e, "Could not send the request"), "error"),
  });
  const close = useMutation({
    mutationFn: ({ id, how }: { id: string; how: "decline" | "cancel" }) => (how === "decline" ? feedbackApi.decline(id) : feedbackApi.cancel(id)),
    onSuccess: refresh,
    onError: (e) => toast(errorText(e, "Could not update the request"), "error"),
  });
  return (
    <div className="grid gap-6 lg:grid-cols-2">
      <Card title="Asked of me">
        {incoming.isLoading ? (
          <LoadingState />
        ) : incoming.isError ? (
          <ErrorState error={incoming.error} />
        ) : !incoming.data?.items.length ? (
          <EmptyState title="No open requests" />
        ) : (
          <ul className="divide-y divide-slate-100 text-sm">
            {incoming.data.items.map((r) => (
              <li key={r.id} className="space-y-2 py-3">
                <p>
                  <span className="font-medium">{r.requester}</span> asks for feedback{r.subject ? ` on ${r.subject}` : ""}
                  {r.due_date && <span className="text-xs text-slate-500"> · by {formatDate(r.due_date)}</span>}
                </p>
                {r.message && <p className="text-slate-600">{r.message}</p>}
                {answering === r.id ? (
                  <GiveFeedback request={r} onDone={() => setAnswering(null)} />
                ) : (
                  <div className="flex gap-2">
                    <Button variant="secondary" onClick={() => setAnswering(r.id)}>
                      Respond
                    </Button>
                    <Button variant="ghost" onClick={() => close.mutate({ id: r.id, how: "decline" })}>
                      Decline
                    </Button>
                  </div>
                )}
              </li>
            ))}
          </ul>
        )}
      </Card>
      <Card title="Request feedback">
        <form
          className="grid gap-3"
          onSubmit={(e) => {
            e.preventDefault();
            ask.mutate();
          }}
        >
          <Field label="Ask" htmlFor="rq-who" required>
            <ColleaguePicker id="rq-who" value={responder} onChange={setResponder} by="user" />
          </Field>
          <Field label="About" htmlFor="rq-about" hint="Empty: about you. Managers may ask about a report">
            <ColleaguePicker id="rq-about" value={about} onChange={setAbout} />
          </Field>
          <Field label="Message" htmlFor="rq-msg">
            <Input id="rq-msg" maxLength={1000} value={message} onChange={(e) => setMessage(e.target.value)} />
          </Field>
          <Field label="Due date" htmlFor="rq-due">
            <Input id="rq-due" type="date" value={due} onChange={(e) => setDue(e.target.value)} />
          </Field>
          <div>
            <Button type="submit" loading={ask.isPending} disabled={!responder}>
              Send request
            </Button>
          </div>
        </form>
        {outgoing.data?.items.length ? (
          <ul className="mt-4 divide-y divide-slate-100 border-t border-slate-100 text-sm">
            {outgoing.data.items.map((r) => (
              <li key={r.id} className="flex flex-wrap items-center gap-2 py-2">
                <span>
                  {r.responder}
                  {r.subject ? ` on ${r.subject}` : ""}
                </span>
                <Badge tone={r.status === "open" ? "indigo" : r.status === "completed" ? "green" : "gray"}>{r.status}</Badge>
                {r.status === "open" && (
                  <Button variant="ghost" className="ml-auto" onClick={() => close.mutate({ id: r.id, how: "cancel" })}>
                    Cancel
                  </Button>
                )}
              </li>
            ))}
          </ul>
        ) : null}
      </Card>
    </div>
  );
}

/** Continuous feedback (Phase 18). Feedback informs conversations; it never decides pay, promotion or employment. */
export function FeedbackPage() {
  const { can, canAny } = useAuth();
  const tabs = [
    { id: "received", label: "Received" },
    { id: "given", label: "Given" },
    { id: "give", label: "Give feedback" },
    { id: "requests", label: "Requests" },
    canAny(Perm.EMPLOYEES_READ_TEAM, Perm.PERFORMANCE_READ_ALL) && { id: "team", label: "My team" },
    can(Perm.PERFORMANCE_READ_ALL) && { id: "all", label: "Company" },
  ].filter((t): t is { id: string; label: string } => !!t);
  const [active, setActive] = useState("received");
  const canRemove = can(Perm.PERFORMANCE_MANAGE);
  return (
    <div>
      <PageHeader title="Feedback" description="Give, request and read feedback at any time." />
      <Alert tone="green">Feedback is a record for conversations and development. It is not used to decide pay, promotion or employment.</Alert>
      <div className="mt-4">
        <Tabs tabs={tabs} active={active} onChange={setActive} label="Feedback" />
        {active === "give" ? (
          <Card title="Give feedback">
            <GiveFeedback />
          </Card>
        ) : active === "requests" ? (
          <Requests />
        ) : (
          <Card>
            <EntryList scope={active as "received" | "given" | "team" | "all"} canRemove={canRemove && (active === "all" || active === "team")} />
          </Card>
        )}
      </div>
    </div>
  );
}

// --- 1:1 meetings -------------------------------------------------------------------------------

function ScheduleMeeting() {
  const qc = useQueryClient();
  const [withEmp, setWithEmp] = useState("");
  const [when, setWhen] = useState("");
  const [duration, setDuration] = useState(30);
  const [recurrence, setRecurrence] = useState("none");
  const [title, setTitle] = useState("");
  const [agenda, setAgenda] = useState("");
  const past = when && new Date(when).getTime() <= Date.now();
  const create = useMutation({
    mutationFn: () =>
      oneOnOneApi.create({
        with_employee_id: withEmp,
        scheduled_at: new Date(when).toISOString(),
        duration_minutes: duration,
        recurrence,
        title: title.trim() || null,
        agenda: agenda
          .split("\n")
          .map((t) => t.trim())
          .filter(Boolean)
          .slice(0, 30)
          .map((text) => ({ text, done: false })),
      }),
    onSuccess: () => {
      toast("1:1 scheduled.");
      setWithEmp("");
      setWhen("");
      setTitle("");
      setAgenda("");
      void qc.invalidateQueries({ queryKey: ["one-on-ones"] });
    },
    onError: (e) => toast(errorText(e, "Could not schedule"), "error"),
  });
  return (
    <Card title="Schedule a 1:1">
      <form
        className="grid gap-3 sm:grid-cols-2"
        onSubmit={(e) => {
          e.preventDefault();
          create.mutate();
        }}
      >
        <Field label="With" htmlFor="oo-with" required hint="Your manager or someone in your reporting line" className="sm:col-span-2">
          <ColleaguePicker id="oo-with" value={withEmp} onChange={setWithEmp} />
        </Field>
        <Field label="When" htmlFor="oo-when" required error={past ? "Choose a time in the future" : undefined}>
          <Input id="oo-when" type="datetime-local" value={when} aria-invalid={!!past} onChange={(e) => setWhen(e.target.value)} />
        </Field>
        <Field label="Duration (minutes)" htmlFor="oo-dur">
          <Input id="oo-dur" type="number" min={5} max={480} value={duration} onChange={(e) => setDuration(Number(e.target.value))} />
        </Field>
        <Field label="Repeats" htmlFor="oo-rec">
          <Select id="oo-rec" value={recurrence} onChange={(e) => setRecurrence(e.target.value)}>
            <option value="none">Does not repeat</option>
            <option value="weekly">Weekly</option>
            <option value="biweekly">Every two weeks</option>
            <option value="monthly">Monthly</option>
          </Select>
        </Field>
        <Field label="Title" htmlFor="oo-title">
          <Input id="oo-title" maxLength={150} value={title} onChange={(e) => setTitle(e.target.value)} />
        </Field>
        <Field label="Agenda (one item per line)" htmlFor="oo-agenda" className="sm:col-span-2">
          <Textarea id="oo-agenda" rows={3} value={agenda} onChange={(e) => setAgenda(e.target.value)} />
        </Field>
        <div>
          <Button type="submit" loading={create.isPending} disabled={!withEmp || !when || !!past || duration < 5 || duration > 480}>
            Schedule
          </Button>
        </div>
      </form>
    </Card>
  );
}

export function OneOnOnesPage() {
  const { can } = useAuth();
  const tabs = [
    { id: "upcoming", label: "Upcoming" },
    { id: "past", label: "Past" },
    can(Perm.PERFORMANCE_READ_ALL) && { id: "company", label: "Company" },
  ].filter((t): t is { id: string; label: string } => !!t);
  const [scope, setScope] = useState<"upcoming" | "past" | "company">("upcoming");
  const list = useQuery({ queryKey: ["one-on-ones", scope], queryFn: () => oneOnOneApi.list({ scope }) });
  return (
    <div className="space-y-6">
      <PageHeader title="1:1 meetings" description="Regular conversations between managers and their reports, with shared agendas, notes and action items." />
      <div>
        <Tabs tabs={tabs} active={scope} onChange={(s) => setScope(s as typeof scope)} label="1:1 meetings" />
        <Card>
          {scope === "company" && <p className="mb-3 text-xs text-slate-500">HR sees that meetings happen, never their notes.</p>}
          {list.isLoading ? (
            <LoadingState />
          ) : list.isError ? (
            <ErrorState error={list.error} onRetry={() => void list.refetch()} />
          ) : !list.data?.items.length ? (
            <EmptyState title="No meetings here" />
          ) : (
            <ul className="divide-y divide-slate-100 text-sm">
              {list.data.items.map((m) => (
                <li key={m.id} className="flex flex-wrap items-center gap-2 py-2.5">
                  <Link className="font-medium text-brand-700 hover:underline" to={`/one-on-ones/${m.id}`}>
                    {m.title || `${m.manager} · ${m.employee}`}
                  </Link>
                  {m.title && (
                    <span className="text-slate-500">
                      {m.manager} · {m.employee}
                    </span>
                  )}
                  <Badge tone={m.status === "completed" ? "green" : m.status === "cancelled" ? "gray" : "indigo"}>{m.status}</Badge>
                  {m.recurrence !== "none" && <Badge tone="blue">{m.recurrence}</Badge>}
                  <span className="ml-auto text-xs text-slate-500">{formatDateTime(m.scheduled_at)}</span>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>
      <ScheduleMeeting />
    </div>
  );
}

function MeetingBody({ m }: { m: MeetingDetail }) {
  const qc = useQueryClient();
  const set = (d: MeetingDetail) => qc.setQueryData(["one-on-one", m.id], d);
  const [notes, setNotes] = useState(m.shared_notes ?? "");
  const [privateNote, setPrivateNote] = useState(m.my_private_note ?? "");
  const [agendaText, setAgendaText] = useState("");
  const [item, setItem] = useState("");
  const [itemDue, setItemDue] = useState("");
  const [itemOwner, setItemOwner] = useState(m.employee_id);
  const fail = (e: unknown) => toast(errorText(e, "Could not save"), "error");
  const saveNotes = useMutation({ mutationFn: () => oneOnOneApi.update(m.id, { shared_notes: notes, version: m.version }), onSuccess: (d) => (set(d), toast("Shared notes saved.")), onError: fail });
  const savePrivate = useMutation({ mutationFn: () => oneOnOneApi.privateNote(m.id, privateNote || null), onSuccess: (d) => (set(d), toast("Private note saved.")), onError: fail });
  const saveAgenda = useMutation({
    mutationFn: (agenda: NonNullable<MeetingDetail["agenda"]>) => oneOnOneApi.update(m.id, { agenda, version: m.version }),
    onSuccess: (d) => (set(d), setAgendaText("")),
    onError: fail,
  });
  const addItem = useMutation({
    mutationFn: () => oneOnOneApi.addItem(m.id, { title: item.trim(), owner_employee_id: itemOwner, due_date: itemDue || null }),
    onSuccess: (d) => (set(d), setItem(""), setItemDue("")),
    onError: fail,
  });
  const toggleItem = useMutation({ mutationFn: ({ id, done }: { id: string; done: boolean }) => oneOnOneApi.setItemDone(id, done), onSuccess: set, onError: fail });
  const complete = useMutation({
    mutationFn: () => oneOnOneApi.complete(m.id, null),
    onSuccess: (d) => (set(d), toast(m.recurrence !== "none" ? "Completed; the next meeting is scheduled." : "Meeting completed."), void qc.invalidateQueries({ queryKey: ["one-on-ones"] })),
    onError: fail,
  });
  const cancel = useMutation({
    mutationFn: (series: boolean) => oneOnOneApi.cancel(m.id, series),
    onSuccess: (d) => (set(d), toast("Meeting cancelled."), void qc.invalidateQueries({ queryKey: ["one-on-ones"] })),
    onError: fail,
  });
  const open = m.status === "scheduled";
  const agenda = m.agenda ?? [];
  return (
    <div className="grid gap-6 lg:grid-cols-2">
      <Card title="Agenda">
        {agenda.length === 0 ? (
          <p className="text-sm text-slate-500">No agenda items yet.</p>
        ) : (
          <ul className="space-y-1 text-sm">
            {agenda.map((a, i) => (
              <li key={a.id ?? i} className="flex items-center gap-2">
                <input
                  type="checkbox"
                  aria-label={a.text}
                  className="size-4 rounded border-slate-300"
                  checked={a.done}
                  disabled={!open}
                  onChange={(e) => saveAgenda.mutate(agenda.map((x, j) => (j === i ? { ...x, done: e.target.checked } : x)))}
                />
                <span className={a.done ? "text-slate-400 line-through" : ""}>{a.text}</span>
              </li>
            ))}
          </ul>
        )}
        {open && (
          <div className="mt-3 flex gap-2">
            <Input aria-label="New agenda item" maxLength={300} placeholder="Add an agenda item" value={agendaText} onChange={(e) => setAgendaText(e.target.value)} />
            <Button variant="secondary" disabled={!agendaText.trim() || agenda.length >= 30} onClick={() => saveAgenda.mutate([...agenda, { text: agendaText.trim(), done: false }])}>
              Add
            </Button>
          </div>
        )}
      </Card>
      <Card title="Action items">
        {!m.action_items?.length ? (
          <p className="text-sm text-slate-500">No action items.</p>
        ) : (
          <ul className="space-y-1 text-sm">
            {m.action_items.map((a) => (
              <li key={a.id} className="flex flex-wrap items-center gap-2">
                <input type="checkbox" aria-label={a.title} className="size-4 rounded border-slate-300" checked={a.done} onChange={(e) => toggleItem.mutate({ id: a.id, done: e.target.checked })} />
                <span className={a.done ? "text-slate-400 line-through" : ""}>{a.title}</span>
                <span className="text-xs text-slate-500">
                  {a.owner}
                  {a.due_date ? ` · due ${formatDate(a.due_date)}` : ""}
                  {a.meeting_id !== m.id ? " · carried over" : ""}
                </span>
              </li>
            ))}
          </ul>
        )}
        <form
          className="mt-3 grid gap-2 sm:grid-cols-3"
          onSubmit={(e) => {
            e.preventDefault();
            addItem.mutate();
          }}
        >
          <Input aria-label="Action item" className="sm:col-span-3" maxLength={300} placeholder="New action item" value={item} onChange={(e) => setItem(e.target.value)} />
          <Select aria-label="Owner" value={itemOwner} onChange={(e) => setItemOwner(e.target.value)}>
            <option value={m.employee_id}>{m.employee}</option>
            <option value={m.manager_employee_id}>{m.manager}</option>
          </Select>
          <Input aria-label="Due date" type="date" value={itemDue} onChange={(e) => setItemDue(e.target.value)} />
          <Button type="submit" variant="secondary" disabled={item.trim().length < 2} loading={addItem.isPending}>
            Add item
          </Button>
        </form>
      </Card>
      <Card title="Shared notes" actions={<span className="text-xs text-slate-500">Visible to both of you</span>}>
        <Textarea aria-label="Shared notes" rows={6} maxLength={20000} value={notes} onChange={(e) => setNotes(e.target.value)} />
        <Button className="mt-2" variant="secondary" loading={saveNotes.isPending} onClick={() => saveNotes.mutate()}>
          Save shared notes
        </Button>
      </Card>
      <Card title="My private note" actions={<span className="text-xs text-slate-500">Only you can see this</span>}>
        <Textarea aria-label="Private note" rows={6} maxLength={20000} value={privateNote} onChange={(e) => setPrivateNote(e.target.value)} />
        <Button className="mt-2" variant="secondary" loading={savePrivate.isPending} onClick={() => savePrivate.mutate()}>
          Save private note
        </Button>
      </Card>
      {open && (
        <div className="flex flex-wrap gap-2 lg:col-span-2">
          <Button loading={complete.isPending} onClick={() => complete.mutate()}>
            Mark completed
          </Button>
          <Button variant="ghost" onClick={() => cancel.mutate(false)}>
            Cancel this meeting
          </Button>
          {m.recurrence !== "none" && (
            <Button variant="ghost" onClick={() => cancel.mutate(true)}>
              Cancel the series
            </Button>
          )}
        </div>
      )}
    </div>
  );
}

export function OneOnOnePage() {
  const { id = "" } = useParams();
  const meeting = useQuery({ queryKey: ["one-on-one", id], queryFn: () => oneOnOneApi.get(id) });
  if (meeting.isLoading) return <LoadingState />;
  if (meeting.isError) return <ErrorState error={meeting.error} onRetry={() => void meeting.refetch()} />;
  const m = meeting.data!;
  return (
    <div className="space-y-6">
      <PageHeader
        title={m.title || `1:1 · ${m.manager} & ${m.employee}`}
        description={
          <>
            {formatDateTime(m.scheduled_at)} · {m.duration_minutes} min · <Badge tone={m.status === "completed" ? "green" : m.status === "cancelled" ? "gray" : "indigo"}>{m.status}</Badge>{" "}
            <Link className="text-brand-700 underline" to="/one-on-ones">
              All 1:1s
            </Link>
          </>
        }
      />
      {m.my_role ? (
        <MeetingBody key={`${m.id}-${m.version}`} m={m} />
      ) : (
        <Card>
          <p className="text-sm text-slate-600">You can see that this meeting is scheduled, but its agenda and notes are visible only to the two participants.</p>
        </Card>
      )}
    </div>
  );
}
