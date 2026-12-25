import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";

import {
  helpdeskApi,
  LETTER_KIND_LABEL,
  lettersApi,
  type CategoryWrite,
  type HelpdeskCategory,
  type HrLetter,
  type LetterKind,
  type LetterStatus,
  type LetterTemplate,
  type Priority,
  type TemplateWrite,
  type TicketStatus,
  type TicketSummary,
} from "@/api/enablement";
import { Pagination } from "@/components/Pagination";
import { ConfirmDialog, Tabs, toast } from "@/components/feedback";
import { Dialog } from "@/components/subscription";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select, StatTile, Textarea } from "@/components/ui";
import { useAuth } from "@/features/auth/AuthProvider";
import { formatDate } from "@/utils/format";
import { Perm } from "@/utils/permissions";

import { EmployeePicker, errorText } from "./shared";

const pages = (total: number, size: number) => Math.max(1, Math.ceil(total / size));
const STATUS_TONE: Record<TicketStatus, "blue" | "indigo" | "amber" | "green" | "gray"> = { open: "blue", in_progress: "indigo", waiting: "amber", resolved: "green", closed: "gray" };
const STATUS_LABEL: Record<TicketStatus, string> = { open: "Open", in_progress: "In progress", waiting: "Waiting for you", resolved: "Resolved", closed: "Closed" };
const PRIORITIES: Priority[] = ["low", "normal", "high", "urgent"];

// --- Helpdesk --------------------------------------------------------------------------------------

function NewTicketDialog({ onClose }: { onClose: () => void }) {
  const navigate = useNavigate();
  const cats = useQuery({ queryKey: ["helpdesk-categories"], queryFn: () => helpdeskApi.categories() });
  const [form, setForm] = useState({ category_id: "", subject: "", description: "", priority: "normal" as Priority });
  const chosen = cats.data?.find((c) => c.id === form.category_id);
  const create = useMutation({
    mutationFn: () => helpdeskApi.create({ ...form, subject: form.subject.trim(), description: form.description.trim() }),
    onSuccess: (t) => {
      toast(`Ticket ${t.number} raised`);
      navigate(`/helpdesk/${t.id}`);
    },
    onError: (e) => toast(errorText(e, "Could not raise the ticket"), "error"),
  });
  return (
    <Dialog title="Ask HR" onClose={onClose} wide>
      <form
        className="space-y-3"
        onSubmit={(e) => {
          e.preventDefault();
          create.mutate();
        }}
      >
        <Field label="Topic" htmlFor="tk-cat" required>
          <Select id="tk-cat" value={form.category_id} onChange={(e) => setForm({ ...form, category_id: e.target.value })}>
            <option value="">Choose…</option>
            {cats.data?.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
                {c.confidential ? " (confidential)" : ""}
              </option>
            ))}
          </Select>
        </Field>
        {chosen?.confidential && <Alert tone="green">Tickets on this topic are seen only by the HR staff authorised for confidential matters.</Alert>}
        {chosen && <p className="text-xs text-slate-500">HR aims to reply within {chosen.first_response_hours} h and resolve within {chosen.resolution_hours} h.</p>}
        <Field label="Subject" htmlFor="tk-subj" required>
          <Input id="tk-subj" value={form.subject} maxLength={200} onChange={(e) => setForm({ ...form, subject: e.target.value })} />
        </Field>
        <Field label="Details" htmlFor="tk-desc" required>
          <Textarea id="tk-desc" rows={5} value={form.description} maxLength={10000} onChange={(e) => setForm({ ...form, description: e.target.value })} />
        </Field>
        <Field label="Priority" htmlFor="tk-pri">
          <Select id="tk-pri" value={form.priority} onChange={(e) => setForm({ ...form, priority: e.target.value as Priority })}>
            {PRIORITIES.map((p) => (
              <option key={p} value={p}>
                {p}
              </option>
            ))}
          </Select>
        </Field>
        <div className="flex justify-end gap-2">
          <Button type="button" variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" disabled={!form.category_id || form.subject.trim().length < 3 || form.description.trim().length < 3} loading={create.isPending}>
            Raise ticket
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

