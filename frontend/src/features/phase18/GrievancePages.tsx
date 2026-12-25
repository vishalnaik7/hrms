import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router";

import { grievanceApi, type GrievanceAction, type GrievanceCategory, type GrievanceDetail, type GrievancePriority, type GrievanceStatus, type GrievanceSummary } from "@/api/phase18";
import { Tabs, toast } from "@/components/feedback";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select, StatTile, Textarea } from "@/components/ui";
import { useAuth } from "@/features/auth/AuthProvider";
import { formatDate, formatDateTime } from "@/utils/format";
import { Perm } from "@/utils/permissions";

import { ColleaguePicker, errorText } from "./shared";

const STATUS_TONE: Record<GrievanceStatus, "indigo" | "amber" | "blue" | "green" | "gray" | "red"> = {
  submitted: "indigo",
  acknowledged: "blue",
  investigating: "amber",
  resolved: "green",
  closed: "gray",
  withdrawn: "gray",
  rejected: "red",
};
const ACTIONS: Record<GrievanceStatus, GrievanceAction[]> = {
  submitted: ["acknowledge", "investigate", "reject"],
  acknowledged: ["investigate", "resolve", "reject"],
  investigating: ["resolve"],
  resolved: ["close"],
  closed: [],
  withdrawn: [],
  rejected: [],
};
const ACTION_LABEL: Record<GrievanceAction, string> = { acknowledge: "Acknowledge", investigate: "Start investigation", resolve: "Resolve", close: "Close", reject: "Reject" };
const OPEN: GrievanceStatus[] = ["submitted", "acknowledged", "investigating"];

function CaseRow({ c }: { c: GrievanceSummary }) {
  return (
    <li className="flex flex-wrap items-center gap-2 py-2.5 text-sm">
      <Link className="font-medium text-brand-700 hover:underline" to={`/grievances/${c.id}`}>
        {c.reference}
      </Link>
      <span className="text-slate-700">{c.subject}</span>
      <Badge tone={STATUS_TONE[c.status]}>{c.status}</Badge>
      {c.confidential && <Badge tone="red">Confidential</Badge>}
      {c.overdue && <Badge tone="amber">Overdue</Badge>}
      {!!c.escalation_level && <Badge tone="red">Escalated L{c.escalation_level}</Badge>}
      <span className="ml-auto text-xs text-slate-500">
        {c.category} · {c.assignee ? `${c.assignee} · ` : ""}due {formatDate(c.due_at)}
      </span>
    </li>
  );
}

