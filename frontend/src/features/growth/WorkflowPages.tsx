import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowDown, ArrowUp, CheckCircle2, Copy, Pause, Play, Plus, RotateCcw, Save, Send, Trash2, TriangleAlert } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { rolesApi, usersApi } from "@/api/endpoints";
import { workflowsApi } from "@/api/growth";
import { workflowExtrasApi } from "@/api/phase11";
import { DelegationCard, SlaTable } from "@/features/learning/LearningPages";
import { Pagination } from "@/components/Pagination";
import { ConfirmDialog, TabPanel, Tabs, TableSkeleton, toast } from "@/components/feedback";
import { Dialog } from "@/components/subscription";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select, Textarea } from "@/components/ui";
import { errorMessage, tableHeader } from "@/features/admin/components";
import { WorkflowInsights } from "@/features/growth/WorkflowInsights";
import { useRefOptions } from "@/features/growth/shared";
import { StatusPill } from "@/features/strength/shared";
import type {
  Condition,
  Definition,
  Execution,
  Party,
  Step,
  StepType,
  TriggerDef,
  TriggerField,
  WorkflowApproval,
  WorkflowCatalog,
  WorkflowDetail,
} from "@/types/growth";
import { formatDateTime } from "@/utils/format";

export const WORKFLOW_STATUS = {
  draft: { label: "Draft", tone: "gray" as const },
  active: { label: "Active", tone: "green" as const },
  paused: { label: "Paused", tone: "amber" as const },
  archived: { label: "Archived", tone: "gray" as const },
};
export const RUN_STATUS = {
  queued: { label: "Queued", tone: "amber" as const },
  running: { label: "Running", tone: "amber" as const },
  waiting_approval: { label: "Waiting for approval", tone: "indigo" as const },
  waiting_until: { label: "Waiting", tone: "indigo" as const },
  succeeded: { label: "Succeeded", tone: "green" as const },
  stopped: { label: "Stopped", tone: "gray" as const },
  failed: { label: "Failed", tone: "red" as const },
  paused: { label: "Paused", tone: "gray" as const },
  cancelled: { label: "Cancelled", tone: "gray" as const },
};
const PAUSABLE = ["queued", "waiting_until", "waiting_approval"];
const CANCELLABLE = [...PAUSABLE, "paused", "failed"];
const APPROVAL_STATUS = {
  pending: { label: "Pending", tone: "amber" as const },
  approved: { label: "Approved", tone: "green" as const },
  rejected: { label: "Rejected", tone: "red" as const },
  expired: { label: "Expired", tone: "gray" as const },
};
const PARTY_LABELS: Record<Party["kind"], string> = {
  employee: "The employee",
  manager: "Their manager",
  role: "Everyone with a role",
  user: "A specific user",
};

function useCatalog() {
  return useQuery({ queryKey: ["workflows", "catalog"], queryFn: workflowsApi.catalog, staleTime: 300_000 });
}

/** A plain-language line for a step (used in the editor list, versions and runs). */
export function describeStep(step: Step, catalog?: WorkflowCatalog): string {
  const label = catalog?.actions.find((a) => a.type === step.type)?.label ?? step.type;
  const who = (p: Party) => PARTY_LABELS[p.kind].toLowerCase();
  switch (step.type) {
    case "notify":
    case "email":
      return `${label} to ${who(step.recipient)}: “${step.title}”`;
    case "create_task":
      return `${label} for ${who(step.assignee)}: “${step.title}”, due in ${step.due_in_days} days`;
    case "approval":
      return `${label} from ${[step.approver, ...(step.additional_approvers ?? [])].map(who).join(", ")}${(step.additional_approvers?.length ?? 0) > 0 ? (step.mode === "any" ? " (first decision)" : " (all must approve)") : ""}${step.escalate_to ? `, escalates to ${who(step.escalate_to)}` : ""} (after ${step.timeout_days} days)`;
    case "wait":
      return `Wait ${step.days} days`;
    case "audit":
      return `${label}: “${step.note}”`;
    case "start_workflow":
      return label;
    case "branch":
      return `If ${step.conditions.length} condition${step.conditions.length === 1 ? "" : "s"} ${step.match === "any" ? "(any)" : "(all)"} hold; otherwise continue at step ${step.else_step + 1}`;
    case "goto":
      return `Continue at step ${step.step + 1}`;
    case "webhook":
      return `${label}: ${step.url}`;
    case "sms":
      return `${label} to ${who(step.recipient)}`;
  }
}

const KIND_STYLE: Partial<Record<Step["type"], string>> = {
  approval: "border-brand-500 bg-brand-50",
  branch: "border-amber-400 bg-amber-50",
  goto: "border-slate-300 bg-slate-50",
  wait: "border-slate-300 bg-slate-50",
};

/** Read-only picture of the workflow: trigger, conditions, then each step with where it goes next. */
export function FlowMap({ trigger, def, catalog }: { trigger?: TriggerDef; def: Definition; catalog?: WorkflowCatalog }) {
  const steps = def.steps;
  const next = (i: number) => (i + 1 < steps.length ? `step ${i + 2}` : "end");
  return (
    <Card title="Flow">
      <ol className="space-y-2 text-sm" aria-label="Workflow flow">
        <li className="rounded-lg border-2 border-brand-600 bg-white px-3 py-2">
          <p className="text-xs font-semibold tracking-wide text-brand-700 uppercase">Starts when</p>
          <p className="text-slate-900">{trigger?.label ?? "—"}</p>
          {def.conditions.length > 0 && (
            <p className="text-xs text-slate-600">Only if {def.conditions.length} condition{def.conditions.length === 1 ? "" : "s"} hold</p>
          )}
        </li>
        {steps.length === 0 && <li className="text-slate-500">No steps yet.</li>}
        {steps.map((step, i) => (
          <li key={i} className={`rounded-lg border px-3 py-2 ${KIND_STYLE[step.type] ?? "border-slate-200 bg-white"}`}>
            <p className="text-xs font-semibold text-slate-500">Step {i + 1}</p>
            <p className="text-slate-900">{describeStep(step, catalog)}</p>
            <p className="mt-1 text-xs text-slate-600">
              {step.type === "branch"
                ? `Conditions hold → ${next(i)} · otherwise → step ${step.else_step + 1}`
                : step.type === "goto"
                  ? `→ step ${step.step + 1}`
                  : step.type === "approval"
                    ? `Waits for a person's decision${step.escalate_to ? `; escalates after ${step.escalation_days ?? step.timeout_days} days` : ""} → ${next(i)}`
                    : `→ ${next(i)}`}
            </p>
          </li>
        ))}
      </ol>
      <p className="mt-3 text-xs text-slate-500">Approvals are always decided by people; the workflow never approves on anyone's behalf.</p>
    </Card>
  );
}

