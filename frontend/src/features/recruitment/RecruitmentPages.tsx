import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link, useParams } from "react-router";

import { ApiError } from "@/api/client";
import { recruitmentApi, type Application, type Requisition, type RequisitionStatus } from "@/api/phase10";
import { Pagination } from "@/components/Pagination";
import { TabPanel, Tabs, toast } from "@/components/feedback";
import { Dialog } from "@/components/subscription";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select, Textarea } from "@/components/ui";
import { errorMessage } from "@/features/admin/components";
import { useAuth } from "@/features/auth/AuthProvider";
import { formatDate, formatDateTime } from "@/utils/format";
import { Perm, type Permission } from "@/utils/permissions";

const STATUS_TONE: Record<RequisitionStatus, "gray" | "amber" | "green" | "red"> = {
  draft: "gray",
  pending_approval: "amber",
  approved: "green",
  rejected: "red",
  published: "green",
  paused: "amber",
  closed: "gray",
  archived: "gray",
};
const label = (s: string) => s.replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase());

/** Which requisition actions this person may see for a status (the server checks again). */
function actionsFor(status: RequisitionStatus, can: (...p: Permission[]) => boolean): string[] {
  const manage = can(Perm.RECRUITMENT_MANAGE);
  const approve = can(Perm.RECRUITMENT_APPROVE);
  const out: string[] = [];
  if (manage && (status === "draft" || status === "rejected")) out.push("submit");
  if (approve && status === "pending_approval") out.push("approve", "reject");
  if (manage && (status === "approved" || status === "paused")) out.push("publish");
  if (manage && status === "published") out.push("pause");
  if (manage && ["approved", "published", "paused"].includes(status)) out.push("close");
  if (manage && ["draft", "rejected", "closed"].includes(status)) out.push("archive");
  return out;
}

// --- Overview ------------------------------------------------------------------------------------

export function RecruitmentPage() {
  const { can } = useAuth();
  const [tab, setTab] = useState("requisitions");
  const tabs = [{ id: "requisitions", label: "Requisitions" }, ...(can(Perm.RECRUITMENT_READ) ? [{ id: "candidates", label: "Candidates" }] : []), { id: "interviews", label: "My interviews" }];
  return (
    <>
      <PageHeader title="Recruitment" description="Requisitions with approval, candidates, pipeline, interviews and offers. Decisions are always made by people." />
      <Tabs label="Recruitment" tabs={tabs} active={tab} onChange={setTab} />
      <div className="mt-4">
        <TabPanel id={tab}>
          {tab === "requisitions" && <RequisitionList />}
          {tab === "candidates" && <CandidateList />}
          {tab === "interviews" && <MyInterviews />}
        </TabPanel>
      </div>
    </>
  );
}