function RaiseGrievance({ categories }: { categories: GrievanceCategory[] }) {
  const qc = useQueryClient();
  const [category, setCategory] = useState("");
  const [subject, setSubject] = useState("");
  const [description, setDescription] = useState("");
  const [respondent, setRespondent] = useState("");
  const [confidential, setConfidential] = useState(false);
  const [priority, setPriority] = useState<GrievancePriority>("normal");
  const [touched, setTouched] = useState(false);
  const cat = categories.find((c) => c.id === category);
  const errors = {
    category: !category ? "Choose a category" : undefined,
    subject: subject.trim().length < 5 ? "At least 5 characters" : undefined,
    description: description.trim().length < 20 ? "At least 20 characters" : undefined,
  };
  const submit = useMutation({
    mutationFn: () =>
      grievanceApi.submit({ category_id: category, subject: subject.trim(), description: description.trim(), respondent_employee_id: respondent || null, confidential: confidential || !!cat?.sensitive, priority }),
    onSuccess: (c) => {
      toast(`Grievance ${c.reference} submitted.`);
      setSubject("");
      setDescription("");
      setRespondent("");
      setConfidential(false);
      setTouched(false);
      void qc.invalidateQueries({ queryKey: ["grievances"] });
    },
    onError: (e) => toast(errorText(e, "Could not submit"), "error"),
  });
  return (
    <Card title="Raise a grievance">
      <p className="mb-3 text-sm text-slate-600">
        Only the people handling grievances see your case. If you name someone, they are never told and cannot handle the case. Sensitive
        categories are always confidential.
      </p>
      <form
        noValidate
        className="grid gap-3 sm:grid-cols-2"
        onSubmit={(e) => {
          e.preventDefault();
          setTouched(true);
          if (!errors.category && !errors.subject && !errors.description) submit.mutate();
        }}
      >
        <Field label="Category" htmlFor="gr-cat" required error={touched ? errors.category : undefined}>
          <Select id="gr-cat" value={category} aria-invalid={touched && !!errors.category} onChange={(e) => setCategory(e.target.value)}>
            <option value="">Choose…</option>
            {categories.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
                {c.sensitive ? " (confidential)" : ""}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Priority" htmlFor="gr-pri">
          <Select id="gr-pri" value={priority} onChange={(e) => setPriority(e.target.value as GrievancePriority)}>
            <option value="low">Low</option>
            <option value="normal">Normal</option>
            <option value="high">High</option>
            <option value="urgent">Urgent</option>
          </Select>
        </Field>
        <Field label="Subject" htmlFor="gr-subj" required className="sm:col-span-2" error={touched ? errors.subject : undefined}>
          <Input id="gr-subj" maxLength={200} value={subject} aria-invalid={touched && !!errors.subject} onChange={(e) => setSubject(e.target.value)} />
        </Field>
        <Field label="What happened" htmlFor="gr-desc" required className="sm:col-span-2" error={touched ? errors.description : undefined}>
          <Textarea id="gr-desc" rows={5} maxLength={10000} value={description} aria-invalid={touched && !!errors.description} onChange={(e) => setDescription(e.target.value)} />
        </Field>
        <Field label="Person concerned (optional)" htmlFor="gr-resp" className="sm:col-span-2">
          <ColleaguePicker id="gr-resp" value={respondent} onChange={setRespondent} />
        </Field>
        <label className="flex items-center gap-2 text-sm sm:col-span-2">
          <input type="checkbox" className="size-4 rounded border-slate-300" checked={confidential || !!cat?.sensitive} disabled={!!cat?.sensitive} onChange={(e) => setConfidential(e.target.checked)} />
          Confidential (only designated handlers see it)
        </label>
        <div>
          <Button type="submit" loading={submit.isPending}>
            Submit grievance
          </Button>
        </div>
      </form>
    </Card>
  );
}

function MyCases() {
  const mine = useQuery({ queryKey: ["grievances", "mine"], queryFn: () => grievanceApi.mine() });
  return (
    <Card title="My grievances">
      {mine.isLoading ? (
        <LoadingState />
      ) : mine.isError ? (
        <ErrorState error={mine.error} onRetry={() => void mine.refetch()} />
      ) : !mine.data?.items.length ? (
        <EmptyState title="You have not raised any grievances" />
      ) : (
        <ul className="divide-y divide-slate-100">{mine.data.items.map((c) => <CaseRow key={c.id} c={c} />)}</ul>
      )}
    </Card>
  );
}

function Queue() {
  const [status, setStatus] = useState("");
  const [mineOnly, setMineOnly] = useState(false);
  const [overdue, setOverdue] = useState(false);
  const cases = useQuery({
    queryKey: ["grievances", "queue", status, mineOnly, overdue],
    queryFn: () => grievanceApi.cases({ status: status || undefined, assigned_to_me: mineOnly || undefined, overdue: overdue || undefined }),
  });
  const report = useQuery({ queryKey: ["grievances", "report"], queryFn: grievanceApi.report });
  return (
    <div className="space-y-6">
      {report.data && (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <StatTile label="Open" value={report.data.open} />
          <StatTile label="Overdue" value={report.data.overdue} />
          <StatTile label="Escalated" value={report.data.escalated} />
          <StatTile label="Average resolution" value={report.data.average_resolution_days ? `${report.data.average_resolution_days} days` : "—"} hint={report.data.includes_confidential ? "Includes confidential cases" : "Excludes confidential cases"} />
        </div>
      )}
      <Card
        title="Case queue"
        actions={
          <div className="flex flex-wrap items-center gap-3 text-sm">
            <Select aria-label="Status" value={status} onChange={(e) => setStatus(e.target.value)}>
              <option value="">All statuses</option>
              {Object.keys(STATUS_TONE).map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </Select>
            <label className="flex items-center gap-1.5">
              <input type="checkbox" checked={mineOnly} onChange={(e) => setMineOnly(e.target.checked)} /> Assigned to me
            </label>
            <label className="flex items-center gap-1.5">
              <input type="checkbox" checked={overdue} onChange={(e) => setOverdue(e.target.checked)} /> Overdue
            </label>
          </div>
        }
      >
        {cases.isLoading ? (
          <LoadingState />
        ) : cases.isError ? (
          <ErrorState error={cases.error} onRetry={() => void cases.refetch()} />
        ) : !cases.data?.items.length ? (
          <EmptyState title="No cases match" />
        ) : (
          <ul className="divide-y divide-slate-100">{cases.data.items.map((c) => <CaseRow key={c.id} c={c} />)}</ul>
        )}
      </Card>
    </div>
  );
}

function Categories() {
  const qc = useQueryClient();
  const cats = useQuery({ queryKey: ["grievances", "categories", "all"], queryFn: () => grievanceApi.categories(true) });
  const [name, setName] = useState("");
  const [sla, setSla] = useState(15);
  const [sensitive, setSensitive] = useState(false);
  const refresh = () => void qc.invalidateQueries({ queryKey: ["grievances"] });
  const create = useMutation({
    mutationFn: () => grievanceApi.createCategory({ name: name.trim(), description: null, sla_days: sla, sensitive, status: "active" }),
    onSuccess: () => {
      toast("Category added.");
      setName("");
      setSensitive(false);
      refresh();
    },
    onError: (e) => toast(errorText(e, "Could not add the category"), "error"),
  });
  const toggle = useMutation({
    mutationFn: (c: GrievanceCategory) => grievanceApi.updateCategory(c.id, { name: c.name, description: c.description, sla_days: c.sla_days, sensitive: c.sensitive, status: c.status === "active" ? "inactive" : "active" }),
    onSuccess: refresh,
    onError: (e) => toast(errorText(e, "Could not update"), "error"),
  });
  return (
    <Card title="Categories">
      {cats.isLoading ? (
        <LoadingState />
      ) : cats.isError ? (
        <ErrorState error={cats.error} />
      ) : !cats.data?.length ? (
        <EmptyState title="No categories yet" description="Employees can raise grievances once at least one category exists." />
      ) : (
        <ul className="mb-4 divide-y divide-slate-100 text-sm">
          {cats.data.map((c) => (
            <li key={c.id} className="flex flex-wrap items-center gap-2 py-2">
              <span className="font-medium">{c.name}</span>
              <span className="text-slate-500">{c.sla_days} days to resolve</span>
              {c.sensitive && <Badge tone="red">Sensitive</Badge>}
              {c.status === "inactive" && <Badge tone="gray">Inactive</Badge>}
              <Button variant="ghost" className="ml-auto" onClick={() => toggle.mutate(c)}>
                {c.status === "active" ? "Deactivate" : "Activate"}
              </Button>
            </li>
          ))}
        </ul>
      )}
      <form
        className="grid gap-3 sm:grid-cols-3"
        onSubmit={(e) => {
          e.preventDefault();
          create.mutate();
        }}
      >
        <Field label="Name" htmlFor="gc-name" required>
          <Input id="gc-name" maxLength={100} value={name} onChange={(e) => setName(e.target.value)} />
        </Field>
        <Field label="Days to resolve" htmlFor="gc-sla" required>
          <Input id="gc-sla" type="number" min={1} max={365} value={sla} onChange={(e) => setSla(Number(e.target.value))} />
        </Field>
        <label className="flex items-center gap-2 self-end pb-2 text-sm">
          <input type="checkbox" className="size-4 rounded border-slate-300" checked={sensitive} onChange={(e) => setSensitive(e.target.checked)} /> Sensitive (always confidential)
        </label>
        <div>
          <Button type="submit" loading={create.isPending} disabled={name.trim().length < 2 || sla < 1 || sla > 365}>
            Add category
          </Button>
        </div>
      </form>
    </Card>
  );
}

/** Grievances (Phase 18): employees raise and follow their own cases; handlers work the queue. */
export function GrievancesPage() {
  const { can, canAny } = useAuth();
  const submitter = can(Perm.GRIEVANCES_SUBMIT);
  const handler = canAny(Perm.GRIEVANCES_MANAGE, Perm.GRIEVANCES_CONFIDENTIAL);
  const categories = useQuery({ queryKey: ["grievances", "categories"], queryFn: () => grievanceApi.categories(), enabled: submitter || handler });
  const tabs = [submitter && { id: "mine", label: "My grievances" }, handler && { id: "queue", label: "Case queue" }, can(Perm.GRIEVANCES_MANAGE) && { id: "categories", label: "Categories" }].filter(
    (t): t is { id: string; label: string } => !!t,
  );
  const [active, setActive] = useState(tabs[0]?.id ?? "mine");
  return (
    <div>
      <PageHeader title="Grievances" description="Raise a concern in confidence and follow it to resolution." />
      {tabs.length > 1 && <Tabs tabs={tabs} active={active} onChange={setActive} label="Grievances" />}
      {active === "mine" && submitter && (
        <div className="space-y-6">
          {categories.isLoading ? <LoadingState /> : categories.isError ? <ErrorState error={categories.error} /> : <RaiseGrievance categories={categories.data ?? []} />}
          <MyCases />
        </div>
      )}
      {active === "queue" && handler && <Queue />}
      {active === "categories" && <Categories />}
    </div>
  );
}

function HandlerPanel({ c }: { c: GrievanceDetail }) {
  const { can } = useAuth();
  const qc = useQueryClient();
  const set = (d: GrievanceDetail) => {
    qc.setQueryData(["grievance", c.id], d);
    void qc.invalidateQueries({ queryKey: ["grievances"] });
  };
  const fail = (e: unknown) => toast(errorText(e, "Could not update the case"), "error");
  const [note, setNote] = useState("");
  const handlers = useQuery({ queryKey: ["grievances", "handlers", c.confidential], queryFn: () => grievanceApi.handlers(c.confidential) });
  const transition = useMutation({
    mutationFn: (a: GrievanceAction) => grievanceApi.transition(c.id, a, note.trim() || null, c.version),
    onSuccess: (d) => {
      toast(`Case ${d.status}.`);
      setNote("");
      set(d);
    },
    onError: fail,
  });
  const assign = useMutation({ mutationFn: (u: string | null) => grievanceApi.assign(c.id, u), onSuccess: (d) => (toast("Assignment updated."), set(d)), onError: fail });
  const update = useMutation({ mutationFn: (b: { priority?: GrievancePriority; confidential?: boolean }) => grievanceApi.update(c.id, b), onSuccess: set, onError: fail });
  const actions = ACTIONS[c.status];
  return (
    <Card title="Handling">
      <dl className="mb-4 grid gap-3 text-sm sm:grid-cols-2">
        <div>
          <dt className="text-slate-500">Raised by</dt>
          <dd>{c.complainant ?? "—"}</dd>
        </div>
        <div>
          <dt className="text-slate-500">Person concerned</dt>
          <dd>{c.respondent ?? "—"}</dd>
        </div>
        <Field label="Assigned to" htmlFor="gr-assign">
          <Select id="gr-assign" value={c.assigned_to ?? ""} onChange={(e) => assign.mutate(e.target.value || null)}>
            <option value="">Unassigned</option>
            {handlers.data?.map((h) => (
              <option key={h.user_id} value={h.user_id}>
                {h.name}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Priority" htmlFor="gr-prio">
          <Select id="gr-prio" value={c.priority} onChange={(e) => update.mutate({ priority: e.target.value as GrievancePriority })}>
            <option value="low">Low</option>
            <option value="normal">Normal</option>
            <option value="high">High</option>
            <option value="urgent">Urgent</option>
          </Select>
        </Field>
        {can(Perm.GRIEVANCES_CONFIDENTIAL) && (
          <label className="flex items-center gap-2 sm:col-span-2">
            <input type="checkbox" className="size-4 rounded border-slate-300" checked={c.confidential} onChange={(e) => update.mutate({ confidential: e.target.checked })} /> Confidential
          </label>
        )}
      </dl>
      {actions.length > 0 && (
        <div className="space-y-2 border-t border-slate-100 pt-3">
          <Field label="Note to the complainant" htmlFor="gr-note" hint="Required to resolve or reject; shown to the person who raised the case">
            <Textarea id="gr-note" rows={2} maxLength={5000} value={note} onChange={(e) => setNote(e.target.value)} />
          </Field>
          <div className="flex flex-wrap gap-2">
            {actions.map((a) => (
              <Button
                key={a}
                variant={a === "reject" ? "danger" : a === "resolve" ? "primary" : "secondary"}
                loading={transition.isPending && transition.variables === a}
                disabled={(a === "resolve" || a === "reject") && !note.trim()}
                onClick={() => transition.mutate(a)}
              >
                {ACTION_LABEL[a]}
              </Button>
            ))}
          </div>
        </div>
      )}
    </Card>
  );
}

export function GrievanceCasePage() {
  const { id = "" } = useParams();
  const qc = useQueryClient();
  const query = useQuery({ queryKey: ["grievance", id], queryFn: () => grievanceApi.get(id) });
  const [message, setMessage] = useState("");
  const [internal, setInternal] = useState(false);
  const [reason, setReason] = useState("");
  const set = (d: GrievanceDetail) => {
    qc.setQueryData(["grievance", id], d);
    void qc.invalidateQueries({ queryKey: ["grievances"] });
  };
  const fail = (e: unknown) => toast(errorText(e, "Could not update the case"), "error");
  const send = useMutation({ mutationFn: () => grievanceApi.message(id, message.trim(), internal), onSuccess: (d) => (setMessage(""), set(d)), onError: fail });
  const withdraw = useMutation({ mutationFn: () => grievanceApi.withdraw(id, reason.trim() || null), onSuccess: (d) => (toast("Grievance withdrawn."), setReason(""), set(d)), onError: fail });
  const reopen = useMutation({ mutationFn: () => grievanceApi.reopen(id, reason.trim()), onSuccess: (d) => (toast("Grievance reopened."), setReason(""), set(d)), onError: fail });
  if (query.isLoading) return <LoadingState />;
  if (query.isError) return <ErrorState error={query.error} onRetry={() => void query.refetch()} />;
  const c = query.data!;
  const open = OPEN.includes(c.status);
  return (
    <div className="space-y-6">
      <PageHeader
        title={`${c.reference} · ${c.subject}`}
        description={
          <>
            <Badge tone={STATUS_TONE[c.status]}>{c.status}</Badge> {c.confidential && <Badge tone="red">Confidential</Badge>} {c.category} · due {formatDate(c.due_at)}{" "}
            {c.overdue && <Badge tone="amber">Overdue</Badge>} ·{" "}
            <Link className="text-brand-700 underline" to="/grievances">
              All grievances
            </Link>
          </>
        }
      />
      <div className="grid gap-6 lg:grid-cols-3">
        <div className="space-y-6 lg:col-span-2">
          <Card title="Description">
            <p className="whitespace-pre-wrap text-sm text-slate-800">{c.description}</p>
            {c.resolution && (
              <div className="mt-4">
                <Alert tone="green">Resolution: {c.resolution}</Alert>
              </div>
            )}
          </Card>
          <Card title="Conversation">
            {!c.messages.length ? (
              <p className="text-sm text-slate-500">No messages yet.</p>
            ) : (
              <ul className="space-y-3 text-sm">
                {c.messages.map((m) => (
                  <li key={m.id} className={m.internal ? "rounded-lg bg-amber-50 p-3" : "rounded-lg bg-slate-50 p-3"}>
                    <p className="text-xs text-slate-500">
                      {m.author ?? "—"} · {formatDateTime(m.created_at)} {m.internal && <Badge tone="amber">Internal</Badge>}
                    </p>
                    <p className="mt-1 whitespace-pre-wrap">{m.body}</p>
                  </li>
                ))}
              </ul>
            )}
            {(open || c.status === "resolved") && (
              <form
                className="mt-4 space-y-2"
                onSubmit={(e) => {
                  e.preventDefault();
                  send.mutate();
                }}
              >
                <Textarea aria-label="Message" rows={3} maxLength={5000} value={message} onChange={(e) => setMessage(e.target.value)} />
                <div className="flex flex-wrap items-center gap-3">
                  {c.is_handler && (
                    <label className="flex items-center gap-2 text-sm">
                      <input type="checkbox" checked={internal} onChange={(e) => setInternal(e.target.checked)} /> Internal note (not shown to the complainant)
                    </label>
                  )}
                  <Button type="submit" loading={send.isPending} disabled={!message.trim()}>
                    Send
                  </Button>
                </div>
              </form>
            )}
          </Card>
          <Card title="History">
            <ul className="space-y-1 text-xs text-slate-600">
              {c.history.map((h, i) => (
                <li key={i}>
                  {formatDateTime(h.created_at)} · {h.actor ?? "System"} · {h.action.replaceAll("_", " ")}
                  {h.note ? ` — ${h.note}` : ""} {h.internal && <Badge tone="amber">Internal</Badge>}
                </li>
              ))}
            </ul>
          </Card>
        </div>
        <div className="space-y-6">
          {c.is_handler && <HandlerPanel key={c.version} c={c} />}
          {c.is_complainant && (open || c.status === "resolved") && (
            <Card title={open ? "Withdraw" : "Not satisfied?"}>
              <Field label={open ? "Reason (optional)" : "Why reopen"} htmlFor="gr-reason" hint={open ? undefined : "At least 5 characters"}>
                <Textarea id="gr-reason" rows={2} maxLength={1000} value={reason} onChange={(e) => setReason(e.target.value)} />
              </Field>
              <div className="mt-2">
                {open ? (
                  <Button variant="secondary" loading={withdraw.isPending} onClick={() => withdraw.mutate()}>
                    Withdraw grievance
                  </Button>
                ) : (
                  <Button variant="secondary" loading={reopen.isPending} disabled={reason.trim().length < 5} onClick={() => reopen.mutate()}>
                    Reopen
                  </Button>
                )}
              </div>
            </Card>
          )}
        </div>
      </div>
    </div>
  );
}