function newStep(type: StepType): Step {
  switch (type) {
    case "notify":
    case "email":
      return { type, recipient: { kind: "manager" }, title: "", body: "" };
    case "create_task":
      return { type, title: "", assignee: { kind: "manager" }, due_in_days: 3, employee_visible: false };
    case "approval":
      return { type, approver: { kind: "manager" }, title: "", timeout_days: 7 };
    case "wait":
      return { type, days: 1 };
    case "audit":
      return { type, note: "" };
    case "start_workflow":
      return { type, workflow_id: "" };
    case "branch":
      return { type, conditions: [], match: "all", else_step: 0 };
    case "goto":
      return { type, step: 0 };
    case "webhook":
      return { type, url: "" };
    case "sms":
      return { type, recipient: { kind: "manager" }, text: "" };
  }
}

// --- List -----------------------------------------------------------------------------------

export function WorkflowsPage() {
  const [tab, setTab] = useState("workflows");
  return (
    <>
      <PageHeader
        title="Workflow automation"
        description="React to real events (a new joiner, a submitted leave request…) with notifications, tasks and approvals. Workflows never change permissions, payroll or employment decisions."
      />
      <Tabs
        label="Workflow sections"
        active={tab}
        onChange={setTab}
        tabs={[{ id: "workflows", label: "Workflows" }, { id: "templates", label: "Templates" }, { id: "runs", label: "Run history" }, { id: "sla", label: "Approval SLA" }, { id: "insights", label: "Insights" }]}
      />
      <TabPanel id={tab}>{tab === "workflows" ? <WorkflowList /> : tab === "templates" ? <TemplateList /> : tab === "sla" ? <SlaTable /> : tab === "insights" ? <WorkflowInsights /> : <RunsTable />}</TabPanel>
    </>
  );
}