function TicketTable({ rows, showRequester }: { rows: TicketSummary[]; showRequester: boolean }) {
  return (
    <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
      <table className="w-full text-sm">
        <thead>
          <tr className="text-left text-slate-500">
            <th className="px-4 py-2">Ticket</th>
            <th className="px-4 py-2">Topic</th>
            {showRequester && <th className="px-4 py-2">From</th>}
            <th className="px-4 py-2">Status</th>
            <th className="px-4 py-2">Target</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((t) => (
            <tr key={t.id} className="border-t border-slate-100">
              <td className="px-4 py-2">
                <Link className="font-medium text-brand-700 hover:underline" to={`/helpdesk/${t.id}`}>
                  {t.number}
                </Link>{" "}
                {t.subject}
                {t.confidential && <Badge tone="red">Confidential</Badge>}
              </td>
              <td className="px-4 py-2">{t.category}</td>
              {showRequester && <td className="px-4 py-2">{t.requester}</td>}
              <td className="px-4 py-2">
                <Badge tone={STATUS_TONE[t.status]}>{STATUS_LABEL[t.status]}</Badge> <span className="text-xs text-slate-500">{t.priority}</span>
              </td>
              <td className="px-4 py-2 text-xs">
                {t.resolution_breached || t.first_response_breached ? <Badge tone="red">Past target</Badge> : `Resolve by ${formatDate(t.resolution_due_at)}`}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function CategoryDialog({ cat, onClose }: { cat: HelpdeskCategory | null; onClose: () => void }) {
  const qc = useQueryClient();
  const [form, setForm] = useState<CategoryWrite>(
    cat ? { name: cat.name, description: cat.description, confidential: cat.confidential, first_response_hours: cat.first_response_hours, resolution_hours: cat.resolution_hours, active: cat.active } : { name: "", description: "", confidential: false, first_response_hours: 8, resolution_hours: 72, active: true },
  );
  const save = useMutation({
    mutationFn: () => (cat ? helpdeskApi.updateCategory(cat.id, form) : helpdeskApi.createCategory(form)),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["helpdesk-categories"] });
      onClose();
    },
    onError: (e) => toast(errorText(e, "Could not save the topic"), "error"),
  });
  return (
    <Dialog title={cat ? "Edit topic" : "New topic"} onClose={onClose}>
      <div className="space-y-3">
        <Field label="Name" htmlFor="hc-name" required>
          <Input id="hc-name" value={form.name} maxLength={80} onChange={(e) => setForm({ ...form, name: e.target.value })} />
        </Field>
        <Field label="Description" htmlFor="hc-desc">
          <Input id="hc-desc" value={form.description ?? ""} maxLength={500} onChange={(e) => setForm({ ...form, description: e.target.value })} />
        </Field>
        <div className="grid grid-cols-2 gap-3">
          <Field label="First reply within (hours)" htmlFor="hc-first">
            <Input id="hc-first" type="number" min={1} max={720} value={form.first_response_hours} onChange={(e) => setForm({ ...form, first_response_hours: Number(e.target.value) })} />
          </Field>
          <Field label="Resolve within (hours)" htmlFor="hc-res">
            <Input id="hc-res" type="number" min={1} max={2160} value={form.resolution_hours} onChange={(e) => setForm({ ...form, resolution_hours: Number(e.target.value) })} />
          </Field>
        </div>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={form.confidential} onChange={(e) => setForm({ ...form, confidential: e.target.checked })} />
          Confidential (only staff with confidential helpdesk access see these tickets)
        </label>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={form.active} onChange={(e) => setForm({ ...form, active: e.target.checked })} />
          Active
        </label>
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button disabled={form.name.trim().length < 2} loading={save.isPending} onClick={() => save.mutate()}>
            Save
          </Button>
        </div>
      </div>
    </Dialog>
  );
}

export function HelpdeskPage() {
  const { canAny, can } = useAuth();
  const agent = canAny(Perm.HELPDESK_AGENT, Perm.HELPDESK_CONFIDENTIAL);
  const manage = can(Perm.HELPDESK_MANAGE);
  const [tab, setTab] = useState("mine");
  const [raising, setRaising] = useState(false);
  const [editing, setEditing] = useState<HelpdeskCategory | null | "new">(null);
  const [page, setPage] = useState(1);
  const [filter, setFilter] = useState({ status: "", mine: false, breached: false, q: "" });
  const mine = useQuery({ queryKey: ["tickets-mine", page], queryFn: () => helpdeskApi.mine(page), enabled: tab === "mine" });
  const queue = useQuery({ queryKey: ["tickets-queue", filter, page], queryFn: () => helpdeskApi.queue({ ...filter, page }), enabled: tab === "queue" && agent });
  const cats = useQuery({ queryKey: ["helpdesk-categories", "all"], queryFn: () => helpdeskApi.categories(true), enabled: tab === "settings" });
  const report = useQuery({ queryKey: ["helpdesk-report"], queryFn: () => helpdeskApi.report(), enabled: tab === "settings" && manage });
  const tabs = [{ id: "mine", label: "My tickets" }, ...(agent ? [{ id: "queue", label: "Queue" }] : []), ...(manage ? [{ id: "settings", label: "Topics & report" }] : [])];
  const list = tab === "mine" ? mine : queue;
  return (
    <div>
      <PageHeader title="HR helpdesk" description="Ask HR a question or raise a request, and follow it to resolution." actions={<Button onClick={() => setRaising(true)}>Ask HR</Button>} />
      <Tabs label="Helpdesk" active={tab} onChange={(t) => (setTab(t), setPage(1))} tabs={tabs} />
      {tab === "queue" && (
        <div className="mb-4 flex flex-wrap items-end gap-3">
          <Field label="Search" htmlFor="hq-q">
            <Input id="hq-q" value={filter.q} onChange={(e) => (setFilter({ ...filter, q: e.target.value }), setPage(1))} />
          </Field>
          <Field label="Status" htmlFor="hq-status">
            <Select id="hq-status" value={filter.status} onChange={(e) => (setFilter({ ...filter, status: e.target.value }), setPage(1))}>
              <option value="">Open work</option>
              {(Object.keys(STATUS_LABEL) as TicketStatus[]).map((s) => (
                <option key={s} value={s}>
                  {STATUS_LABEL[s]}
                </option>
              ))}
            </Select>
          </Field>
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={filter.mine} onChange={(e) => setFilter({ ...filter, mine: e.target.checked })} /> Assigned to me
          </label>
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={filter.breached} onChange={(e) => setFilter({ ...filter, breached: e.target.checked })} /> Past target
          </label>
        </div>
      )}
      {(tab === "mine" || tab === "queue") &&
        (list.isLoading ? (
          <LoadingState />
        ) : list.error ? (
          <ErrorState error={list.error} />
        ) : !list.data?.items.length ? (
          <EmptyState title={tab === "mine" ? "You have no tickets" : "The queue is empty"} />
        ) : (
          <>
            <TicketTable rows={list.data.items} showRequester={tab === "queue"} />
            <Pagination page={page} pages={pages(list.data.total, list.data.page_size)} total={list.data.total} pageSize={list.data.page_size} onPageChange={setPage} />
          </>
        ))}
      {tab === "settings" && (
        <div className="space-y-4">
          {report.data && (
            <div className="grid gap-3 sm:grid-cols-4">
              <StatTile label="Open past target" value={report.data.open_past_target} />
              <StatTile label="First reply on time" value={report.data.first_response_within_target_pct === null ? "—" : `${report.data.first_response_within_target_pct}%`} />
              <StatTile label="Resolved on time" value={report.data.resolution_within_target_pct === null ? "—" : `${report.data.resolution_within_target_pct}%`} />
              <StatTile label="Average rating" value={report.data.average_satisfaction ?? "—"} hint="1 to 5" />
            </div>
          )}
          <Card title="Topics" actions={<Button onClick={() => setEditing("new")}>New topic</Button>}>
            {cats.isLoading ? (
              <LoadingState />
            ) : !cats.data?.length ? (
              <EmptyState title="No topics yet" description="Employees need at least one topic to raise tickets." />
            ) : (
              <ul className="divide-y divide-slate-100">
                {cats.data.map((c) => (
                  <li key={c.id} className="flex items-center justify-between py-2 text-sm">
                    <span>
                      {c.name} {c.confidential && <Badge tone="red">Confidential</Badge>} {!c.active && <Badge>Inactive</Badge>}
                      <span className="ml-2 text-xs text-slate-500">
                        reply {c.first_response_hours} h · resolve {c.resolution_hours} h
                      </span>
                    </span>
                    <Button variant="secondary" onClick={() => setEditing(c)}>
                      Edit
                    </Button>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </div>
      )}
      {raising && <NewTicketDialog onClose={() => setRaising(false)} />}
      {editing && <CategoryDialog cat={editing === "new" ? null : editing} onClose={() => setEditing(null)} />}
    </div>
  );
}

export function TicketPage() {
  const { ticketId = "" } = useParams();
  const qc = useQueryClient();
  const ticket = useQuery({ queryKey: ["ticket", ticketId], queryFn: () => helpdeskApi.get(ticketId) });
  const [reply, setReply] = useState("");
  const [internal, setInternal] = useState(false);
  const [move, setMove] = useState<TicketStatus | null>(null);
  const [note, setNote] = useState("");
  const [rating, setRating] = useState(0);
  const set = (t: unknown) => qc.setQueryData(["ticket", ticketId], t);
  const send = useMutation({
    mutationFn: () => helpdeskApi.reply(ticketId, reply.trim(), internal),
    onSuccess: (t) => (set(t), setReply("")),
    onError: (e) => toast(errorText(e, "Could not send"), "error"),
  });
  const attach = useMutation({ mutationFn: (f: File) => helpdeskApi.attach(ticketId, f, internal), onSuccess: set, onError: (e) => toast(errorText(e, "Could not attach the file"), "error") });
  const assignable = useQuery({ queryKey: ["ticket-assignable", ticketId], queryFn: () => helpdeskApi.assignable(ticketId), enabled: ticket.data?.role === "agent" });
  const assign = useMutation({ mutationFn: (u: string | null) => helpdeskApi.assign(ticketId, u), onSuccess: set, onError: (e) => toast(errorText(e, "Could not assign"), "error") });
  const transition = useMutation({
    mutationFn: () => helpdeskApi.transition(ticketId, { to: move!, note: note.trim() || null, satisfaction: rating || null }),
    onSuccess: (t) => {
      set(t);
      setMove(null);
      setNote("");
    },
    onError: (e) => toast(errorText(e, "Could not change the status"), "error"),
  });
  if (ticket.isLoading) return <LoadingState />;
  if (ticket.error || !ticket.data) return <ErrorState error={ticket.error} />;
  const t = ticket.data;
  const agent = t.role === "agent";
  const moves: { to: TicketStatus; label: string }[] = agent
    ? (
        {
          open: [{ to: "in_progress", label: "Start" }, { to: "waiting", label: "Ask the requester" }, { to: "resolved", label: "Resolve" }],
          in_progress: [{ to: "waiting", label: "Ask the requester" }, { to: "resolved", label: "Resolve" }],
          waiting: [{ to: "in_progress", label: "Resume" }, { to: "resolved", label: "Resolve" }],
          resolved: [{ to: "closed", label: "Close" }],
          closed: [],
        } as Record<TicketStatus, { to: TicketStatus; label: string }[]>
      )[t.status]
    : t.status === "resolved"
      ? [{ to: "closed", label: "Confirm and close" }, ...(t.can_reopen ? [{ to: "in_progress" as TicketStatus, label: "Reopen" }] : [])]
      : t.status !== "closed"
        ? [{ to: "closed", label: "Withdraw" }]
        : [];
  const needsNote = move === "resolved" || (move === "in_progress" && !agent);
  return (
    <div>
      <PageHeader
        title={`${t.number} · ${t.subject}`}
        description={<Link className="text-brand-700 hover:underline" to="/helpdesk">← Back to the helpdesk</Link>}
        actions={
          <span className="flex flex-wrap gap-2">
            {moves.map((m) => (
              <Button key={m.to} variant={m.to === "resolved" ? "primary" : "secondary"} onClick={() => setMove(m.to)}>
                {m.label}
              </Button>
            ))}
          </span>
        }
      />
      <div className="grid gap-4 lg:grid-cols-3">
        <div className="space-y-4 lg:col-span-2">
          <Card title="Request">
            <p className="whitespace-pre-wrap text-sm">{t.description}</p>
          </Card>
          <Card title="Conversation">
            {!t.messages.length && <p className="text-sm text-slate-500">No replies yet.</p>}
            <ul className="space-y-3">
              {t.messages.map((m) => (
                <li key={m.id} className={`rounded-lg border p-3 text-sm ${m.internal ? "border-amber-200 bg-amber-50" : m.kind === "event" ? "border-slate-100 bg-slate-50 text-slate-600" : "border-slate-200"}`}>
                  <p className="text-xs text-slate-500">
                    {m.author ?? "System"} · {new Date(m.created_at).toLocaleString()} {m.internal && <Badge tone="amber">Internal note</Badge>}
                  </p>
                  {m.body && <p className="mt-1 whitespace-pre-wrap">{m.body}</p>}
                  {m.file && (
                    <Button className="mt-1" variant="secondary" disabled={!m.file.available} onClick={() => void helpdeskApi.download(t.id, m).catch((e) => toast(errorText(e, "Download failed"), "error"))}>
                      {m.file.available ? `Download ${m.file.name}` : `${m.file.name} (waiting for scan)`}
                    </Button>
                  )}
                </li>
              ))}
            </ul>
            {t.status !== "closed" && (
              <form
                className="mt-4 space-y-2"
                onSubmit={(e) => {
                  e.preventDefault();
                  send.mutate();
                }}
              >
                <Field label="Reply" htmlFor="tk-reply">
                  <Textarea id="tk-reply" rows={3} value={reply} maxLength={10000} onChange={(e) => setReply(e.target.value)} />
                </Field>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="flex items-center gap-3">
                    {agent && (
                      <label className="flex items-center gap-2 text-sm">
                        <input type="checkbox" checked={internal} onChange={(e) => setInternal(e.target.checked)} /> Internal note (hidden from the requester)
                      </label>
                    )}
                    <label className="text-sm text-brand-700">
                      <span className="cursor-pointer hover:underline">Attach a file</span>
                      <input className="sr-only" type="file" accept=".pdf,image/png,image/jpeg,image/webp" onChange={(e) => e.target.files?.[0] && attach.mutate(e.target.files[0])} />
                    </label>
                  </span>
                  <Button type="submit" disabled={!reply.trim()} loading={send.isPending}>
                    Send
                  </Button>
                </div>
              </form>
            )}
          </Card>
        </div>
        <Card title="Details">
          <dl className="space-y-2 text-sm">
            <div>
              <dt className="text-slate-500">Status</dt>
              <dd>
                <Badge tone={STATUS_TONE[t.status]}>{STATUS_LABEL[t.status]}</Badge>
              </dd>
            </div>
            <div>
              <dt className="text-slate-500">Topic</dt>
              <dd>
                {t.category} {t.confidential && <Badge tone="red">Confidential</Badge>}
              </dd>
            </div>
            <div>
              <dt className="text-slate-500">Priority</dt>
              <dd>{t.priority}</dd>
            </div>
            {agent && (
              <div>
                <dt className="text-slate-500">Requester</dt>
                <dd>{t.requester}</dd>
              </div>
            )}
            <div>
              <dt className="text-slate-500">Assigned to</dt>
              <dd>
                {agent ? (
                  <Select aria-label="Assign to" value={t.assignee_user_id ?? ""} onChange={(e) => assign.mutate(e.target.value || null)}>
                    <option value="">Unassigned</option>
                    {assignable.data?.map((u) => (
                      <option key={u.user_id} value={u.user_id}>
                        {u.name}
                      </option>
                    ))}
                  </Select>
                ) : (
                  t.assignee ?? "Not yet assigned"
                )}
              </dd>
            </div>
            <div>
              <dt className="text-slate-500">First reply target</dt>
              <dd>
                {new Date(t.first_response_due_at).toLocaleString()} {t.first_response_breached && <Badge tone="red">Missed</Badge>}
              </dd>
            </div>
            <div>
              <dt className="text-slate-500">Resolution target</dt>
              <dd>
                {new Date(t.resolution_due_at).toLocaleString()} {t.resolution_breached && <Badge tone="red">Missed</Badge>}
              </dd>
            </div>
            {t.satisfaction && (
              <div>
                <dt className="text-slate-500">Rating</dt>
                <dd>
                  {t.satisfaction} / 5 {t.satisfaction_comment ? `— ${t.satisfaction_comment}` : ""}
                </dd>
              </div>
            )}
          </dl>
        </Card>
      </div>
      {move && (
        <ConfirmDialog
          title={moves.find((m) => m.to === move)?.label ?? "Change status"}
          confirmLabel="Confirm"
          tone="primary"
          busy={transition.isPending}
          onCancel={() => setMove(null)}
          onConfirm={() => {
            if (needsNote && !note.trim()) {
              toast(move === "resolved" ? "Say how the ticket was resolved" : "Say why you are reopening it", "error");
              return;
            }
            transition.mutate();
          }}
        >
          <Field label={needsNote ? "Note (required)" : "Note (optional)"} htmlFor="tk-note">
            <Textarea id="tk-note" rows={3} value={note} maxLength={5000} onChange={(e) => setNote(e.target.value)} />
          </Field>
          {!agent && move === "closed" && t.status === "resolved" && (
            <Field label="How did we do? (optional)" htmlFor="tk-rate">
              <Select id="tk-rate" value={rating} onChange={(e) => setRating(Number(e.target.value))}>
                <option value={0}>No rating</option>
                {[5, 4, 3, 2, 1].map((n) => (
                  <option key={n} value={n}>
                    {n} / 5
                  </option>
                ))}
              </Select>
            </Field>
          )}
        </ConfirmDialog>
      )}
    </div>
  );
}

// --- HR letters ------------------------------------------------------------------------------------

const LETTER_TONE: Record<LetterStatus, "blue" | "amber" | "indigo" | "red" | "green" | "gray"> = {
  requested: "blue",
  pending_approval: "amber",
  approved: "indigo",
  rejected: "red",
  issued: "green",
  cancelled: "gray",
};
const LETTER_LABEL: Record<LetterStatus, string> = {
  requested: "Requested",
  pending_approval: "Awaiting approval",
  approved: "Ready to issue",
  rejected: "Rejected",
  issued: "Issued",
  cancelled: "Cancelled",
};

function TemplateDialog({ tpl, onClose }: { tpl: LetterTemplate | null; onClose: () => void }) {
  const qc = useQueryClient();
  const fields = useQuery({ queryKey: ["letter-fields"], queryFn: () => lettersApi.fields() });
  const [form, setForm] = useState<TemplateWrite>({
    name: tpl?.name ?? "",
    kind: tpl?.kind ?? "employment_verification",
    subject: tpl?.subject ?? "To whom it may concern",
    body: tpl?.body ?? "",
    sensitive: tpl?.sensitive ?? false,
    employee_requestable: tpl?.employee_requestable ?? false,
    status: tpl?.status ?? "active",
  });
  const save = useMutation({
    mutationFn: () => (tpl ? lettersApi.updateTemplate(tpl.id, form) : lettersApi.createTemplate(form)),
    onSuccess: (t) => {
      void qc.invalidateQueries({ queryKey: ["letter-templates"] });
      toast(t.sensitive ? "Template saved. Letters from it need approval before they are issued." : "Template saved");
      onClose();
    },
    onError: (e) => toast(errorText(e, "Could not save the template"), "error"),
  });
  return (
    <Dialog title={tpl ? "Edit letter template" : "New letter template"} onClose={onClose} wide>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Name" htmlFor="lt-name" required>
          <Input id="lt-name" value={form.name} maxLength={120} onChange={(e) => setForm({ ...form, name: e.target.value })} />
        </Field>
        <Field label="Kind" htmlFor="lt-kind">
          <Select id="lt-kind" value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value as LetterKind })}>
            {(Object.keys(LETTER_KIND_LABEL) as LetterKind[]).map((k) => (
              <option key={k} value={k}>
                {LETTER_KIND_LABEL[k]}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Subject" htmlFor="lt-subj" required className="sm:col-span-2">
          <Input id="lt-subj" value={form.subject} maxLength={200} onChange={(e) => setForm({ ...form, subject: e.target.value })} />
        </Field>
        <Field label="Letter text" htmlFor="lt-body" required className="sm:col-span-2">
          <Textarea id="lt-body" rows={8} value={form.body} maxLength={20000} onChange={(e) => setForm({ ...form, body: e.target.value })} />
        </Field>
        <div className="text-xs text-slate-600 sm:col-span-2">
          <p className="mb-1 font-medium">Placeholders (click to insert)</p>
          <div className="flex flex-wrap gap-1">
            {fields.data?.map((f) => (
              <button key={f.key} type="button" className="rounded border border-slate-200 px-2 py-0.5 hover:bg-slate-50" title={f.label} onClick={() => setForm({ ...form, body: `${form.body}{{${f.key}}}` })}>
                {`{{${f.key}}}`}
                {f.sensitive ? " *" : ""}
              </button>
            ))}
          </div>
          <p className="mt-1">* sensitive: a template using it always needs approval before a letter is issued. Salary certificates and relieving letters always do.</p>
        </div>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={form.sensitive} onChange={(e) => setForm({ ...form, sensitive: e.target.checked })} /> Always needs approval
        </label>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={form.employee_requestable} onChange={(e) => setForm({ ...form, employee_requestable: e.target.checked })} /> Employees can request it
        </label>
        {tpl && (
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={form.status === "archived"} onChange={(e) => setForm({ ...form, status: e.target.checked ? "archived" : "active" })} /> Archived
          </label>
        )}
        <div className="flex justify-end gap-2 sm:col-span-2">
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button disabled={form.name.trim().length < 2 || form.body.trim().length < 10} loading={save.isPending} onClick={() => save.mutate()}>
            Save
          </Button>
        </div>
      </div>
    </Dialog>
  );
}

function PrepareDialog({ from, onClose }: { from: HrLetter | null; onClose: () => void }) {
  const qc = useQueryClient();
  const templates = useQuery({ queryKey: ["letter-templates"], queryFn: () => lettersApi.templates() });
  const [form, setForm] = useState({ template_id: "", employee_id: "", purpose: from?.purpose ?? "", addressee: from?.addressee ?? "" });
  const prepare = useMutation({
    mutationFn: () =>
      lettersApi.prepare(from ? { letter_id: from.id, purpose: form.purpose, addressee: form.addressee } : { template_id: form.template_id, employee_id: form.employee_id, purpose: form.purpose || null, addressee: form.addressee || null }),
    onSuccess: (l) => {
      void qc.invalidateQueries({ queryKey: ["letters"] });
      toast(l.status === "pending_approval" ? "Prepared. It now needs approval by another approver." : "Prepared and ready to issue");
      onClose();
    },
    onError: (e) => toast(errorText(e, "Could not prepare the letter"), "error"),
  });
  return (
    <Dialog title={from ? `Prepare ${from.number}` : "Prepare a letter"} onClose={onClose} wide>
      <div className="space-y-3">
        {from ? (
          <p className="text-sm">
            {from.template} for {from.employee_name}
          </p>
        ) : (
          <>
            <Field label="Template" htmlFor="lp-tpl" required>
              <Select id="lp-tpl" value={form.template_id} onChange={(e) => setForm({ ...form, template_id: e.target.value })}>
                <option value="">Choose…</option>
                {templates.data
                  ?.filter((t) => t.status !== "archived")
                  .map((t) => (
                    <option key={t.id} value={t.id}>
                      {t.name}
                      {t.sensitive ? " (needs approval)" : ""}
                    </option>
                  ))}
              </Select>
            </Field>
            <EmployeePicker id="lp-emp" value={form.employee_id} onChange={(v) => setForm({ ...form, employee_id: v })} />
          </>
        )}
        <Field label="Purpose" htmlFor="lp-purpose">
          <Input id="lp-purpose" value={form.purpose} maxLength={300} onChange={(e) => setForm({ ...form, purpose: e.target.value })} />
        </Field>
        <Field label="Addressed to" htmlFor="lp-to">
          <Input id="lp-to" value={form.addressee} maxLength={200} onChange={(e) => setForm({ ...form, addressee: e.target.value })} />
        </Field>
        <p className="text-xs text-slate-500">The letter is filled from the employee's current records. If a detail it needs is missing, it is not prepared and you are told what to fix.</p>
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button disabled={!from && (!form.template_id || !form.employee_id)} loading={prepare.isPending} onClick={() => prepare.mutate()}>
            Prepare
          </Button>
        </div>
      </div>
    </Dialog>
  );
}

function LetterView({ letter, onClose }: { letter: HrLetter; onClose: () => void }) {
  return (
    <Dialog title={`${letter.number} · ${letter.template ?? "Letter"}`} onClose={onClose} wide>
      {letter.body ? (
        <div className="space-y-2 text-sm">
          <p className="font-medium">{letter.subject}</p>
          <p className="whitespace-pre-wrap">{letter.body}</p>
          {letter.sha256 && <p className="break-all text-xs text-slate-500">SHA-256 of the issued PDF: {letter.sha256}</p>}
        </div>
      ) : (
        <p className="text-sm text-slate-600">The text is shown once the letter is issued.</p>
      )}
    </Dialog>
  );
}

function LetterTable({ rows, hr }: { rows: HrLetter[]; hr: boolean }) {
  const qc = useQueryClient();
  const [viewing, setViewing] = useState<HrLetter | null>(null);
  const [preparing, setPreparing] = useState<HrLetter | null>(null);
  const [act, setAct] = useState<{ letter: HrLetter; kind: "approve" | "reject" | "cancel" | "issue" } | null>(null);
  const [comment, setComment] = useState("");
  const refresh = () => qc.invalidateQueries({ queryKey: ["letters"] });
  const run = useMutation({
    mutationFn: () => {
      const { letter, kind } = act!;
      if (kind === "issue") return lettersApi.issue(letter.id);
      if (kind === "cancel") return lettersApi.cancel(letter.id, comment.trim());
      return lettersApi.decide(letter.id, kind === "approve", comment.trim() || null);
    },
    onSuccess: () => {
      void refresh();
      setAct(null);
      setComment("");
    },
    onError: (e) => toast(errorText(e, "Could not complete the action"), "error"),
  });
  return (
    <>
      <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
        <table className="w-full text-sm">
          <thead>
            <tr className="text-left text-slate-500">
              <th className="px-4 py-2">Letter</th>
              {hr && <th className="px-4 py-2">Employee</th>}
              <th className="px-4 py-2">Status</th>
              <th className="px-4 py-2">Date</th>
              <th className="px-4 py-2">
                <span className="sr-only">Actions</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {rows.map((l) => (
              <tr key={l.id} className="border-t border-slate-100">
                <td className="px-4 py-2">
                  <button type="button" className="font-medium text-brand-700 hover:underline" onClick={() => setViewing(l)}>
                    {l.number}
                  </button>{" "}
                  {l.template} {l.sensitive && <Badge tone="amber">Sensitive</Badge>}
                  {l.purpose && <p className="text-xs text-slate-500">{l.purpose}</p>}
                </td>
                {hr && <td className="px-4 py-2">{l.employee_name}</td>}
                <td className="px-4 py-2">
                  <Badge tone={LETTER_TONE[l.status]}>{LETTER_LABEL[l.status]}</Badge>
                  {l.decision_comment && <p className="text-xs text-slate-500">{l.decision_comment}</p>}
                </td>
                <td className="px-4 py-2">{formatDate(l.issued_at ?? l.created_at)}</td>
                <td className="px-4 py-2">
                  <span className="flex flex-wrap justify-end gap-2">
                    {l.status === "issued" && (
                      <Button variant="secondary" onClick={() => void lettersApi.download(l).catch((e) => toast(errorText(e, "Download failed"), "error"))}>
                        Download PDF
                      </Button>
                    )}
                    {hr && l.status === "requested" && (
                      <Button variant="secondary" onClick={() => setPreparing(l)}>
                        Prepare
                      </Button>
                    )}
                    {l.can_approve && (
                      <>
                        <Button onClick={() => setAct({ letter: l, kind: "approve" })}>Approve</Button>
                        <Button variant="secondary" onClick={() => setAct({ letter: l, kind: "reject" })}>
                          Reject
                        </Button>
                      </>
                    )}
                    {l.can_issue && <Button onClick={() => setAct({ letter: l, kind: "issue" })}>Issue</Button>}
                    {["requested", "pending_approval", "approved"].includes(l.status) && (hr || l.status === "requested") && (
                      <Button variant="secondary" onClick={() => setAct({ letter: l, kind: "cancel" })}>
                        {hr ? "Cancel" : "Withdraw"}
                      </Button>
                    )}
                  </span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {viewing && <LetterView letter={viewing} onClose={() => setViewing(null)} />}
      {preparing && <PrepareDialog from={preparing} onClose={() => setPreparing(null)} />}
      {act && (
        <ConfirmDialog
          title={{ approve: "Approve this letter", reject: "Reject this letter", cancel: "Cancel this letter", issue: "Issue this letter" }[act.kind]}
          confirmLabel={{ approve: "Approve", reject: "Reject", cancel: "Cancel letter", issue: "Issue" }[act.kind]}
          tone={act.kind === "approve" || act.kind === "issue" ? "primary" : "danger"}
          busy={run.isPending}
          onCancel={() => setAct(null)}
          onConfirm={() => {
            if ((act.kind === "reject" || act.kind === "cancel") && comment.trim().length < 3) {
              toast("Give a reason", "error");
              return;
            }
            run.mutate();
          }}
        >
          {act.kind === "issue" ? (
            <p className="text-sm">A PDF is generated from the prepared text and the employee is told it is ready. Issued letters cannot be changed.</p>
          ) : (
            <Field label={act.kind === "approve" ? "Comment (optional)" : "Reason (required)"} htmlFor="lt-comment">
              <Textarea id="lt-comment" rows={3} value={comment} maxLength={1000} onChange={(e) => setComment(e.target.value)} />
            </Field>
          )}
          {act.letter.body && act.kind === "approve" && <p className="mt-2 max-h-48 overflow-y-auto whitespace-pre-wrap rounded bg-slate-50 p-2 text-xs">{act.letter.body}</p>}
        </ConfirmDialog>
      )}
    </>
  );
}

function RequestDialog({ onClose }: { onClose: () => void }) {
  const qc = useQueryClient();
  const templates = useQuery({ queryKey: ["letter-templates", "requestable"], queryFn: () => lettersApi.templates() });
  const [form, setForm] = useState({ template_id: "", purpose: "", addressee: "" });
  const req = useMutation({
    mutationFn: () => lettersApi.request({ template_id: form.template_id, purpose: form.purpose.trim() || null, addressee: form.addressee.trim() || null }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["letters"] });
      toast("Request sent to HR");
      onClose();
    },
    onError: (e) => toast(errorText(e, "Could not send the request"), "error"),
  });
  const chosen = templates.data?.find((t) => t.id === form.template_id);
  return (
    <Dialog title="Request a letter" onClose={onClose}>
      <div className="space-y-3">
        <Field label="Letter" htmlFor="lr-tpl" required>
          <Select id="lr-tpl" value={form.template_id} onChange={(e) => setForm({ ...form, template_id: e.target.value })}>
            <option value="">Choose…</option>
            {templates.data
              ?.filter((t) => t.employee_requestable !== false && t.status !== "archived")
              .map((t) => (
                <option key={t.id} value={t.id}>
                  {t.name}
                </option>
              ))}
          </Select>
        </Field>
        {chosen?.sensitive && <p className="text-xs text-slate-500">This letter contains sensitive details and is approved by HR before it is issued.</p>}
        <Field label="Purpose" htmlFor="lr-purpose">
          <Input id="lr-purpose" value={form.purpose} maxLength={300} onChange={(e) => setForm({ ...form, purpose: e.target.value })} />
        </Field>
        <Field label="Addressed to" htmlFor="lr-to">
          <Input id="lr-to" value={form.addressee} maxLength={200} onChange={(e) => setForm({ ...form, addressee: e.target.value })} />
        </Field>
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button disabled={!form.template_id} loading={req.isPending} onClick={() => req.mutate()}>
            Request
          </Button>
        </div>
      </div>
    </Dialog>
  );
}

export function LettersPage() {
  const { canAny, can } = useAuth();
  const hr = canAny(Perm.LETTERS_MANAGE, Perm.LETTERS_APPROVE);
  const manage = can(Perm.LETTERS_MANAGE);
  const [tab, setTab] = useState("mine");
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(1);
  const [requesting, setRequesting] = useState(false);
  const [preparing, setPreparing] = useState(false);
  const [editing, setEditing] = useState<LetterTemplate | null | "new">(null);
  const scope = tab === "all" ? "all" : "mine";
  const letters = useQuery({ queryKey: ["letters", scope, status, page], queryFn: () => lettersApi.list(scope, status, page), enabled: tab !== "templates" });
  const templates = useQuery({ queryKey: ["letter-templates"], queryFn: () => lettersApi.templates(), enabled: tab === "templates" });
  const tabs = [{ id: "mine", label: "My letters" }, ...(hr ? [{ id: "all", label: "All requests" }] : []), ...(manage ? [{ id: "templates", label: "Templates" }] : [])];
  return (
    <div>
      <PageHeader
        title="HR letters"
        description="Employment verification, experience and other letters, generated from your records."
        actions={
          <span className="flex gap-2">
            <Button variant={manage ? "secondary" : "primary"} onClick={() => setRequesting(true)}>
              Request a letter
            </Button>
            {manage && <Button onClick={() => setPreparing(true)}>Prepare a letter</Button>}
          </span>
        }
      />
      <Tabs label="Letters" active={tab} onChange={(t) => (setTab(t), setPage(1), setStatus(""))} tabs={tabs} />
      {tab === "templates" ? (
        <Card title="Templates" actions={<Button onClick={() => setEditing("new")}>New template</Button>}>
          {templates.isLoading ? (
            <LoadingState />
          ) : !templates.data?.length ? (
            <EmptyState title="No templates yet" />
          ) : (
            <ul className="divide-y divide-slate-100">
              {templates.data.map((t) => (
                <li key={t.id} className="flex items-center justify-between py-2 text-sm">
                  <span>
                    {t.name} <span className="text-xs text-slate-500">{LETTER_KIND_LABEL[t.kind]} · v{t.version}</span> {t.sensitive && <Badge tone="amber">Needs approval</Badge>}
                    {t.employee_requestable && <Badge tone="blue">Requestable</Badge>} {t.status === "archived" && <Badge>Archived</Badge>}
                  </span>
                  <Button variant="secondary" onClick={() => setEditing(t)}>
                    Edit
                  </Button>
                </li>
              ))}
            </ul>
          )}
        </Card>
      ) : (
        <>
          {tab === "all" && (
            <div className="mb-4 max-w-xs">
              <Field label="Status" htmlFor="lt-status">
                <Select id="lt-status" value={status} onChange={(e) => (setStatus(e.target.value), setPage(1))}>
                  <option value="">All</option>
                  {(Object.keys(LETTER_LABEL) as LetterStatus[]).map((s) => (
                    <option key={s} value={s}>
                      {LETTER_LABEL[s]}
                    </option>
                  ))}
                </Select>
              </Field>
            </div>
          )}
          {letters.isLoading ? (
            <LoadingState />
          ) : letters.error ? (
            <ErrorState error={letters.error} />
          ) : !letters.data?.items.length ? (
            <EmptyState title="No letters" />
          ) : (
            <>
              <LetterTable rows={letters.data.items} hr={tab === "all"} />
              <Pagination page={page} pages={pages(letters.data.total, letters.data.page_size)} total={letters.data.total} pageSize={letters.data.page_size} onPageChange={setPage} />
            </>
          )}
        </>
      )}
      {requesting && <RequestDialog onClose={() => setRequesting(false)} />}
      {preparing && <PrepareDialog from={null} onClose={() => setPreparing(false)} />}
      {editing && <TemplateDialog tpl={editing === "new" ? null : editing} onClose={() => setEditing(null)} />}
    </div>
  );
}