function RequisitionList() {
  const { can } = useAuth();
  const [page, setPage] = useState(1);
  const [q, setQ] = useState("");
  const [creating, setCreating] = useState(false);
  const list = useQuery({ queryKey: ["recruitment", "requisitions", page, q], queryFn: () => recruitmentApi.requisitions({ page, q }) });
  if (list.isLoading) return <LoadingState />;
  if (list.error || !list.data) return <ErrorState error={list.error} onRetry={() => list.refetch()} />;
  return (
    <Card title="Job requisitions" actions={can(Perm.RECRUITMENT_MANAGE) && <Button onClick={() => setCreating(true)}>New requisition</Button>}>
      <Input aria-label="Search requisitions" placeholder="Search by title or code" className="mb-3 max-w-sm" value={q} onChange={(e) => (setQ(e.target.value), setPage(1))} />
      {!list.data.items.length ? (
        <EmptyState title="No requisitions" description="Requisitions you may see appear here." />
      ) : (
        <table className="w-full text-sm">
          <thead><tr className="text-left text-slate-500"><th className="py-2">Requisition</th><th>Department</th><th>Status</th><th className="text-right">Applications</th></tr></thead>
          <tbody>
            {list.data.items.map((r) => (
              <tr key={r.id} className="border-t border-slate-100">
                <td className="py-2"><Link className="font-medium text-brand-700 hover:underline" to={`/recruitment/requisitions/${r.id}`}>{r.title}</Link> <span className="text-slate-400">{r.code}</span></td>
                <td>{r.department?.name ?? "—"}</td>
                <td><Badge tone={STATUS_TONE[r.status]}>{label(r.status)}</Badge></td>
                <td className="text-right tabular-nums">{r.applications}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <Pagination page={page} pages={Math.ceil(list.data.total / list.data.page_size)} pageSize={list.data.page_size} total={list.data.total} onPageChange={setPage} />
      {creating && <RequisitionDialog onClose={() => setCreating(false)} />}
    </Card>
  );
}

function RequisitionDialog({ onClose }: { onClose: () => void }) {
  const qc = useQueryClient();
  const { can } = useAuth();
  const [form, setForm] = useState({ title: "", description: "", skills: "", vacancies: "1", salary_min: "", salary_max: "", salary_currency: "INR" });
  const create = useMutation({
    mutationFn: () =>
      recruitmentApi.createRequisition({
        title: form.title,
        description: form.description,
        skills: form.skills.split(",").map((s) => s.trim()).filter(Boolean),
        vacancies: Number(form.vacancies) || 1,
        ...(can(Perm.RECRUITMENT_SALARY) && form.salary_min ? { salary_min: form.salary_min, salary_max: form.salary_max || null, salary_currency: form.salary_currency } : {}),
      }),
    onSuccess: () => (qc.invalidateQueries({ queryKey: ["recruitment", "requisitions"] }), toast("Draft requisition created."), onClose()),
    onError: (e) => toast(errorMessage(e, "Could not create the requisition"), "error"),
  });
  return (
    <Dialog title="New requisition" onClose={onClose} wide>
      <form className="grid gap-3 sm:grid-cols-2" onSubmit={(e) => (e.preventDefault(), create.mutate())}>
        <Field label="Job title" htmlFor="rq-title" className="sm:col-span-2"><Input id="rq-title" required minLength={3} maxLength={150} value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} /></Field>
        <Field label="Description" htmlFor="rq-desc" className="sm:col-span-2"><Textarea id="rq-desc" rows={4} value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} /></Field>
        <Field label="Required skills (comma separated)" htmlFor="rq-skills"><Input id="rq-skills" value={form.skills} onChange={(e) => setForm({ ...form, skills: e.target.value })} /></Field>
        <Field label="Vacancies" htmlFor="rq-vac"><Input id="rq-vac" type="number" min={1} value={form.vacancies} onChange={(e) => setForm({ ...form, vacancies: e.target.value })} /></Field>
        {can(Perm.RECRUITMENT_SALARY) && (
          <>
            <Field label="Salary from (confidential)" htmlFor="rq-smin"><Input id="rq-smin" type="number" min={0} value={form.salary_min} onChange={(e) => setForm({ ...form, salary_min: e.target.value })} /></Field>
            <Field label="Salary to" htmlFor="rq-smax"><Input id="rq-smax" type="number" min={0} value={form.salary_max} onChange={(e) => setForm({ ...form, salary_max: e.target.value })} /></Field>
          </>
        )}
        <div className="flex gap-2 sm:col-span-2"><Button type="submit" loading={create.isPending}>Create draft</Button><Button variant="ghost" onClick={onClose}>Cancel</Button></div>
      </form>
    </Dialog>
  );
}

// --- Requisition and pipeline --------------------------------------------------------------------

export function RequisitionPage() {
  const { id = "" } = useParams();
  const qc = useQueryClient();
  const { can } = useAuth();
  const req = useQuery({ queryKey: ["recruitment", "requisition", id], queryFn: () => recruitmentApi.requisition(id) });
  const action = useMutation({
    mutationFn: ({ name, comment }: { name: string; comment?: string }) => recruitmentApi.requisitionAction(id, name, comment),
    onSuccess: (r) => (qc.setQueryData(["recruitment", "requisition", id], r), toast(`Requisition is now ${label(r.status).toLowerCase()}.`)),
    onError: (e) => toast(errorMessage(e, "The action was refused"), "error"),
  });
  if (req.isLoading) return <LoadingState />;
  if (req.error || !req.data) return <ErrorState error={req.error} onRetry={() => req.refetch()} />;
  const r = req.data;
  const run = (name: string) => {
    const comment = name === "reject" ? window.prompt("Reason for rejecting") ?? "" : undefined;
    if (name === "reject" && !comment) return;
    action.mutate({ name, comment });
  };
  return (
    <>
      <PageHeader
        title={`${r.title} · ${r.code}`}
        description={<span className="flex flex-wrap items-center gap-2"><Badge tone={STATUS_TONE[r.status]}>{label(r.status)}</Badge>{r.department?.name}{r.hiring_manager && <> · Hiring manager {r.hiring_manager.name}</>}</span>}
        actions={<div className="flex flex-wrap gap-2">{actionsFor(r.status, can).map((a) => <Button key={a} variant={a === "approve" || a === "publish" ? "primary" : "secondary"} onClick={() => run(a)}>{label(a)}</Button>)}</div>}
      />
      <div className="grid gap-4 lg:grid-cols-3">
        <Card title="Details" className="lg:col-span-1">
          <dl className="grid grid-cols-2 gap-2 text-sm">
            <dt className="text-slate-500">Vacancies</dt><dd>{r.vacancies}</dd>
            <dt className="text-slate-500">Workplace</dt><dd>{label(r.workplace)}</dd>
            <dt className="text-slate-500">Skills</dt><dd>{r.skills.join(", ") || "—"}</dd>
            <dt className="text-slate-500">Salary</dt><dd>{r.salary_visible ? (r.salary_min ? `${r.salary_currency} ${r.salary_min}–${r.salary_max ?? ""}` : "Not set") : "Restricted"}</dd>
            <dt className="text-slate-500">Deadline</dt><dd>{r.deadline ? formatDate(r.deadline) : "—"}</dd>
          </dl>
          {r.description && <p className="mt-3 whitespace-pre-wrap text-sm text-slate-700">{r.description}</p>}
        </Card>
        <div className="lg:col-span-2"><Pipeline requisition={r} /></div>
      </div>
    </>
  );
}

function Pipeline({ requisition }: { requisition: Requisition }) {
  const { can } = useAuth();
  const qc = useQueryClient();
  const stages = useQuery({ queryKey: ["recruitment", "pipeline", requisition.id], queryFn: () => recruitmentApi.pipeline(requisition.id) });
  const [selected, setSelected] = useState<Application | null>(null);
  const [adding, setAdding] = useState(false);
  const columns = (stages.data ?? []).filter((s) => s.kind === "active" || (s.count ?? 0) > 0);
  return (
    <Card title="Pipeline" actions={can(Perm.RECRUITMENT_MANAGE) && ["approved", "published", "paused"].includes(requisition.status) && <Button variant="secondary" onClick={() => setAdding(true)}>Add candidate</Button>}>
      {stages.isLoading ? <LoadingState /> : (
        <div className="flex gap-3 overflow-x-auto pb-2" role="list" aria-label="Pipeline stages">
          {columns.map((s) => <StageColumn key={s.id} requisitionId={requisition.id} stageId={s.id} label={s.label} count={s.count ?? 0} onOpen={setSelected} />)}
        </div>
      )}
      {selected && <ApplicationPanel app={selected} onClose={() => (setSelected(null), qc.invalidateQueries({ queryKey: ["recruitment"] }))} />}
      {adding && <AddCandidateDialog requisitionId={requisition.id} onClose={() => (setAdding(false), qc.invalidateQueries({ queryKey: ["recruitment"] }))} />}
    </Card>
  );
}

function StageColumn({ requisitionId, stageId, label: title, count, onOpen }: { requisitionId: string; stageId: string; label: string; count: number; onOpen: (a: Application) => void }) {
  const [page, setPage] = useState(1);
  const apps = useQuery({ queryKey: ["recruitment", "column", requisitionId, stageId, page], queryFn: () => recruitmentApi.applications({ requisition_id: requisitionId, stage_id: stageId, page, page_size: 10 }), enabled: count > 0 });
  return (
    <section role="listitem" className="w-60 shrink-0 rounded-lg bg-slate-50 p-2" aria-label={`${title}: ${count}`}>
      <h3 className="mb-2 flex justify-between text-xs font-semibold uppercase tracking-wide text-slate-500"><span>{title}</span><span>{count}</span></h3>
      <ul className="space-y-2">
        {apps.data?.items.map((a) => (
          <li key={a.id}>
            <button type="button" className="w-full rounded-md border border-slate-200 bg-white p-2 text-left text-sm hover:border-brand-300" onClick={() => onOpen(a)}>
              <span className="font-medium">{a.candidate.full_name}</span>
              <span className="block truncate text-xs text-slate-500">{a.candidate.skills.slice(0, 4).join(", ") || "No skills recorded"}</span>
            </button>
          </li>
        ))}
      </ul>
      {count > 10 && <div className="mt-2 flex justify-between text-xs"><button type="button" disabled={page === 1} onClick={() => setPage(page - 1)}>Previous</button><button type="button" disabled={page * 10 >= count} onClick={() => setPage(page + 1)}>Next</button></div>}
    </section>
  );
}

function AddCandidateDialog({ requisitionId, onClose }: { requisitionId: string; onClose: () => void }) {
  const [form, setForm] = useState({ first_name: "", last_name: "", email: "", phone: "", skills: "" });
  const [duplicates, setDuplicates] = useState<{ candidate_id: string; name: string }[] | null>(null);
  const save = useMutation({
    mutationFn: async (force: boolean) => {
      const c = await recruitmentApi.createCandidate({ first_name: form.first_name, last_name: form.last_name, email: form.email || null, phone: form.phone || null, skills: form.skills.split(",").map((s) => s.trim()).filter(Boolean), consent_source: "recruiter", consent_at: new Date().toISOString() }, force);
      return recruitmentApi.apply(c.id, requisitionId);
    },
    onSuccess: () => (toast("Candidate added to the pipeline."), onClose()),
    onError: (e) => {
      if (e instanceof ApiError && e.code === "possible_duplicate") setDuplicates((e.rawDetails as { candidate_id: string; name: string }[]) ?? []);
      else toast(errorMessage(e, "Could not add the candidate"), "error");
    },
  });
  const useExisting = useMutation({ mutationFn: (cid: string) => recruitmentApi.apply(cid, requisitionId), onSuccess: () => (toast("Existing candidate added."), onClose()), onError: (e) => toast(errorMessage(e, "Could not add"), "error") });
  return (
    <Dialog title="Add candidate" onClose={onClose}>
      {duplicates ? (
        <div className="space-y-3 text-sm">
          <Alert>A candidate with the same e-mail or phone exists.</Alert>
          {duplicates.map((d) => <Button key={d.candidate_id} variant="secondary" onClick={() => useExisting.mutate(d.candidate_id)}>Use {d.name}</Button>)}
          <Button variant="ghost" onClick={() => save.mutate(true)}>Create a separate record anyway</Button>
        </div>
      ) : (
        <form className="grid gap-3" onSubmit={(e) => (e.preventDefault(), save.mutate(false))}>
          <Field label="First name" htmlFor="ac-fn"><Input id="ac-fn" required value={form.first_name} onChange={(e) => setForm({ ...form, first_name: e.target.value })} /></Field>
          <Field label="Last name" htmlFor="ac-ln"><Input id="ac-ln" value={form.last_name} onChange={(e) => setForm({ ...form, last_name: e.target.value })} /></Field>
          <Field label="E-mail" htmlFor="ac-email"><Input id="ac-email" type="email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} /></Field>
          <Field label="Phone" htmlFor="ac-phone"><Input id="ac-phone" value={form.phone} onChange={(e) => setForm({ ...form, phone: e.target.value })} /></Field>
          <Field label="Skills (comma separated)" htmlFor="ac-skills"><Input id="ac-skills" value={form.skills} onChange={(e) => setForm({ ...form, skills: e.target.value })} /></Field>
          <p className="text-xs text-slate-500">Record the candidate's consent to processing their data before adding them.</p>
          <Button type="submit" loading={save.isPending}>Add to pipeline</Button>
        </form>
      )}
    </Dialog>
  );
}

const MATCH_TONE = { matched: "green", unverified: "amber", missing: "red" } as const;

function ApplicationPanel({ app, onClose }: { app: Application; onClose: () => void }) {
  const { can } = useAuth();
  const qc = useQueryClient();
  const stages = useQuery({ queryKey: ["recruitment", "stages"], queryFn: recruitmentApi.stages });
  const match = useQuery({ queryKey: ["recruitment", "match", app.id], queryFn: () => recruitmentApi.match(app.id) });
  const history = useQuery({ queryKey: ["recruitment", "apphistory", app.id], queryFn: () => recruitmentApi.appHistory(app.id) });
  const offers = useQuery({ queryKey: ["recruitment", "offers", app.id], queryFn: () => recruitmentApi.offers(app.id) });
  const refresh = () => qc.invalidateQueries({ queryKey: ["recruitment"] });
  const move = useMutation({ mutationFn: (stageId: string) => recruitmentApi.move(app.id, stageId, app.version), onSuccess: () => (toast("Moved."), onClose()), onError: (e) => toast(errorMessage(e, "Could not move"), "error") });
  const reject = useMutation({ mutationFn: (reason: string) => recruitmentApi.reject(app.id, reason), onSuccess: () => (toast("Application rejected."), onClose()), onError: (e) => toast(errorMessage(e, "Could not reject"), "error") });
  const offer = useMutation({ mutationFn: (title: string) => recruitmentApi.createOffer(app.id, { job_title: title }), onSuccess: () => (refresh(), toast("Offer draft created.")), onError: (e) => toast(errorMessage(e, "Could not create the offer"), "error") });
  const offerAction = useMutation({ mutationFn: ({ id, a }: { id: string; a: string }) => (a === "accept" ? recruitmentApi.offerResponse(id, true) : a === "decline" ? recruitmentApi.offerResponse(id, false) : a === "handoff" ? recruitmentApi.handoff(id) : recruitmentApi.offerAction(id, a, a === "reject" || a === "withdraw" ? window.prompt("Reason") ?? "" : undefined)), onSuccess: () => (refresh(), toast("Offer updated.")), onError: (e) => toast(errorMessage(e, "The offer action was refused"), "error") });
  const manage = can(Perm.RECRUITMENT_MANAGE);
  return (
    <Dialog title={app.candidate.full_name} description={<Link className="text-brand-700 underline" to={`/recruitment/candidates/${app.candidate.id}`}>Open candidate</Link>} onClose={onClose} wide>
      <div className="space-y-4 text-sm">
        <p>Stage: <Badge tone="gray">{app.stage.label}</Badge> {app.status !== "active" && <Badge tone={app.status === "hired" ? "green" : "red"}>{label(app.status)}</Badge>}</p>
        {manage && app.status === "active" && (
          <div className="flex flex-wrap items-end gap-2">
            <Field label="Move to" htmlFor="mv-stage">
              <Select id="mv-stage" defaultValue="" onChange={(e) => e.target.value && move.mutate(e.target.value)}>
                <option value="">Choose a stage…</option>
                {stages.data?.filter((s) => s.active && s.kind === "active" && s.id !== app.stage.id).map((s) => <option key={s.id} value={s.id}>{s.label}</option>)}
              </Select>
            </Field>
            <Button variant="ghost" onClick={() => { const r = window.prompt("Reason for rejection (kept in the history)"); if (r) reject.mutate(r); }}>Reject</Button>
          </div>
        )}
        <section aria-label="Skills evidence">
          <h3 className="font-medium">Skills evidence</h3>
          {match.data && (
            <>
              <ul className="mt-1 space-y-1">{match.data.skills.map((s) => <li key={s.skill}><Badge tone={MATCH_TONE[s.status]}>{label(s.status)}</Badge> {s.skill}{s.evidence && <span className="block text-xs text-slate-500">“{s.evidence}”</span>}</li>)}</ul>
              <p className="mt-2 text-xs text-slate-500">{match.data.notice}</p>
            </>
          )}
        </section>
        <section aria-label="Offers">
          <h3 className="font-medium">Offers</h3>
          {offers.data?.map((o) => (
            <div key={o.id} className="mt-1 flex flex-wrap items-center gap-2">
              <span>v{o.version} {o.job_title}</span><Badge tone="gray">{label(o.status)}</Badge>
              {o.salary_visible && o.salary_amount && <span className="text-slate-500">{o.salary_currency} {o.salary_amount}</span>}
              {manage && o.status === "draft" && <Button variant="secondary" onClick={() => offerAction.mutate({ id: o.id, a: "submit" })}>Submit for approval</Button>}
              {can(Perm.RECRUITMENT_APPROVE) && o.status === "pending_approval" && <Button variant="secondary" onClick={() => offerAction.mutate({ id: o.id, a: "approve" })}>Approve</Button>}
              {manage && o.status === "approved" && <Button variant="secondary" onClick={() => offerAction.mutate({ id: o.id, a: "mark-sent" })}>Mark as sent</Button>}
              {manage && o.status === "sent" && <><Button variant="secondary" onClick={() => offerAction.mutate({ id: o.id, a: "accept" })}>Record acceptance</Button><Button variant="ghost" onClick={() => offerAction.mutate({ id: o.id, a: "decline" })}>Record decline</Button></>}
              {can(Perm.PREBOARDING_MANAGE) && o.status === "accepted" && !o.preboarding_record_id && <Button onClick={() => offerAction.mutate({ id: o.id, a: "handoff" })}>Hand over to pre-boarding</Button>}
              {o.preboarding_record_id && <Link className="text-brand-700 underline" to={`/preboarding/${o.preboarding_record_id}`}>Pre-boarding record</Link>}
            </div>
          ))}
          {manage && app.status === "active" && <Button className="mt-2" variant="secondary" onClick={() => { const t = window.prompt("Job title for the offer"); if (t) offer.mutate(t); }}>New offer</Button>}
          <p className="mt-1 text-xs text-slate-500">No e-signature provider is connected: "sent" and the candidate's answer are recorded by a recruiter.</p>
        </section>
        <section aria-label="History">
          <h3 className="font-medium">History</h3>
          <ul className="mt-1 text-xs text-slate-600">{history.data?.map((e, i) => <li key={i}>{formatDateTime(e.at)} — {e.to_stage} ({e.status}){e.reason && `: ${e.reason}`}</li>)}</ul>
        </section>
      </div>
    </Dialog>
  );
}

// --- Candidates --------------------------------------------------------------------------------------

function CandidateList() {
  const [page, setPage] = useState(1);
  const [q, setQ] = useState("");
  const list = useQuery({ queryKey: ["recruitment", "candidates", page, q], queryFn: () => recruitmentApi.candidates({ page, q }) });
  if (list.isLoading) return <LoadingState />;
  if (list.error || !list.data) return <ErrorState error={list.error} onRetry={() => list.refetch()} />;
  return (
    <Card title="Candidates">
      <Input aria-label="Search candidates" placeholder="Search by name or e-mail" className="mb-3 max-w-sm" value={q} onChange={(e) => (setQ(e.target.value), setPage(1))} />
      {!list.data.items.length ? <EmptyState title="No candidates yet" /> : (
        <ul className="divide-y divide-slate-100 text-sm">{list.data.items.map((c) => <li key={c.id} className="py-2"><Link className="font-medium text-brand-700 hover:underline" to={`/recruitment/candidates/${c.id}`}>{c.full_name}</Link> <span className="text-slate-500">{c.skills.slice(0, 5).join(", ")}</span></li>)}</ul>
      )}
      <Pagination page={page} pages={Math.ceil(list.data.total / list.data.page_size)} pageSize={list.data.page_size} total={list.data.total} onPageChange={setPage} />
    </Card>
  );
}

export function CandidatePage() {
  const { id = "" } = useParams();
  const { can } = useAuth();
  const qc = useQueryClient();
  const c = useQuery({ queryKey: ["recruitment", "candidate", id], queryFn: () => recruitmentApi.candidate(id) });
  const upload = useMutation({ mutationFn: (f: File) => recruitmentApi.uploadDocument(id, f), onSuccess: () => (qc.invalidateQueries({ queryKey: ["recruitment", "candidate", id] }), toast("Uploaded. It is scanned for malware before anyone can open or parse it.")), onError: (e) => toast(errorMessage(e, "Upload refused"), "error") });
  if (c.isLoading) return <LoadingState />;
  if (c.error || !c.data) return <ErrorState error={c.error} onRetry={() => c.refetch()} />;
  const cand = c.data;
  return (
    <>
      <PageHeader title={cand.full_name} description={cand.contact_visible ? [cand.email, cand.phone].filter(Boolean).join(" · ") || "No contact details" : "Contact details are visible to recruiters only"} />
      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="Profile">
          <dl className="grid grid-cols-2 gap-2 text-sm">
            <dt className="text-slate-500">Skills</dt><dd>{cand.skills.join(", ") || "—"}</dd>
            <dt className="text-slate-500">Experience (stated)</dt><dd>{cand.experience_years ? `${cand.experience_years} years` : "—"}</dd>
            <dt className="text-slate-500">Source</dt><dd>{cand.source}</dd>
            <dt className="text-slate-500">Consent</dt><dd>{cand.consent_at ? formatDate(cand.consent_at) : "Not recorded"}</dd>
          </dl>
        </Card>
        <Card title="Documents" actions={can(Perm.RECRUITMENT_MANAGE) && <label className="cursor-pointer text-sm text-brand-700 underline">Upload resume<input type="file" className="sr-only" accept=".pdf,.docx" onChange={(e) => e.target.files?.[0] && upload.mutate(e.target.files[0])} /></label>}>
          {!cand.documents?.length ? <p className="text-sm text-slate-500">No documents.</p> : (
            <ul className="space-y-3 text-sm">{cand.documents.map((d) => <DocumentRow key={d.id} candidateId={cand.id} doc={d} />)}</ul>
          )}
        </Card>
        {can(Perm.RECRUITMENT_NOTES) && <NotesCard candidateId={cand.id} />}
      </div>
    </>
  );
}

function DocumentRow({ candidateId, doc }: { candidateId: string; doc: NonNullable<import("@/api/phase10").Candidate["documents"]>[number] }) {
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const parsed = useQuery({ queryKey: ["recruitment", "parsed", doc.id], queryFn: () => recruitmentApi.parsed(candidateId, doc.id), enabled: open });
  const [chosen, setChosen] = useState<string[]>([]);
  const apply = useMutation({ mutationFn: () => recruitmentApi.applyParsed(candidateId, doc.id, { skills: chosen }), onSuccess: () => (qc.invalidateQueries({ queryKey: ["recruitment", "candidate", candidateId] }), toast("Selected skills added to the profile.")), onError: (e) => toast(errorMessage(e, "Could not apply"), "error") });
  const clean = ["clean", "not_required"].includes(doc.scan_status);
  return (
    <li className="rounded-lg border border-slate-200 p-2">
      <div className="flex flex-wrap items-center gap-2">
        <span>{doc.file_name ?? "Document"}</span>
        <Badge tone={clean ? "green" : doc.scan_status === "infected" ? "red" : "amber"}>{clean ? "Scanned clean" : label(doc.scan_status)}</Badge>
        <Badge tone="gray">Parse: {label(doc.parse_status)}</Badge>
        {clean && <a className="text-brand-700 underline" href={`/api/v1/recruitment/candidates/${candidateId}/documents/${doc.id}`}>Download</a>}
        {doc.parse_status === "parsed" && <Button variant="ghost" onClick={() => setOpen(!open)}>Review extraction</Button>}
      </div>
      {open && parsed.data?.result && (
        <div className="mt-2 space-y-2">
          <p className="text-xs text-slate-500">Text matches with their source excerpts — not verified facts. Choose what to add.</p>
          {parsed.data.result.skills.map((s) => (
            <label key={s.value} className="flex items-start gap-2"><input type="checkbox" checked={chosen.includes(s.value)} onChange={(e) => setChosen(e.target.checked ? [...chosen, s.value] : chosen.filter((x) => x !== s.value))} /><span><span className="font-medium">{s.value}</span><span className="block text-xs text-slate-500">“{s.excerpt}”</span></span></label>
          ))}
          <Button disabled={!chosen.length} loading={apply.isPending} onClick={() => apply.mutate()}>Add selected skills</Button>
        </div>
      )}
    </li>
  );
}

function NotesCard({ candidateId }: { candidateId: string }) {
  const qc = useQueryClient();
  const notes = useQuery({ queryKey: ["recruitment", "notes", candidateId], queryFn: () => recruitmentApi.notes(candidateId) });
  const [body, setBody] = useState("");
  const add = useMutation({ mutationFn: () => recruitmentApi.addNote(candidateId, body), onSuccess: (d) => (qc.setQueryData(["recruitment", "notes", candidateId], d), setBody("")), onError: (e) => toast(errorMessage(e, "Could not save the note"), "error") });
  return (
    <Card title="Private recruiter notes">
      <ul className="mb-3 space-y-2 text-sm">{notes.data?.map((n) => <li key={n.id}><span className="text-xs text-slate-400">{formatDateTime(n.created_at)}</span><p className="whitespace-pre-wrap">{n.body}</p></li>)}</ul>
      <form onSubmit={(e: FormEvent) => (e.preventDefault(), add.mutate())} className="flex gap-2"><Input aria-label="New note" value={body} onChange={(e) => setBody(e.target.value)} /><Button type="submit" disabled={!body.trim()}>Add</Button></form>
    </Card>
  );
}

// --- Interviews ---------------------------------------------------------------------------------------

function MyInterviews() {
  const list = useQuery({ queryKey: ["recruitment", "interviews", "mine"], queryFn: () => recruitmentApi.interviews({ mine: true }) });
  if (list.isLoading) return <LoadingState />;
  if (!list.data?.length) return <EmptyState title="No interviews" description="Interviews where you are on the panel appear here." />;
  return (
    <Card title="My interviews">
      <ul className="divide-y divide-slate-100 text-sm">{list.data.map((i) => <li key={i.id} className="py-2"><Link className="font-medium text-brand-700 hover:underline" to={`/recruitment/interviews/${i.id}`}>{i.title}</Link> <span className="text-slate-500">{formatDateTime(i.starts_at)} ({i.timezone})</span> <Badge tone="gray">{label(i.status)}</Badge></li>)}</ul>
    </Card>
  );
}

export function InterviewPage() {
  const { id = "" } = useParams();
  const { user } = useAuth();
  const qc = useQueryClient();
  const i = useQuery({ queryKey: ["recruitment", "interview", id], queryFn: () => recruitmentApi.interview(id) });
  const fb = useQuery({ queryKey: ["recruitment", "feedback", id], queryFn: () => recruitmentApi.feedback(id) });
  const mine = fb.data?.find((f) => f.interviewer_id === user?.id);
  const [ratings, setRatings] = useState<Record<string, { rating: number; evidence: string }>>({});
  const [form, setForm] = useState({ strengths: "", concerns: "", recommendation: "undecided" });
  const save = useMutation({
    mutationFn: (submit: boolean) => recruitmentApi.saveFeedback(id, { ratings: Object.entries(ratings).map(([criterion, r]) => ({ criterion, rating: r.rating, evidence: r.evidence || null })), ...form, submit }),
    onSuccess: (f) => (qc.invalidateQueries({ queryKey: ["recruitment", "feedback", id] }), toast(f.status === "submitted" ? "Feedback submitted." : "Draft saved.")),
    onError: (e) => toast(errorMessage(e, "Could not save the feedback"), "error"),
  });
  if (i.isLoading) return <LoadingState />;
  if (i.error || !i.data) return <ErrorState error={i.error} onRetry={() => i.refetch()} />;
  const iv = i.data;
  const onPanel = iv.panel.some((p) => p.user_id === user?.id);
  return (
    <>
      <PageHeader title={iv.title} description={`${formatDateTime(iv.starts_at)} · ${iv.timezone} · round ${iv.round}`} actions={<a className="text-sm text-brand-700 underline" href={`/api/v1/recruitment/interviews/${iv.id}/calendar.ics`}>Add to calendar (.ics)</a>} />
      <p className="mb-4 text-xs text-slate-500">No calendar provider is connected: invitations are not sent automatically.</p>
      <div className="grid gap-4 lg:grid-cols-2">
        {onPanel && (
          <Card title={mine?.status === "submitted" ? "Your feedback (submitted — changes keep a revision)" : "Your feedback"}>
            <div className="space-y-3 text-sm">
              {iv.competencies.map((c) => (
                <fieldset key={c} className="rounded border border-slate-200 p-2">
                  <legend className="px-1 font-medium">{c}</legend>
                  <Select aria-label={`Rating for ${c}`} value={ratings[c]?.rating ?? ""} onChange={(e) => setRatings({ ...ratings, [c]: { rating: Number(e.target.value), evidence: ratings[c]?.evidence ?? "" } })}>
                    <option value="">Rate 1–5…</option>{[1, 2, 3, 4, 5].map((n) => <option key={n} value={n}>{n}</option>)}
                  </Select>
                  <Input aria-label={`Evidence for ${c}`} className="mt-2" placeholder="What did you observe?" value={ratings[c]?.evidence ?? ""} onChange={(e) => setRatings({ ...ratings, [c]: { rating: ratings[c]?.rating ?? 3, evidence: e.target.value } })} />
                </fieldset>
              ))}
              <Field label="Strengths" htmlFor="fb-s"><Textarea id="fb-s" rows={2} value={form.strengths} onChange={(e) => setForm({ ...form, strengths: e.target.value })} /></Field>
              <Field label="Concerns" htmlFor="fb-c"><Textarea id="fb-c" rows={2} value={form.concerns} onChange={(e) => setForm({ ...form, concerns: e.target.value })} /></Field>
              <Field label="Recommendation" htmlFor="fb-r"><Select id="fb-r" value={form.recommendation} onChange={(e) => setForm({ ...form, recommendation: e.target.value })}>{["strong_yes", "yes", "undecided", "no", "strong_no"].map((r) => <option key={r} value={r}>{label(r)}</option>)}</Select></Field>
              <div className="flex gap-2"><Button variant="secondary" onClick={() => save.mutate(false)}>Save draft</Button><Button onClick={() => save.mutate(true)}>Submit</Button></div>
            </div>
          </Card>
        )}
        <Card title="Panel feedback">
          {!fb.data?.length ? <p className="text-sm text-slate-500">No feedback visible yet. Panelists see colleagues' feedback after submitting their own.</p> : (
            <ul className="space-y-3 text-sm">{fb.data.map((f) => <li key={f.id}><Badge tone="gray">{label(f.recommendation)}</Badge> {f.status === "draft" && <Badge tone="amber">Your draft</Badge>}<ul className="mt-1 text-xs text-slate-600">{f.ratings.map((r) => <li key={r.criterion}>{r.criterion}: {r.rating}/5 {r.evidence && `— ${r.evidence}`}</li>)}</ul></li>)}</ul>
          )}
        </Card>
      </div>
    </>
  );
}