function WorkflowList() {
  const [page, setPage] = useState(1);
  const [status, setStatus] = useState("");
  const [creating, setCreating] = useState(false);
  const list = useQuery({ queryKey: ["workflows", "list", page, status], queryFn: () => workflowsApi.list(page, status || undefined) });
  return (
    <Card
      title="Workflows"
      className="overflow-hidden [&>div:last-child]:p-0"
      actions={
        <div className="flex gap-2">
          <Select aria-label="Filter by status" value={status} onChange={(e) => (setStatus(e.target.value), setPage(1))}>
            <option value="">All statuses</option>
            {Object.entries(WORKFLOW_STATUS).map(([v, s]) => <option key={v} value={v}>{s.label}</option>)}
          </Select>
          <Button onClick={() => setCreating(true)}><Plus className="size-4" aria-hidden="true" /> New workflow</Button>
        </div>
      }
    >
      {list.isLoading ? <TableSkeleton /> : list.error ? <ErrorState error={list.error} /> : !list.data?.items.length ? (
        <EmptyState title="No workflows yet" description="Create one to automate a routine step." />
      ) : (
        <>
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 text-sm">
              <thead className="bg-slate-50">
                <tr>
                  <th scope="col" className={tableHeader}>Name</th>
                  <th scope="col" className={tableHeader}>When</th>
                  <th scope="col" className={tableHeader}>Status</th>
                  <th scope="col" className={tableHeader}>Runs (30 days)</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 bg-white">
                {list.data.items.map((w) => (
                  <tr key={w.id}>
                    <td className="px-4 py-3">
                      <Link to={`/workflows/${w.id}`} className="font-medium text-brand-700 hover:underline">{w.name}</Link>
                      {w.current_version && <p className="text-xs text-slate-500">Version {w.current_version}{w.draft_changed && " · unpublished changes"}</p>}
                    </td>
                    <td className="px-4 py-3">{w.trigger_label}</td>
                    <td className="px-4 py-3"><StatusPill status={w.status} map={WORKFLOW_STATUS} /></td>
                    <td className="px-4 py-3 tabular-nums">{w.runs_last_30_days}{w.failed_last_30_days > 0 && <span className="ml-2 text-xs text-danger">{w.failed_last_30_days} failed</span>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pagination page={page} pages={list.data.pages} total={list.data.total} pageSize={25} onPageChange={setPage} />
        </>
      )}
      {creating && <CreateWorkflowDialog onClose={() => setCreating(false)} />}
    </Card>
  );
}

const TEMPLATE_REASONS: Record<string, string> = {
  not_in_plan: "Needs a module that is not in your plan",
  not_implemented: "Needs a module that is not available yet",
};

function TemplateList() {
  const navigate = useNavigate();
  const templates = useQuery({ queryKey: ["workflows", "templates"], queryFn: workflowExtrasApi.templates });
  const create = useMutation({
    mutationFn: (key: string) => workflowExtrasApi.fromTemplate(key),
    onSuccess: (w) => (toast("Draft created. Review, validate and publish it."), navigate(`/workflows/${w.id}`)),
    onError: (e) => toast(errorMessage(e, "Could not create the draft"), "error"),
  });
  if (templates.isLoading) return <TableSkeleton />;
  if (templates.error || !templates.data) return <ErrorState error={templates.error} />;
  return (
    <div className="grid gap-4 md:grid-cols-2">
      {templates.data.map((t) => (
        <Card key={t.key} title={t.name}>
          <p className="text-sm text-slate-600">{t.description}</p>
          <p className="mt-2 text-xs text-slate-500">When: {t.trigger_label}</p>
          {t.note && <p className="mt-1 text-xs text-slate-500">{t.note}</p>}
          <div className="mt-3">
            {t.available ? (
              <Button variant="secondary" loading={create.isPending && create.variables === t.key} onClick={() => create.mutate(t.key)}>
                <Copy className="size-4" aria-hidden="true" /> Create draft
              </Button>
            ) : (
              <Badge>{TEMPLATE_REASONS[t.reason ?? ""] ?? "Not available"}</Badge>
            )}
          </div>
        </Card>
      ))}
    </div>
  );
}

function CreateWorkflowDialog({ onClose }: { onClose: () => void }) {
  const navigate = useNavigate();
  const catalog = useCatalog();
  const [name, setName] = useState("");
  const [trigger, setTrigger] = useState("");
  const create = useMutation({
    mutationFn: () => workflowsApi.create({ name: name.trim(), trigger, definition: { conditions: [], steps: [] } }),
    onSuccess: (w) => navigate(`/workflows/${w.id}`),
    onError: (e) => toast(errorMessage(e, "The workflow could not be created"), "error"),
  });
  const t = catalog.data?.triggers.find((x) => x.key === trigger);
  return (
    <Dialog title="New workflow" onClose={onClose}>
      <form className="space-y-4" onSubmit={(e) => (e.preventDefault(), create.mutate())}>
        <Field label="Name" htmlFor="wf-name" required><Input id="wf-name" value={name} maxLength={120} onChange={(e) => setName(e.target.value)} /></Field>
        <Field label="When this happens" htmlFor="wf-trigger" required hint={t?.description}>
          <Select id="wf-trigger" value={trigger} onChange={(e) => setTrigger(e.target.value)}>
            <option value="">Choose a trigger…</option>
            {catalog.data?.triggers.map((x) => <option key={x.key} value={x.key}>{x.label}</option>)}
          </Select>
        </Field>
        <div className="flex justify-end gap-3">
          <Button variant="secondary" onClick={onClose}>Cancel</Button>
          <Button type="submit" disabled={name.trim().length < 3 || !trigger} loading={create.isPending}>Create draft</Button>
        </div>
      </form>
    </Dialog>
  );
}

// --- Editor ---------------------------------------------------------------------------------

export function WorkflowEditorPage() {
  const { id = "" } = useParams();
  const qc = useQueryClient();
  const catalog = useCatalog();
  const wf = useQuery({ queryKey: ["workflows", id], queryFn: () => workflowsApi.get(id) });
  const [tab, setTab] = useState("editor");
  if (wf.isLoading || catalog.isLoading) return <LoadingState />;
  if (wf.error) return <ErrorState error={wf.error} />;
  if (catalog.error) return <ErrorState error={catalog.error} />;
  const w = wf.data!;
  const refresh = (d: WorkflowDetail) => qc.setQueryData(["workflows", id], d);
  return (
    <>
      <PageHeader
        title={w.name}
        description={<span className="flex flex-wrap items-center gap-2"><StatusPill status={w.status} map={WORKFLOW_STATUS} /> {w.trigger_label}{w.current_version && ` · running version ${w.current_version}`}</span>}
        actions={<LifecycleActions w={w} onChange={refresh} />}
      />
      <Tabs
        label="Workflow sections"
        active={tab}
        onChange={setTab}
        tabs={[{ id: "editor", label: "Editor" }, { id: "versions", label: "Versions", count: w.versions.length }, { id: "runs", label: "Runs" }]}
      />
      <TabPanel id={tab}>
        {tab === "editor" && <Editor key={w.updated_at} w={w} catalog={catalog.data!} onSaved={refresh} />}
        {tab === "versions" && <Versions w={w} catalog={catalog.data!} />}
        {tab === "runs" && <RunsTable workflowId={w.id} />}
      </TabPanel>
    </>
  );
}

function LifecycleActions({ w, onChange }: { w: WorkflowDetail; onChange: (d: WorkflowDetail) => void }) {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [confirm, setConfirm] = useState<"publish" | "archive" | "pause" | null>(null);
  const done = (msg: string) => (d: WorkflowDetail) => {
    onChange(d);
    setConfirm(null);
    qc.invalidateQueries({ queryKey: ["workflows", "list"] });
    toast(msg);
  };
  const fail = (e: unknown) => (setConfirm(null), toast(errorMessage(e, "That did not work"), "error"));
  const publish = useMutation({ mutationFn: () => workflowsApi.publish(w.id), onSuccess: done("Published. New events use this version."), onError: fail });
  const status = useMutation({
    mutationFn: (a: "pause" | "resume" | "archive") => workflowsApi.setStatus(w.id, a),
    onSuccess: (d) => done(`Workflow ${d.status === "active" ? "resumed" : d.status}.`)(d),
    onError: fail,
  });
  const clone = useMutation({ mutationFn: () => workflowsApi.clone(w.id), onSuccess: (d) => navigate(`/workflows/${d.id}`), onError: fail });
  if (w.status === "archived") return <Button variant="secondary" onClick={() => clone.mutate()} loading={clone.isPending}><Copy className="size-4" aria-hidden="true" /> Clone</Button>;
  return (
    <div className="flex flex-wrap gap-2">
      <Button variant="secondary" onClick={() => clone.mutate()} loading={clone.isPending}><Copy className="size-4" aria-hidden="true" /> Clone</Button>
      {w.status === "active" && <Button variant="secondary" onClick={() => setConfirm("pause")}><Pause className="size-4" aria-hidden="true" /> Pause</Button>}
      {w.status === "paused" && w.current_version && <Button variant="secondary" loading={status.isPending} onClick={() => status.mutate("resume")}><Play className="size-4" aria-hidden="true" /> Resume</Button>}
      <Button variant="secondary" onClick={() => setConfirm("archive")}>Archive</Button>
      {(w.draft_changed || !w.current_version) && <Button onClick={() => setConfirm("publish")}><Send className="size-4" aria-hidden="true" /> Publish</Button>}
      {confirm === "publish" && (
        <ConfirmDialog title="Publish this workflow?" confirmLabel="Publish" tone="primary" busy={publish.isPending} onConfirm={() => publish.mutate()} onCancel={() => setConfirm(null)}>
          The saved draft is checked and becomes version {(w.versions[0]?.version ?? 0) + 1}. Events from now on run that version; runs already started keep the version they started with.
        </ConfirmDialog>
      )}
      {confirm === "pause" && (
        <ConfirmDialog title="Pause this workflow?" confirmLabel="Pause" tone="primary" busy={status.isPending} onConfirm={() => status.mutate("pause")} onCancel={() => setConfirm(null)}>
          New events will not start runs while it is paused. Runs already in progress continue.
        </ConfirmDialog>
      )}
      {confirm === "archive" && (
        <ConfirmDialog title="Archive this workflow?" confirmLabel="Archive" busy={status.isPending} onConfirm={() => status.mutate("archive")} onCancel={() => setConfirm(null)}>
          It stops reacting to events and can no longer be edited. Its history is kept; you can clone it later.
        </ConfirmDialog>
      )}
    </div>
  );
}

function Editor({ w, catalog, onSaved }: { w: WorkflowDetail; catalog: WorkflowCatalog; onSaved: (d: WorkflowDetail) => void }) {
  const trigger = catalog.triggers.find((t) => t.key === w.trigger);
  const [name, setName] = useState(w.name);
  const [description, setDescription] = useState(w.description ?? "");
  const [def, setDef] = useState<Definition>(w.draft);
  const [dirty, setDirty] = useState(false);
  const readOnly = w.status === "archived";
  const edit = (d: Definition) => (setDef(d), setDirty(true));
  const save = useMutation({
    mutationFn: () => workflowsApi.update(w.id, { name: name.trim(), description: description || null, definition: def }),
    onSuccess: (d) => (setDirty(false), onSaved(d), toast("Draft saved. Publish to use it.")),
    onError: (e) => toast(errorMessage(e, "The draft could not be saved"), "error"),
  });
  const validate = useMutation({ mutationFn: () => workflowsApi.validate(w.id), onError: (e) => toast(errorMessage(e, "Validation failed"), "error") });
  useEffect(() => validate.reset(), [w.updated_at]); // eslint-disable-line react-hooks/exhaustive-deps -- reset only when a new draft is loaded
  if (!trigger) return <Alert>This trigger is no longer available.</Alert>;
  return (
    <div className="grid gap-6 lg:grid-cols-3">
      <div className="space-y-6 lg:col-span-2">
        {readOnly && <Alert tone="green">This workflow is archived and read-only.</Alert>}
        <Card title="Details">
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Name" htmlFor="wf-edit-name"><Input id="wf-edit-name" value={name} disabled={readOnly} maxLength={120} onChange={(e) => (setName(e.target.value), setDirty(true))} /></Field>
            <Field label="Trigger" htmlFor="wf-edit-trigger" hint={trigger.description}><Input id="wf-edit-trigger" value={trigger.label} disabled /></Field>
            <Field label="Description" htmlFor="wf-edit-desc" className="sm:col-span-2"><Textarea id="wf-edit-desc" rows={2} value={description} disabled={readOnly} maxLength={1000} onChange={(e) => (setDescription(e.target.value), setDirty(true))} /></Field>
          </div>
        </Card>
        <ConditionsEditor trigger={trigger} catalog={catalog} conditions={def.conditions} readOnly={readOnly} onChange={(c) => edit({ ...def, conditions: c })} />
        <StepsEditor workflowId={w.id} catalog={catalog} steps={def.steps} readOnly={readOnly} trigger={trigger} secretSet={!!w.webhook_secret_set} onChange={(s) => edit({ ...def, steps: s })} />
        <FlowMap trigger={trigger} def={def} catalog={catalog} />
      </div>
      <div className="space-y-6">
        <Card title="Check and save">
          <div className="space-y-3">
            {!readOnly && <Button className="w-full" disabled={!dirty || name.trim().length < 3} loading={save.isPending} onClick={() => save.mutate()}><Save className="size-4" aria-hidden="true" /> Save draft</Button>}
            <Button variant="secondary" className="w-full" disabled={dirty} loading={validate.isPending} onClick={() => validate.mutate()}><CheckCircle2 className="size-4" aria-hidden="true" /> Validate saved draft</Button>
            {dirty && <p className="text-xs text-slate-500">Save the draft before validating or publishing.</p>}
            {validate.data && <ValidationPanel result={validate.data} />}
          </div>
        </Card>
        <Card title="Limits">
          <ul className="space-y-1 text-sm text-slate-600">
            <li>Up to {catalog.limits.max_conditions} conditions and {catalog.limits.max_steps} steps.</li>
            <li>Workflows can start each other at most {catalog.limits.max_depth} levels deep.</li>
            <li>Failed steps are retried with increasing delays, then the run is marked failed and you are notified.</li>
          </ul>
        </Card>
      </div>
    </div>
  );
}

function ValidationPanel({ result }: { result: { valid: boolean; issues: { path: string; message: string; severity: string }[]; preview: string[] } }) {
  return (
    <div className="space-y-3 text-sm" aria-live="polite">
      {result.valid ? <Alert tone="green">Ready to publish.</Alert> : <Alert>Fix the errors before publishing.</Alert>}
      {result.issues.length > 0 && (
        <ul className="space-y-1">
          {result.issues.map((i, n) => (
            <li key={n} className="flex gap-2">
              <TriangleAlert className={i.severity === "error" ? "mt-0.5 size-4 shrink-0 text-danger" : "mt-0.5 size-4 shrink-0 text-warning"} aria-hidden="true" />
              <span><span className="font-medium">{i.severity === "error" ? "Error" : "Warning"}</span> ({i.path}): {i.message}</span>
            </li>
          ))}
        </ul>
      )}
      {result.preview.length > 0 && (
        <div>
          <p className="font-medium text-slate-700">What it will do</p>
          <ol className="mt-1 list-inside space-y-0.5 text-slate-600">{result.preview.map((p, n) => <li key={n}>{p}</li>)}</ol>
        </div>
      )}
    </div>
  );
}

function ConditionValue({ field, condition, onChange, id, disabled }: { field: TriggerField; condition: Condition; onChange: (v: unknown) => void; id: string; disabled: boolean }) {
  const options = useRefOptions(field.ref);
  if (condition.op === "present" || condition.op === "absent") return null;
  const choices: [string, string][] = field.type === "enum" ? field.values.map((v) => [v, v.replaceAll("_", " ")]) : options;
  if (field.type === "enum" || field.type === "ref") {
    if (condition.op === "in") {
      const current = Array.isArray(condition.value) ? (condition.value as string[]) : [];
      return (
        <Select id={id} multiple disabled={disabled} className="min-h-20" value={current} onChange={(e) => onChange(Array.from(e.target.selectedOptions).map((o) => o.value))}>
          {choices.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
        </Select>
      );
    }
    return (
      <Select id={id} disabled={disabled} value={(condition.value as string) ?? ""} onChange={(e) => onChange(e.target.value)}>
        <option value="">Choose…</option>
        {choices.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
      </Select>
    );
  }
  if (field.type === "number") return <Input id={id} type="number" disabled={disabled} value={(condition.value as number | undefined) ?? ""} onChange={(e) => onChange(e.target.value === "" ? null : Number(e.target.value))} />;
  if (field.type === "date") return <Input id={id} type="date" disabled={disabled} value={(condition.value as string) ?? ""} onChange={(e) => onChange(e.target.value)} />;
  return <Input id={id} disabled={disabled} maxLength={200} value={(condition.value as string) ?? ""} onChange={(e) => onChange(e.target.value)} />;
}

function ConditionsEditor({ trigger, catalog, conditions, readOnly, onChange, title = "Only when (optional)", idPrefix = "c" }: { trigger: TriggerDef; catalog: WorkflowCatalog; conditions: Condition[]; readOnly: boolean; onChange: (c: Condition[]) => void; title?: string; idPrefix?: string }) {
  const set = (i: number, c: Condition) => onChange(conditions.map((x, n) => (n === i ? c : x)));
  return (
    <Card
      title={title}
      actions={!readOnly && trigger.fields.length > 0 && conditions.length < catalog.limits.max_conditions && (
        <Button variant="secondary" onClick={() => onChange([...conditions, { field: trigger.fields[0].name, op: trigger.fields[0].operators[0], value: null }])}><Plus className="size-4" aria-hidden="true" /> Add condition</Button>
      )}
    >
      {!conditions.length ? <p className="text-sm text-slate-500">Runs for every “{trigger.label}” event. All conditions must match.</p> : (
        <ul className="space-y-3">
          {conditions.map((c, i) => {
            const field = trigger.fields.find((f) => f.name === c.field) ?? trigger.fields[0];
            return (
              <li key={i} className="grid gap-2 sm:grid-cols-[1fr_10rem_1fr_auto] sm:items-end">
                <Field label="Field" htmlFor={`${idPrefix}-f-${i}`}>
                  <Select id={`${idPrefix}-f-${i}`} disabled={readOnly} value={c.field} onChange={(e) => { const f = trigger.fields.find((x) => x.name === e.target.value)!; set(i, { field: f.name, op: f.operators[0], value: null }); }}>
                    {trigger.fields.map((f) => <option key={f.name} value={f.name}>{f.label}</option>)}
                  </Select>
                </Field>
                <Field label="Operator" htmlFor={`${idPrefix}-o-${i}`}>
                  <Select id={`${idPrefix}-o-${i}`} disabled={readOnly} value={c.op} onChange={(e) => set(i, { ...c, op: e.target.value, value: null })}>
                    {field.operators.map((o) => <option key={o} value={o}>{catalog.operators[o] ?? o}</option>)}
                  </Select>
                </Field>
                <Field label="Value" htmlFor={`${idPrefix}-v-${i}`}>
                  <ConditionValue id={`${idPrefix}-v-${i}`} field={field} condition={c} disabled={readOnly} onChange={(v) => set(i, { ...c, value: v })} />
                </Field>
                {!readOnly && <Button variant="ghost" aria-label={`Remove condition ${i + 1}`} onClick={() => onChange(conditions.filter((_, n) => n !== i))}><Trash2 className="size-4" aria-hidden="true" /></Button>}
              </li>
            );
          })}
        </ul>
      )}
    </Card>
  );
}

function PartyPicker({ party, onChange, id, allowEmployee, disabled }: { party: Party; onChange: (p: Party) => void; id: string; allowEmployee: boolean; disabled: boolean }) {
  const roles = useQuery({ queryKey: ["roles", "list"], queryFn: rolesApi.list, enabled: party.kind === "role" });
  const users = useQuery({ queryKey: ["users", "active-picker"], queryFn: () => usersApi.list({ status: "active", page_size: 100 }), enabled: party.kind === "user" });
  return (
    <div className="grid gap-2 sm:grid-cols-2">
      <Select id={id} aria-label="Who" disabled={disabled} value={party.kind} onChange={(e) => onChange({ kind: e.target.value as Party["kind"] })}>
        {(Object.keys(PARTY_LABELS) as Party["kind"][]).filter((k) => allowEmployee || k !== "employee").map((k) => <option key={k} value={k}>{PARTY_LABELS[k]}</option>)}
      </Select>
      {party.kind === "role" && (
        <Select aria-label="Role" disabled={disabled} value={party.role_id ?? ""} onChange={(e) => onChange({ kind: "role", role_id: Number(e.target.value) || null })}>
          <option value="">Choose a role…</option>
          {roles.data?.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
        </Select>
      )}
      {party.kind === "user" && (
        <Select aria-label="User" disabled={disabled} value={party.user_id ?? ""} onChange={(e) => onChange({ kind: "user", user_id: e.target.value || null })}>
          <option value="">Choose a user…</option>
          {users.data?.items.map((u) => <option key={u.id} value={u.id}>{u.full_name || u.email}</option>)}
        </Select>
      )}
    </div>
  );
}

/** Later steps (or the end) a forward jump may go to; shown 1-based. */
function JumpTarget({ id, index, total, value, disabled, onChange, label }: { id: string; index: number; total: number; value: number; disabled: boolean; onChange: (n: number) => void; label: string }) {
  const options = Array.from({ length: total - index }, (_, k) => index + 1 + k);
  return (
    <Field label={label} htmlFor={id} hint="Only later steps: a workflow can never loop.">
      <Select id={id} disabled={disabled} value={value > index ? value : ""} onChange={(e) => onChange(Number(e.target.value))}>
        <option value="">Choose…</option>
        {options.map((n) => <option key={n} value={n}>{n === total ? "The end (finish)" : `Step ${n + 1}`}</option>)}
      </Select>
    </Field>
  );
}

function WebhookSecret({ workflowId, isSet, disabled }: { workflowId: string; isSet: boolean; disabled: boolean }) {
  const qc = useQueryClient();
  const [shown, setShown] = useState<string | null>(null);
  const rotate = useMutation({
    mutationFn: () => workflowsApi.rotateWebhookSecret(workflowId),
    onSuccess: (r) => (setShown(r.secret), qc.invalidateQueries({ queryKey: ["workflows"] })),
    onError: (e) => toast(errorMessage(e, "Could not create the secret"), "error"),
  });
  return (
    <div className="space-y-2 text-sm">
      <p className="text-slate-600">Each request carries <span className="font-mono">X-CHCRM-Signature: v1=HMAC-SHA256(secret, timestamp + "." + body)</span> and a delivery ID for de-duplication. The payload has IDs only, no names.</p>
      {shown ? (
        <Field label="Signing secret (shown once; store it in the receiving system)" htmlFor={`whsec-${workflowId}`}><Input id={`whsec-${workflowId}`} readOnly value={shown} /></Field>
      ) : (
        <Button variant="secondary" disabled={disabled} loading={rotate.isPending} onClick={() => rotate.mutate()}>{isSet ? "Replace signing secret" : "Generate signing secret"}</Button>
      )}
    </div>
  );
}

function StepFields({ step, index, total, onChange, workflowId, disabled, trigger, catalog, secretSet }: { step: Step; index: number; total: number; onChange: (s: Step) => void; workflowId: string; disabled: boolean; trigger?: TriggerDef; catalog: WorkflowCatalog; secretSet: boolean }) {
  const others = useQuery({ queryKey: ["workflows", "list", "targets"], queryFn: () => workflowsApi.list(1), enabled: step.type === "start_workflow" });
  const p = `s-${index}`;
  switch (step.type) {
    case "notify":
    case "email":
      return (
        <div className="grid gap-3">
          <Field label="Recipient" htmlFor={`${p}-who`}><PartyPicker id={`${p}-who`} party={step.recipient} allowEmployee disabled={disabled} onChange={(r) => onChange({ ...step, recipient: r })} /></Field>
          <Field label="Title" htmlFor={`${p}-title`} hint="Use {employee} for the employee's name."><Input id={`${p}-title`} disabled={disabled} maxLength={150} value={step.title} onChange={(e) => onChange({ ...step, title: e.target.value })} /></Field>
          <Field label="Message (optional)" htmlFor={`${p}-body`}><Textarea id={`${p}-body`} disabled={disabled} rows={2} maxLength={1000} value={step.body ?? ""} onChange={(e) => onChange({ ...step, body: e.target.value })} /></Field>
        </div>
      );
    case "create_task":
      return (
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Task title" htmlFor={`${p}-title`} className="sm:col-span-2"><Input id={`${p}-title`} disabled={disabled} maxLength={200} value={step.title} onChange={(e) => onChange({ ...step, title: e.target.value })} /></Field>
          <Field label="Assignee" htmlFor={`${p}-who`} className="sm:col-span-2"><PartyPicker id={`${p}-who`} party={step.assignee} allowEmployee disabled={disabled} onChange={(a) => onChange({ ...step, assignee: a })} /></Field>
          <Field label="Due in (days)" htmlFor={`${p}-due`}><Input id={`${p}-due`} type="number" min={0} max={365} disabled={disabled} value={step.due_in_days} onChange={(e) => onChange({ ...step, due_in_days: Number(e.target.value) })} /></Field>
          <label className="flex items-center gap-2 self-end text-sm"><input type="checkbox" disabled={disabled} checked={!!step.employee_visible} onChange={(e) => onChange({ ...step, employee_visible: e.target.checked })} /> Visible to the employee</label>
        </div>
      );
    case "approval":
      return (
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Approver" htmlFor={`${p}-who`} className="sm:col-span-2" hint="The employee the workflow is about can never approve it."><PartyPicker id={`${p}-who`} party={step.approver} allowEmployee={false} disabled={disabled} onChange={(a) => onChange({ ...step, approver: a })} /></Field>
          <Field label="What to approve" htmlFor={`${p}-title`} className="sm:col-span-2"><Input id={`${p}-title`} disabled={disabled} maxLength={200} value={step.title} onChange={(e) => onChange({ ...step, title: e.target.value })} /></Field>
          <Field label="Instructions (optional)" htmlFor={`${p}-ins`} className="sm:col-span-2"><Textarea id={`${p}-ins`} disabled={disabled} rows={2} maxLength={1000} value={step.instructions ?? ""} onChange={(e) => onChange({ ...step, instructions: e.target.value })} /></Field>
          <Field label="Expires after (days)" htmlFor={`${p}-to`} hint="Rejection or expiry stops the run."><Input id={`${p}-to`} type="number" min={1} max={60} disabled={disabled} value={step.timeout_days} onChange={(e) => onChange({ ...step, timeout_days: Number(e.target.value) })} /></Field>
          <fieldset className="sm:col-span-2 space-y-2">
            <legend className="text-sm font-medium text-slate-700">Parallel approvers (optional)</legend>
            {(step.additional_approvers ?? []).map((a, i) => (
              <div key={i} className="flex items-start gap-2">
                <div className="flex-1"><PartyPicker id={`${p}-par-${i}`} party={a} allowEmployee={false} disabled={disabled} onChange={(n) => onChange({ ...step, additional_approvers: (step.additional_approvers ?? []).map((x, j) => (j === i ? n : x)) })} /></div>
                <Button variant="ghost" disabled={disabled} aria-label={`Remove parallel approver ${i + 1}`} onClick={() => onChange({ ...step, additional_approvers: (step.additional_approvers ?? []).filter((_, j) => j !== i) })}><Trash2 className="size-4" aria-hidden="true" /></Button>
              </div>
            ))}
            {(step.additional_approvers?.length ?? 0) < 4 && (
              <Button variant="secondary" disabled={disabled} onClick={() => onChange({ ...step, additional_approvers: [...(step.additional_approvers ?? []), { kind: "manager" }] })}><Plus className="size-4" aria-hidden="true" /> Add parallel approver</Button>
            )}
            {(step.additional_approvers?.length ?? 0) > 0 && (
              <Select aria-label="How parallel approvers decide" disabled={disabled} value={step.mode ?? "all"} onChange={(e) => onChange({ ...step, mode: e.target.value as "all" | "any" })}>
                <option value="all">All must approve (one rejection stops the run)</option>
                <option value="any">The first decision settles it</option>
              </Select>
            )}
          </fieldset>
          <fieldset className="sm:col-span-2 space-y-2">
            <legend className="text-sm font-medium text-slate-700">Escalation (optional)</legend>
            <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" disabled={disabled} checked={!!step.escalate_to} onChange={(e) => onChange({ ...step, escalate_to: e.target.checked ? { kind: "manager" } : null })} />
              If nobody decides in time, hand it to someone else once
            </label>
            {step.escalate_to && (
              <div className="grid gap-2 sm:grid-cols-2">
                <PartyPicker id={`${p}-esc`} party={step.escalate_to} allowEmployee={false} disabled={disabled} onChange={(n) => onChange({ ...step, escalate_to: n })} />
                <Field label="Extra days to decide" htmlFor={`${p}-escd`}><Input id={`${p}-escd`} type="number" min={1} max={30} disabled={disabled} value={step.escalation_days ?? 3} onChange={(e) => onChange({ ...step, escalation_days: Number(e.target.value) })} /></Field>
              </div>
            )}
          </fieldset>
        </div>
      );
    case "wait":
      return <Field label="Days" htmlFor={`${p}-days`}><Input id={`${p}-days`} type="number" min={1} max={90} disabled={disabled} value={step.days} onChange={(e) => onChange({ ...step, days: Number(e.target.value) })} /></Field>;
    case "audit":
      return <Field label="Note" htmlFor={`${p}-note`}><Input id={`${p}-note`} disabled={disabled} maxLength={300} value={step.note} onChange={(e) => onChange({ ...step, note: e.target.value })} /></Field>;
    case "start_workflow":
      return (
        <Field label="Workflow to start" htmlFor={`${p}-wf`} hint="Only workflows whose trigger is “Started by another workflow”.">
          <Select id={`${p}-wf`} disabled={disabled} value={step.workflow_id} onChange={(e) => onChange({ ...step, workflow_id: e.target.value })}>
            <option value="">Choose…</option>
            {others.data?.items.filter((o) => o.id !== workflowId && o.trigger === "workflow.started").map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
          </Select>
        </Field>
      );
    case "branch":
      return (
        <div className="grid gap-3">
          {trigger ? (
            <ConditionsEditor trigger={trigger} catalog={catalog} conditions={step.conditions} readOnly={disabled} idPrefix={`${p}-c`} title="If" onChange={(c) => onChange({ ...step, conditions: c })} />
          ) : (
            <p className="text-sm text-slate-500">Choose a trigger first.</p>
          )}
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Match" htmlFor={`${p}-match`}>
              <Select id={`${p}-match`} disabled={disabled} value={step.match} onChange={(e) => onChange({ ...step, match: e.target.value as "all" | "any" })}>
                <option value="all">All conditions</option>
                <option value="any">Any condition</option>
              </Select>
            </Field>
            <JumpTarget id={`${p}-else`} label="Otherwise continue at" index={index} total={total} value={step.else_step} disabled={disabled} onChange={(n) => onChange({ ...step, else_step: n })} />
          </div>
        </div>
      );
    case "goto":
      return <JumpTarget id={`${p}-goto`} label="Continue at" index={index} total={total} value={step.step} disabled={disabled} onChange={(n) => onChange({ ...step, step: n })} />;
    case "webhook":
      return (
        <div className="grid gap-3">
          <Field label="Endpoint URL" htmlFor={`${p}-url`} hint="https only; private and internal addresses are refused."><Input id={`${p}-url`} type="url" disabled={disabled} maxLength={500} value={step.url} onChange={(e) => onChange({ ...step, url: e.target.value })} /></Field>
          <WebhookSecret workflowId={workflowId} isSet={secretSet} disabled={disabled} />
        </div>
      );
    case "sms":
      return (
        <div className="grid gap-3">
          <Field label="Recipient" htmlFor={`${p}-who`} hint="Only people with a verified mobile number receive it."><PartyPicker id={`${p}-who`} party={step.recipient} allowEmployee disabled={disabled} onChange={(r) => onChange({ ...step, recipient: r })} /></Field>
          <Field label="Text (up to 160 characters)" htmlFor={`${p}-text`} hint="Use {employee} for the employee's name. Keep sensitive details out of text messages."><Input id={`${p}-text`} disabled={disabled} maxLength={160} value={step.text} onChange={(e) => onChange({ ...step, text: e.target.value })} /></Field>
        </div>
      );
  }
}

function StepsEditor({ workflowId, catalog, steps, readOnly, onChange, trigger, secretSet }: { workflowId: string; catalog: WorkflowCatalog; steps: Step[]; readOnly: boolean; onChange: (s: Step[]) => void; trigger?: TriggerDef; secretSet: boolean }) {
  const [adding, setAdding] = useState<StepType>("notify");
  const move = (i: number, d: -1 | 1) => {
    const next = [...steps];
    [next[i], next[i + d]] = [next[i + d], next[i]];
    onChange(next);
  };
  return (
    <Card title="Then do these steps, in order">
      {!steps.length && <p className="mb-4 text-sm text-slate-500">No steps yet.</p>}
      <ol className="space-y-4">
        {steps.map((s, i) => (
          <li key={i} className="rounded-lg border border-slate-200 p-4">
            <div className="mb-3 flex items-center justify-between gap-2">
              <p className="text-sm font-medium"><span className="text-slate-500">Step {i + 1}.</span> {catalog.actions.find((a) => a.type === s.type)?.label}</p>
              {!readOnly && (
                <div className="flex gap-1">
                  <Button variant="ghost" aria-label={`Move step ${i + 1} up`} disabled={i === 0} onClick={() => move(i, -1)}><ArrowUp className="size-4" aria-hidden="true" /></Button>
                  <Button variant="ghost" aria-label={`Move step ${i + 1} down`} disabled={i === steps.length - 1} onClick={() => move(i, 1)}><ArrowDown className="size-4" aria-hidden="true" /></Button>
                  <Button variant="ghost" aria-label={`Remove step ${i + 1}`} onClick={() => onChange(steps.filter((_, n) => n !== i))}><Trash2 className="size-4" aria-hidden="true" /></Button>
                </div>
              )}
            </div>
            <StepFields step={s} index={i} total={steps.length} workflowId={workflowId} disabled={readOnly} trigger={trigger} catalog={catalog} secretSet={secretSet} onChange={(n) => onChange(steps.map((x, k) => (k === i ? n : x)))} />
          </li>
        ))}
      </ol>
      {!readOnly && steps.length < catalog.limits.max_steps && (
        <div className="mt-4 flex flex-wrap items-end gap-2">
          <Field label="Add a step" htmlFor="wf-add-step">
            <Select id="wf-add-step" value={adding} onChange={(e) => setAdding(e.target.value as StepType)}>
              {catalog.actions.map((a) => <option key={a.type} value={a.type}>{a.label}</option>)}
            </Select>
          </Field>
          <Button variant="secondary" onClick={() => onChange([...steps, newStep(adding)])}><Plus className="size-4" aria-hidden="true" /> Add</Button>
          <p className="w-full text-xs text-slate-500">{catalog.actions.find((a) => a.type === adding)?.description}</p>
        </div>
      )}
    </Card>
  );
}

function DefinitionView({ definition, catalog, trigger }: { definition: Definition; catalog?: WorkflowCatalog; trigger?: string }) {
  const t = catalog?.triggers.find((x) => x.key === trigger);
  return (
    <div className="space-y-2 text-sm">
      {definition.conditions.length > 0 && (
        <ul className="text-slate-600">
          {definition.conditions.map((c, i) => (
            <li key={i}>If {t?.fields.find((f) => f.name === c.field)?.label ?? c.field} {catalog?.operators[c.op] ?? c.op} {Array.isArray(c.value) ? c.value.join(", ") : String(c.value ?? "")}</li>
          ))}
        </ul>
      )}
      <ol className="list-inside list-decimal space-y-0.5">{definition.steps.map((s, i) => <li key={i}>{describeStep(s, catalog)}</li>)}</ol>
    </div>
  );
}

function Versions({ w, catalog }: { w: WorkflowDetail; catalog: WorkflowCatalog }) {
  if (!w.versions.length) return <Card><EmptyState title="Not published yet" description="Publishing creates version 1." /></Card>;
  return (
    <div className="space-y-4">
      {w.versions.map((v) => (
        <Card key={v.id} title={<span className="flex items-center gap-2">Version {v.version} {v.id === w.versions[0].id && <Badge tone="green">Latest</Badge>}</span>}>
          <p className="mb-2 text-xs text-slate-500">Published {formatDateTime(v.published_at)}{v.published_by && ` by ${v.published_by}`}</p>
          <DefinitionView definition={v.definition} catalog={catalog} trigger={v.trigger} />
        </Card>
      ))}
    </div>
  );
}

// --- Runs -----------------------------------------------------------------------------------

function RunsTable({ workflowId }: { workflowId?: string }) {
  const [page, setPage] = useState(1);
  const [status, setStatus] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const runs = useQuery({
    queryKey: ["workflows", "runs", workflowId, status, page],
    queryFn: () => workflowsApi.runs({ workflow_id: workflowId, status: status || undefined, page }),
    refetchInterval: (q) => (q.state.data?.items.some((r) => r.status === "queued" || r.status === "running") ? 5000 : false),
  });
  return (
    <Card
      title="Runs"
      className="overflow-hidden [&>div:last-child]:p-0"
      actions={
        <Select aria-label="Filter runs by status" value={status} onChange={(e) => (setStatus(e.target.value), setPage(1))}>
          <option value="">All</option>
          {Object.entries(RUN_STATUS).map(([v, s]) => <option key={v} value={v}>{s.label}</option>)}
        </Select>
      }
    >
      {runs.isLoading ? <TableSkeleton /> : runs.error ? <ErrorState error={runs.error} /> : !runs.data?.items.length ? <EmptyState title="No runs" /> : (
        <>
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 text-sm">
              <thead className="bg-slate-50">
                <tr>
                  {!workflowId && <th scope="col" className={tableHeader}>Workflow</th>}
                  <th scope="col" className={tableHeader}>About</th>
                  <th scope="col" className={tableHeader}>Status</th>
                  <th scope="col" className={tableHeader}>Started</th>
                  <th scope="col" className={tableHeader}><span className="sr-only">Details</span></th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 bg-white">
                {runs.data.items.map((r: Execution) => (
                  <tr key={r.id}>
                    {!workflowId && <td className="px-4 py-3">{r.workflow_name} <span className="text-xs text-slate-500">v{r.version}</span></td>}
                    <td className="px-4 py-3">{r.employee ?? "—"}</td>
                    <td className="px-4 py-3"><StatusPill status={r.status} map={RUN_STATUS} />{r.error_summary && <p className="mt-1 text-xs text-slate-600">{r.error_summary}</p>}</td>
                    <td className="px-4 py-3 text-xs text-slate-500">{formatDateTime(r.created_at)}</td>
                    <td className="px-4 py-3 text-right"><Button variant="ghost" onClick={() => setOpen(r.id)}>Details</Button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pagination page={page} pages={runs.data.pages} total={runs.data.total} pageSize={25} onPageChange={setPage} />
        </>
      )}
      {open && <RunDialog id={open} onClose={() => setOpen(null)} />}
    </Card>
  );
}

function RunDialog({ id, onClose }: { id: string; onClose: () => void }) {
  const qc = useQueryClient();
  const catalog = useCatalog();
  const run = useQuery({ queryKey: ["workflows", "run", id], queryFn: () => workflowsApi.run(id) });
  const retry = useMutation({
    mutationFn: () => workflowsApi.retry(id),
    onSuccess: (d) => (qc.setQueryData(["workflows", "run", id], d), qc.invalidateQueries({ queryKey: ["workflows", "runs"] }), toast("Queued again. Completed steps are not repeated.")),
    onError: (e) => toast(errorMessage(e, "Retry failed"), "error"),
  });
  const control = useMutation({
    mutationFn: (action: "pause" | "resume" | "cancel") => workflowExtrasApi.control(id, action),
    onSuccess: (d) => (qc.setQueryData(["workflows", "run", id], d), qc.invalidateQueries({ queryKey: ["workflows", "runs"] }), toast("Run updated")),
    onError: (e) => toast(errorMessage(e, "The run could not be changed"), "error"),
  });
  const r = run.data;
  return (
    <Dialog title="Workflow run" onClose={onClose} wide>
      {run.isLoading ? <LoadingState /> : run.error ? <ErrorState error={run.error} /> : r && (
        <div className="space-y-4 text-sm">
          <div className="flex flex-wrap items-center gap-2">
            <StatusPill status={r.status} map={RUN_STATUS} />
            <span>{r.workflow_name}, version {r.version}</span>
            {r.employee && <span className="text-slate-500">· {r.employee}</span>}
          </div>
          {r.error_summary && <Alert>{r.error_summary}</Alert>}
          <div>
            <p className="mb-1 font-medium">Steps</p>
            <ol className="space-y-1">
              {r.definition.steps.map((s, i) => {
                const rec = r.steps.find((x) => x.step_index === i);
                return (
                  <li key={i} className="flex flex-wrap gap-2">
                    <span className="text-slate-500">{i + 1}.</span>
                    <span>{describeStep(s, catalog.data)}</span>
                    <Badge tone={rec?.status === "failed" ? "red" : rec?.status === "succeeded" ? "green" : rec ? "amber" : "gray"}>{rec ? rec.status : "not reached"}</Badge>
                    {rec?.summary && <span className="text-xs text-slate-500">{rec.summary}</span>}
                  </li>
                );
              })}
            </ol>
          </div>
          <p className="text-xs text-slate-500">Read-only: this is the version the run used. Attempts: {r.attempts}{r.next_attempt_at && ` · next attempt ${formatDateTime(r.next_attempt_at)}`}</p>
          <div className="flex flex-wrap gap-2">
            {r.status === "failed" && <Button loading={retry.isPending} onClick={() => retry.mutate()}><RotateCcw className="size-4" aria-hidden="true" /> Retry from the failed step</Button>}
            {PAUSABLE.includes(r.status) && <Button variant="secondary" loading={control.isPending} onClick={() => control.mutate("pause")}><Pause className="size-4" aria-hidden="true" /> Pause run</Button>}
            {r.status === "paused" && <Button variant="secondary" loading={control.isPending} onClick={() => control.mutate("resume")}><Play className="size-4" aria-hidden="true" /> Resume run</Button>}
            {CANCELLABLE.includes(r.status) && <Button variant="danger" loading={control.isPending} onClick={() => control.mutate("cancel")}>Cancel run</Button>}
          </div>
          {r.status === "paused" && <p className="text-xs text-slate-500">Paused: nothing runs and its approvals cannot be decided or expire until it is resumed.</p>}
        </div>
      )}
    </Dialog>
  );
}

// --- Approvals inbox ------------------------------------------------------------------------

export function WorkflowApprovalsPage() {
  const qc = useQueryClient();
  const [history, setHistory] = useState(false);
  const [rejecting, setRejecting] = useState<WorkflowApproval | null>(null);
  const [comment, setComment] = useState("");
  const list = useQuery({ queryKey: ["workflow-approvals", history], queryFn: () => workflowsApi.approvals(history) });
  const decide = useMutation({
    mutationFn: ({ a, approve }: { a: WorkflowApproval; approve: boolean }) => workflowsApi.decide(a.id, approve, approve ? undefined : comment),
    onSuccess: (_, v) => (qc.invalidateQueries({ queryKey: ["workflow-approvals"] }), setRejecting(null), setComment(""), toast(v.approve ? "Approved." : "Rejected; the workflow stopped.")),
    onError: (e) => toast(errorMessage(e, "The decision could not be saved"), "error"),
  });
  const items = useMemo(() => list.data ?? [], [list.data]);
  return (
    <>
      <PageHeader title="Workflow approvals" description="Steps of automated workflows that wait for your decision." />
      <div className="mb-6"><DelegationCard /></div>
      <Card
        title={history ? "All requests" : "Waiting for you"}
        actions={<label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={history} onChange={(e) => setHistory(e.target.checked)} /> Include decided</label>}
      >
        {list.isLoading ? <LoadingState /> : list.error ? <ErrorState error={list.error} /> : !items.length ? <EmptyState title="Nothing waiting" /> : (
          <ul className="divide-y divide-slate-100">
            {items.map((a) => (
              <li key={a.id} className="flex flex-wrap items-start justify-between gap-3 py-3">
                <div className="min-w-0">
                  <p className="font-medium">{a.title}</p>
                  <p className="text-xs text-slate-500">{a.workflow_name}{a.employee && ` · ${a.employee}`} · requested {formatDateTime(a.created_at)}{a.due_at && a.status === "pending" && ` · expires ${formatDateTime(a.due_at)}`}</p>
                  {a.instructions && <p className="mt-1 text-sm text-slate-600">{a.instructions}</p>}
                  {a.decided_by && <p className="mt-1 text-xs text-slate-500">{a.decided_by}, {formatDateTime(a.decided_at)}{a.comment && `: ${a.comment}`}</p>}
                </div>
                <div className="flex items-center gap-2">
                  <StatusPill status={a.status} map={APPROVAL_STATUS} />
                  {a.can_decide && (
                    <>
                      <Button variant="secondary" onClick={() => setRejecting(a)}>Reject</Button>
                      <Button loading={decide.isPending && decide.variables?.a.id === a.id && decide.variables.approve} onClick={() => decide.mutate({ a, approve: true })}>Approve</Button>
                    </>
                  )}
                </div>
              </li>
            ))}
          </ul>
        )}
      </Card>
      {rejecting && (
        <Dialog title="Reject this request?" onClose={() => setRejecting(null)}>
          <form className="space-y-4" onSubmit={(e) => (e.preventDefault(), decide.mutate({ a: rejecting, approve: false }))}>
            <Field label="Reason" htmlFor="wfa-reason" required hint="Rejecting stops the workflow."><Textarea id="wfa-reason" rows={3} maxLength={1000} value={comment} onChange={(e) => setComment(e.target.value)} /></Field>
            <div className="flex justify-end gap-3">
              <Button variant="secondary" onClick={() => setRejecting(null)}>Cancel</Button>
              <Button type="submit" variant="danger" disabled={!comment.trim()} loading={decide.isPending}>Reject</Button>
            </div>
          </form>
        </Dialog>
      )}
    </>
  );
}
