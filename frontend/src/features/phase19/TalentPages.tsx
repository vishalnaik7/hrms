import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { orgApi } from "@/api/endpoints";
import {
  careerPathsApi,
  READINESS_LABEL,
  successionApi,
  talentApi,
  type CareerInterest,
  type CheckStatus,
  type CriticalRole,
  type GridPerson,
  type Level,
  type Nomination,
  type Readiness,
  type RoleWrite,
} from "@/api/talent";
import { ConfirmDialog, Tabs, toast } from "@/components/feedback";
import { Dialog } from "@/components/subscription";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select, StatTile, Textarea } from "@/components/ui";
import { useAuth } from "@/features/auth/AuthProvider";
import { formatDate } from "@/utils/format";
import { Perm } from "@/utils/permissions";

import { EmployeePicker, errorText } from "./shared";

const LEVEL_TONE: Record<Level, "red" | "amber" | "gray"> = { high: "red", medium: "amber", low: "gray" };
const STATUS_TONE: Record<Nomination["status"], "green" | "blue" | "red" | "gray"> = { approved: "green", nominated: "blue", rejected: "red", withdrawn: "gray" };

// --- Succession ------------------------------------------------------------------------------------

const EMPTY_ROLE: RoleWrite = { title: "", designation_id: null, department_id: null, incumbent_employee_id: null, criticality: "high", vacancy_risk: "medium", notes: null };

function RoleDialog({ role, onClose, onSaved }: { role: CriticalRole | null; onClose: () => void; onSaved: (id: string) => void }) {
  const designations = useQuery({ queryKey: ["designations"], queryFn: () => orgApi.designations() });
  const departments = useQuery({ queryKey: ["departments"], queryFn: () => orgApi.departments() });
  const [form, setForm] = useState<RoleWrite>(
    role
      ? {
          title: role.title,
          designation_id: role.designation_id,
          department_id: role.department_id,
          incumbent_employee_id: role.incumbent_employee_id,
          criticality: role.criticality,
          vacancy_risk: role.vacancy_risk,
          notes: role.notes,
          status: role.status,
        }
      : EMPTY_ROLE,
  );
  const save = useMutation({
    mutationFn: () => {
      const body = { ...form, title: form.title.trim(), notes: form.notes?.trim() || null };
      return role ? successionApi.updateRole(role.id, body) : successionApi.createRole(body);
    },
    onSuccess: (r) => onSaved(r.id),
    onError: (e) => toast(errorText(e, "Could not save the role"), "error"),
  });
  return (
    <Dialog title={role ? "Edit critical role" : "Add a critical role"} onClose={onClose} wide>
      <form
        className="grid gap-3 sm:grid-cols-2"
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate();
        }}
      >
        <Field label="Title" htmlFor="cr-title" required className="sm:col-span-2">
          <Input id="cr-title" value={form.title} maxLength={150} onChange={(e) => setForm({ ...form, title: e.target.value })} />
        </Field>
        <Field label="Designation" htmlFor="cr-des">
          <Select id="cr-des" value={form.designation_id ?? ""} onChange={(e) => setForm({ ...form, designation_id: e.target.value || null })}>
            <option value="">—</option>
            {designations.data?.map((d) => (
              <option key={d.id} value={d.id}>
                {d.title}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Department" htmlFor="cr-dept">
          <Select id="cr-dept" value={form.department_id ?? ""} onChange={(e) => setForm({ ...form, department_id: e.target.value || null })}>
            <option value="">—</option>
            {departments.data?.map((d) => (
              <option key={d.id} value={d.id}>
                {d.name}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Criticality" htmlFor="cr-crit">
          <Select id="cr-crit" value={form.criticality} onChange={(e) => setForm({ ...form, criticality: e.target.value as Level })}>
            <option value="high">High</option>
            <option value="medium">Medium</option>
            <option value="low">Low</option>
          </Select>
        </Field>
        <Field label="Vacancy risk" htmlFor="cr-risk">
          <Select id="cr-risk" value={form.vacancy_risk} onChange={(e) => setForm({ ...form, vacancy_risk: e.target.value as Level })}>
            <option value="high">High</option>
            <option value="medium">Medium</option>
            <option value="low">Low</option>
          </Select>
        </Field>
        <div className="sm:col-span-2">
          <p className="mb-1 text-sm font-medium">Current holder {role?.incumbent ? `(${role.incumbent})` : ""}</p>
          <EmployeePicker id="cr-inc" label="Current holder" value={form.incumbent_employee_id ?? ""} onChange={(v) => setForm({ ...form, incumbent_employee_id: v || null })} />
        </div>
        <Field label="Notes" htmlFor="cr-notes" className="sm:col-span-2">
          <Textarea id="cr-notes" rows={3} value={form.notes ?? ""} maxLength={4000} onChange={(e) => setForm({ ...form, notes: e.target.value })} />
        </Field>
        {role && (
          <label className="flex items-center gap-2 text-sm sm:col-span-2">
            <input type="checkbox" checked={form.status === "archived"} onChange={(e) => setForm({ ...form, status: e.target.checked ? "archived" : "active" })} />
            Archived
          </label>
        )}
        <div className="flex justify-end gap-2 sm:col-span-2">
          <Button type="button" variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" disabled={form.title.trim().length < 2} loading={save.isPending}>
            Save
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

type Decision = { nomination: Nomination; kind: "approve" | "reject" | "withdraw" };

function RolePanel({ roleId, manage, onEdit }: { roleId: string; manage: boolean; onEdit: (r: CriticalRole) => void }) {
  const qc = useQueryClient();
  const role = useQuery({ queryKey: ["succession-role", roleId], queryFn: () => successionApi.role(roleId) });
  const [nominee, setNominee] = useState({ employee_id: "", readiness: "ready_now" as Readiness, rationale: "", development_plan: "" });
  const [decision, setDecision] = useState<Decision | null>(null);
  const [comment, setComment] = useState("");
  const done = (r: unknown) => {
    qc.setQueryData(["succession-role", roleId], r);
    void qc.invalidateQueries({ queryKey: ["succession-roles"] });
  };
  const nominate = useMutation({
    mutationFn: () =>
      successionApi.nominate(roleId, { employee_id: nominee.employee_id, readiness: nominee.readiness, rationale: nominee.rationale.trim(), development_plan: nominee.development_plan.trim() || null }),
    onSuccess: (r) => {
      done(r);
      setNominee({ employee_id: "", readiness: "ready_now", rationale: "", development_plan: "" });
      toast("Nominated; another approver must confirm it");
    },
    onError: (e) => toast(errorText(e, "Could not nominate"), "error"),
  });
  const act = useMutation({
    mutationFn: (d: Decision) =>
      d.kind === "withdraw" ? successionApi.withdraw(d.nomination.id, comment.trim()) : successionApi.decide(d.nomination.id, d.kind === "approve", comment.trim() || null),
    onSuccess: (r) => {
      done(r);
      setDecision(null);
      setComment("");
    },
    onError: (e) => toast(errorText(e, "Could not save the decision"), "error"),
  });
  const readiness = useMutation({
    mutationFn: ({ id, value }: { id: string; value: Readiness }) => successionApi.updateNomination(id, { readiness: value }),
    onSuccess: done,
    onError: (e) => toast(errorText(e, "Could not change the readiness"), "error"),
  });
  if (role.isLoading) return <LoadingState />;
  if (role.isError || !role.data) return <ErrorState error={role.error} />;
  const r = role.data;
  const needsComment = decision && decision.kind !== "approve";
  return (
    <div className="space-y-4">
      <Card title={r.title} actions={manage && <Button variant="secondary" onClick={() => onEdit(r)}>Edit</Button>}>
        <div className="flex flex-wrap gap-2 text-sm">
          <Badge tone={LEVEL_TONE[r.criticality]}>criticality {r.criticality}</Badge>
          <Badge tone={LEVEL_TONE[r.vacancy_risk]}>vacancy risk {r.vacancy_risk}</Badge>
          {r.at_risk && <Badge tone="red">no ready-now successor</Badge>}
          {r.status === "archived" && <Badge>archived</Badge>}
        </div>
        <p className="mt-2 text-sm text-slate-600">
          {[r.designation, r.department].filter(Boolean).join(" · ") || "No designation or department"} · Current holder: {r.incumbent ?? "vacant"}
        </p>
        {r.notes && <p className="mt-2 whitespace-pre-line text-sm">{r.notes}</p>}
      </Card>
      <Card title="Successors">
        {!r.nominations.length ? (
          <p className="text-sm text-slate-500">Nobody is nominated yet.</p>
        ) : (
          <ul className="divide-y divide-slate-100">
            {r.nominations.map((n) => (
              <li key={n.id} className="py-3 text-sm">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span>
                    <span className="font-medium">{n.employee_name}</span> <span className="text-xs text-slate-500">{n.current_designation ?? n.employee_code}</span>{" "}
                    <Badge tone={STATUS_TONE[n.status]}>{n.status}</Badge> <Badge tone="indigo">{READINESS_LABEL[n.readiness]}</Badge>
                  </span>
                  <span className="flex gap-2">
                    {n.can_decide && (
                      <>
                        <Button onClick={() => setDecision({ nomination: n, kind: "approve" })}>Approve</Button>
                        <Button variant="secondary" onClick={() => setDecision({ nomination: n, kind: "reject" })}>
                          Reject
                        </Button>
                      </>
                    )}
                    {manage && (n.status === "nominated" || n.status === "approved") && (
                      <>
                        <Select
                          aria-label={`Readiness of ${n.employee_name}`}
                          value={n.readiness}
                          onChange={(e) => readiness.mutate({ id: n.id, value: e.target.value as Readiness })}
                        >
                          {Object.entries(READINESS_LABEL).map(([k, v]) => (
                            <option key={k} value={k}>
                              {v}
                            </option>
                          ))}
                        </Select>
                        <Button variant="secondary" onClick={() => setDecision({ nomination: n, kind: "withdraw" })}>
                          Withdraw
                        </Button>
                      </>
                    )}
                  </span>
                </div>
                <p className="mt-1 text-slate-700">{n.rationale}</p>
                {n.development_plan && <p className="mt-1 text-xs text-slate-600">Development: {n.development_plan}</p>}
                <p className="mt-1 text-xs text-slate-500">
                  Nominated by {n.nominated_by ?? "—"} on {formatDate(n.created_at)}
                  {n.decided_by ? ` · decided by ${n.decided_by}` : ""}
                  {n.decision_comment ? ` · “${n.decision_comment}”` : ""}
                </p>
              </li>
            ))}
          </ul>
        )}
      </Card>
      {manage && r.status === "active" && (
        <Card title="Nominate a successor">
          <form
            className="space-y-3"
            onSubmit={(e) => {
              e.preventDefault();
              nominate.mutate();
            }}
          >
            <EmployeePicker id="nom-emp" value={nominee.employee_id} onChange={(v) => setNominee({ ...nominee, employee_id: v })} />
            <Field label="Readiness" htmlFor="nom-ready">
              <Select id="nom-ready" value={nominee.readiness} onChange={(e) => setNominee({ ...nominee, readiness: e.target.value as Readiness })}>
                {Object.entries(READINESS_LABEL).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Why this person" htmlFor="nom-why" required error={nominee.rationale && nominee.rationale.trim().length < 10 ? "At least 10 characters" : undefined}>
              <Textarea id="nom-why" rows={3} maxLength={4000} value={nominee.rationale} onChange={(e) => setNominee({ ...nominee, rationale: e.target.value })} />
            </Field>
            <Field label="Development plan" htmlFor="nom-dev">
              <Textarea id="nom-dev" rows={2} maxLength={4000} value={nominee.development_plan} onChange={(e) => setNominee({ ...nominee, development_plan: e.target.value })} />
            </Field>
            <Button type="submit" disabled={!nominee.employee_id || nominee.rationale.trim().length < 10} loading={nominate.isPending}>
              Nominate
            </Button>
          </form>
        </Card>
      )}
      {decision && (
        <ConfirmDialog
          title={`${decision.kind === "approve" ? "Approve" : decision.kind === "reject" ? "Reject" : "Withdraw"} ${decision.nomination.employee_name}?`}
          confirmLabel={decision.kind === "approve" ? "Approve" : decision.kind === "reject" ? "Reject" : "Withdraw"}
          tone={decision.kind === "approve" ? "primary" : "danger"}
          busy={act.isPending}
          onConfirm={() => (needsComment && comment.trim().length < 5 ? toast("Give a reason of at least 5 characters", "error") : act.mutate(decision))}
          onCancel={() => {
            setDecision(null);
            setComment("");
          }}
        >
          <p className="mb-2 text-sm">Approval records the plan only. It does not promote, move or change anyone.</p>
          <Field label={needsComment ? "Reason (required)" : "Comment"} htmlFor="dec-comment">
            <Textarea id="dec-comment" rows={2} value={comment} maxLength={1000} onChange={(e) => setComment(e.target.value)} />
          </Field>
        </ConfirmDialog>
      )}
    </div>
  );
}

export function SuccessionPage() {
  const { can } = useAuth();
  const qc = useQueryClient();
  const manage = can(Perm.SUCCESSION_MANAGE);
  const [status, setStatus] = useState<"active" | "archived">("active");
  const roles = useQuery({ queryKey: ["succession-roles", status], queryFn: () => successionApi.roles(status) });
  const [selected, setSelected] = useState<string | null>(null);
  const [editing, setEditing] = useState<CriticalRole | "new" | null>(null);
  const current = selected ?? roles.data?.items[0]?.id ?? null;
  return (
    <div>
      <PageHeader
        title="Succession planning"
        description="Confidential: critical roles and the people who could step into them. Plans are advisory and never change anyone's job."
        actions={manage && <Button onClick={() => setEditing("new")}>Add critical role</Button>}
      />
      {roles.data && (
        <div className="mb-4 grid gap-3 sm:grid-cols-4">
          <StatTile label="Critical roles" value={roles.data.summary.roles} />
          <StatTile label="At risk" value={roles.data.summary.at_risk} hint="High criticality or risk, no ready-now successor" />
          <StatTile label="With a ready-now successor" value={roles.data.summary.with_ready_now} />
          <StatTile label="Awaiting approval" value={roles.data.summary.pending_nominations} />
        </div>
      )}
      <div className="mb-3">
        <Select aria-label="Role status" value={status} onChange={(e) => setStatus(e.target.value as "active" | "archived")}>
          <option value="active">Active roles</option>
          <option value="archived">Archived roles</option>
        </Select>
      </div>
      {roles.isLoading ? (
        <LoadingState />
      ) : roles.isError ? (
        <ErrorState error={roles.error} onRetry={() => void roles.refetch()} />
      ) : !roles.data?.items.length ? (
        <EmptyState title="No critical roles" description={manage ? "Add the roles whose loss would hurt the most." : "HR has not defined critical roles yet."} />
      ) : (
        <div className="grid gap-4 lg:grid-cols-[20rem_1fr]">
          <ul className="space-y-2">
            {roles.data.items.map((r) => (
              <li key={r.id}>
                <button
                  type="button"
                  onClick={() => setSelected(r.id)}
                  className={`w-full rounded-lg border p-3 text-left text-sm ${current === r.id ? "border-brand-500 bg-brand-50" : "border-slate-200 bg-white"}`}
                >
                  <span className="flex items-center justify-between gap-2">
                    <span className="font-medium">{r.title}</span>
                    {r.at_risk && <Badge tone="red">at risk</Badge>}
                  </span>
                  <span className="mt-1 block text-xs text-slate-500">
                    Ready now {r.bench.ready_now} · 1–2 yrs {r.bench.one_to_two_years} · 3+ yrs {r.bench.three_plus_years}
                    {r.bench.pending ? ` · ${r.bench.pending} pending` : ""}
                  </span>
                </button>
              </li>
            ))}
          </ul>
          {current && <RolePanel key={current} roleId={current} manage={manage} onEdit={(r) => setEditing(r)} />}
        </div>
      )}
      {editing && (
        <RoleDialog
          role={editing === "new" ? null : editing}
          onClose={() => setEditing(null)}
          onSaved={(id) => {
            setEditing(null);
            setSelected(id);
            void qc.invalidateQueries({ queryKey: ["succession-roles"] });
            void qc.invalidateQueries({ queryKey: ["succession-role", id] });
          }}
        />
      )}
    </div>
  );
}

// --- 9-box -----------------------------------------------------------------------------------------

const POTENTIAL_LABEL: Record<number, string> = { 1: "Low", 2: "Medium", 3: "High" };

function AssessDialog({ cycleId, person, calibrator, onClose }: { cycleId: string; person: GridPerson; calibrator: boolean; onClose: () => void }) {
  const qc = useQueryClient();
  const existing = useQuery({ queryKey: ["talent-assessment", cycleId, person.employee_id], queryFn: () => talentApi.assessment(cycleId, person.employee_id) });
  const [form, setForm] = useState<{ potential: number; rationale: string } | null>(null);
  const [note, setNote] = useState("");
  const a = existing.data;
  const value = form ?? { potential: a?.potential ?? 2, rationale: a?.rationale ?? "" };
  const locked = !!a && a.status !== "draft";
  const finish = () => {
    void qc.invalidateQueries({ queryKey: ["talent-grid"] });
    void qc.invalidateQueries({ queryKey: ["talent-assessment", cycleId, person.employee_id] });
    onClose();
  };
  const save = useMutation({
    mutationFn: (submit: boolean) => talentApi.assess(cycleId, person.employee_id, { ...value, rationale: value.rationale.trim(), submit, version: a?.version ?? null }),
    onSuccess: (r) => {
      toast(r.status === "submitted" ? "Submitted" : "Draft saved");
      finish();
    },
    onError: (e) => toast(errorText(e, "Could not save the assessment"), "error"),
  });
  const calibrate = useMutation({
    mutationFn: () => talentApi.calibrate(cycleId, person.employee_id, value.potential, note.trim()),
    onSuccess: () => {
      toast("Calibrated");
      finish();
    },
    onError: (e) => toast(errorText(e, "Could not calibrate"), "error"),
  });
  return (
    <Dialog title={`Potential: ${person.employee_name}`} description="Your judgement of how far this person could grow, with the evidence for it. It is not shown to the employee." onClose={onClose}>
      {existing.isLoading ? (
        <LoadingState />
      ) : (
        <div className="space-y-3 text-sm">
          {a && (
            <p className="text-xs text-slate-500">
              Status: {a.status}
              {a.assessed_by ? ` · by ${a.assessed_by}` : ""}
              {a.calibrated_potential ? ` · calibrated to ${POTENTIAL_LABEL[a.calibrated_potential]} (${a.calibration_note})` : ""}
            </p>
          )}
          <fieldset>
            <legend className="mb-1 font-medium">Potential</legend>
            <div className="flex gap-4">
              {[1, 2, 3].map((p) => (
                <label key={p} className="flex items-center gap-1">
                  <input type="radio" name="potential" checked={value.potential === p} disabled={locked && !calibrator} onChange={() => setForm({ ...value, potential: p })} />
                  {POTENTIAL_LABEL[p]}
                </label>
              ))}
            </div>
          </fieldset>
          <Field label="Evidence" htmlFor="pa-why" required error={value.rationale && value.rationale.trim().length < 10 ? "At least 10 characters" : undefined}>
            <Textarea id="pa-why" rows={3} maxLength={4000} value={value.rationale} disabled={locked} onChange={(e) => setForm({ ...value, rationale: e.target.value })} />
          </Field>
          {!locked ? (
            <div className="flex justify-end gap-2">
              <Button variant="secondary" onClick={() => save.mutate(false)} disabled={value.rationale.trim().length < 10} loading={save.isPending && save.variables === false}>
                Save draft
              </Button>
              <Button onClick={() => save.mutate(true)} disabled={value.rationale.trim().length < 10} loading={save.isPending && save.variables === true}>
                Submit
              </Button>
            </div>
          ) : calibrator ? (
            <>
              <Field label="Calibration note" htmlFor="pa-note" required>
                <Input id="pa-note" value={note} maxLength={1000} onChange={(e) => setNote(e.target.value)} />
              </Field>
              <div className="flex justify-end">
                <Button onClick={() => calibrate.mutate()} disabled={note.trim().length < 5} loading={calibrate.isPending}>
                  Calibrate
                </Button>
              </div>
            </>
          ) : (
            <p className="text-xs text-slate-500">Submitted. Only HR calibration can change it now.</p>
          )}
        </div>
      )}
    </Dialog>
  );
}

export function TalentGridPage() {
  const { can } = useAuth();
  const calibrator = can(Perm.TALENT_CALIBRATE);
  const cycles = useQuery({ queryKey: ["talent-cycles"], queryFn: talentApi.cycles });
  const [cycle, setCycle] = useState("");
  const cycleId = cycle || cycles.data?.[0]?.id || "";
  const grid = useQuery({ queryKey: ["talent-grid", cycleId], queryFn: () => talentApi.grid(cycleId), enabled: !!cycleId });
  const [person, setPerson] = useState<GridPerson | null>(null);
  const [box, setBox] = useState<string | null>(null);
  return (
    <div>
      <PageHeader title="9-box talent review" description="Performance from completed reviews and potential from written assessments. Nobody is placed without both, and the grid changes nothing by itself." />
      {cycles.isLoading ? (
        <LoadingState />
      ) : cycles.isError ? (
        <ErrorState error={cycles.error} />
      ) : !cycles.data?.length ? (
        <EmptyState title="No review cycles" description="The grid needs a launched performance cycle." />
      ) : (
        <>
          <div className="mb-4 max-w-xs">
            <Select aria-label="Review cycle" value={cycleId} onChange={(e) => setCycle(e.target.value)}>
              {cycles.data.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name} ({c.status})
                </option>
              ))}
            </Select>
          </div>
          {grid.isLoading && <LoadingState />}
          {grid.isError && <ErrorState error={grid.error} />}
          {grid.data && (
            <div className="space-y-4">
              <p className="text-xs text-slate-500">{grid.data.rules}</p>
              <div className="grid grid-cols-[auto_1fr] gap-2">
                <div className="flex items-center">
                  <span className="-rotate-90 whitespace-nowrap text-xs font-medium text-slate-500">Potential →</span>
                </div>
                <div className="grid grid-cols-3 gap-2" role="grid" aria-label="9-box grid">
                  {[3, 2, 1].flatMap((pot) =>
                    [1, 2, 3].map((perf) => {
                      const b = grid.data.boxes.find((x) => x.performance === perf && x.potential === pot)!;
                      const key = `${perf}-${pot}`;
                      const people = grid.data.placed.filter((p) => p.performance === perf && p.potential === pot);
                      return (
                        <button
                          key={key}
                          type="button"
                          role="gridcell"
                          onClick={() => setBox(box === key ? null : key)}
                          aria-label={`${b.label}: ${b.count}`}
                          className={`min-h-24 rounded-lg border p-3 text-left ${box === key ? "border-brand-500 bg-brand-50" : "border-slate-200 bg-white"}`}
                        >
                          <span className="block text-xs text-slate-500">
                            Performance {b.performance_level} · potential {b.potential_level}
                          </span>
                          <span className="mt-1 block text-sm font-medium">{b.label}</span>
                          <span className="mt-1 block text-2xl font-semibold text-slate-900">{b.count}</span>
                          {box === key && people.length > 0 && (
                            <span className="mt-2 block space-y-0.5 text-xs">
                              {people.map((p) => (
                                <span key={p.employee_id} className="block">
                                  {p.employee_name}
                                  {p.calibrated ? " (calibrated)" : ""}
                                </span>
                              ))}
                            </span>
                          )}
                        </button>
                      );
                    }),
                  )}
                </div>
                <span />
                <span className="text-center text-xs font-medium text-slate-500">Performance →</span>
              </div>
              <Card title={`People (${grid.data.placed.length + grid.data.not_placed.length})`}>
                <div className="overflow-x-auto">
                  <table className="min-w-full text-sm">
                    <thead className="text-left text-xs text-slate-500">
                      <tr>
                        <th className="py-2 pr-3">Employee</th>
                        <th className="pr-3">Final rating</th>
                        <th className="pr-3">Potential</th>
                        <th className="pr-3">Placement</th>
                        <th />
                      </tr>
                    </thead>
                    <tbody>
                      {[...grid.data.placed, ...grid.data.not_placed].map((p) => (
                        <tr key={p.employee_id} className="border-t border-slate-100">
                          <td className="py-2 pr-3">
                            {p.employee_name} <span className="text-xs text-slate-500">{p.department ?? ""}</span>
                          </td>
                          <td className="pr-3">{p.final_rating ?? "—"}</td>
                          <td className="pr-3">
                            {p.potential ? POTENTIAL_LABEL[p.potential] : "—"} {p.potential_status && <Badge>{p.potential_status}</Badge>}
                          </td>
                          <td className="pr-3 text-xs">{"box" in p ? p.box : <span className="text-slate-500">Not placed: {p.reason}</span>}</td>
                          <td className="text-right">
                            <Button variant="secondary" onClick={() => setPerson(p)}>
                              {p.potential_status && p.potential_status !== "draft" ? (calibrator ? "Calibrate" : "View") : "Assess potential"}
                            </Button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </Card>
            </div>
          )}
        </>
      )}
      {person && <AssessDialog cycleId={cycleId} person={person} calibrator={calibrator} onClose={() => setPerson(null)} />}
    </div>
  );
}

// --- Career paths ----------------------------------------------------------------------------------

const CHECK_TONE: Record<CheckStatus, "green" | "red" | "gray"> = { met: "green", not_met: "red", unknown: "gray" };
const CHECK_LABEL: Record<CheckStatus, string> = { met: "Met", not_met: "Not yet", unknown: "Unknown" };

function MyCareer() {
  const qc = useQueryClient();
  const mine = useQuery({ queryKey: ["career-mine"], queryFn: () => careerPathsApi.mine() });
  const [interest, setInterest] = useState<{ stepId: string; label: string } | null>(null);
  const [note, setNote] = useState("");
  const refresh = () => void qc.invalidateQueries({ queryKey: ["career-mine"] });
  const express = useMutation({
    mutationFn: () => careerPathsApi.express(interest!.stepId, note.trim() || null),
    onSuccess: () => {
      setInterest(null);
      setNote("");
      refresh();
      toast("Your manager has been told");
    },
    onError: (e) => toast(errorText(e, "Could not save your interest"), "error"),
  });
  const withdraw = useMutation({ mutationFn: (id: string) => careerPathsApi.withdraw(id), onSuccess: refresh });
  if (mine.isLoading) return <LoadingState />;
  if (mine.isError) return <ErrorState error={mine.error} />;
  const m = mine.data!;
  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-3">
        <StatTile label="Current role" value={m.designation ?? "—"} />
        <StatTile label="Months in role" value={m.months_in_role} hint={`Since ${formatDate(m.in_role_since)}`} />
        <StatTile label="Latest final rating" value={m.latest_rating ?? "—"} hint={m.latest_rating ? undefined : "No completed review yet"} />
      </div>
      <Alert tone="green">{m.note}</Alert>
      {!m.steps.length ? (
        <EmptyState title="No next steps defined" description="HR has not described a path from your current role yet." />
      ) : (
        m.steps.map((s) => (
          <Card
            key={s.step_id}
            title={`${s.to_designation ?? "Next role"} · ${s.path}`}
            actions={
              s.interest ? (
                <Button variant="secondary" onClick={() => withdraw.mutate(s.interest!.id)} loading={withdraw.isPending}>
                  Withdraw interest
                </Button>
              ) : (
                <Button onClick={() => setInterest({ stepId: s.step_id, label: s.to_designation ?? "this step" })}>I'm interested</Button>
              )
            }
          >
            {s.expectations && <p className="mb-3 text-sm text-slate-700">{s.expectations}</p>}
            <p className="mb-2 text-xs text-slate-500">
              {s.met} of {s.total} items met
            </p>
            <ul className="space-y-1 text-sm">
              {s.checks.map((c) => (
                <li key={c.label} className="flex items-center justify-between gap-2">
                  <span>{c.label}</span>
                  <span className="text-xs text-slate-500">
                    {c.detail} <Badge tone={CHECK_TONE[c.status]}>{CHECK_LABEL[c.status]}</Badge>
                  </span>
                </li>
              ))}
            </ul>
          </Card>
        ))
      )}
      {interest && (
        <Dialog title={`Interested in ${interest.label}`} description="Your manager and HR will see this and can talk it through with you." onClose={() => setInterest(null)}>
          <div className="space-y-3">
            <Field label="Note (optional)" htmlFor="ci-note">
              <Textarea id="ci-note" rows={3} maxLength={1000} value={note} onChange={(e) => setNote(e.target.value)} />
            </Field>
            <div className="flex justify-end gap-2">
              <Button variant="secondary" onClick={() => setInterest(null)}>
                Cancel
              </Button>
              <Button onClick={() => express.mutate()} loading={express.isPending}>
                Send
              </Button>
            </div>
          </div>
        </Dialog>
      )}
    </div>
  );
}

function Interests() {
  const qc = useQueryClient();
  const [status, setStatus] = useState("open");
  const list = useQuery({ queryKey: ["career-interests", status], queryFn: () => careerPathsApi.interests(status || undefined) });
  const [answer, setAnswer] = useState<CareerInterest | null>(null);
  const [text, setText] = useState("");
  const respond = useMutation({
    mutationFn: () => careerPathsApi.respond(answer!.id, text.trim()),
    onSuccess: () => {
      setAnswer(null);
      setText("");
      void qc.invalidateQueries({ queryKey: ["career-interests"] });
    },
    onError: (e) => toast(errorText(e, "Could not send the response"), "error"),
  });
  return (
    <Card
      title="Career interests"
      actions={
        <Select aria-label="Interest status" value={status} onChange={(e) => setStatus(e.target.value)}>
          <option value="open">Open</option>
          <option value="discussed">Discussed</option>
          <option value="">All</option>
        </Select>
      }
    >
      {list.isLoading ? (
        <LoadingState />
      ) : list.isError ? (
        <ErrorState error={list.error} />
      ) : !list.data?.length ? (
        <EmptyState title="No interests" />
      ) : (
        <ul className="divide-y divide-slate-100 text-sm">
          {list.data.map((i) => (
            <li key={i.id} className="flex items-start justify-between gap-2 py-3">
              <div>
                <p>
                  <span className="font-medium">{i.employee_name}</span> → {i.to_designation ?? "—"} <Badge>{i.status}</Badge>
                </p>
                {i.note && <p className="text-slate-600">{i.note}</p>}
                {i.response && <p className="text-xs text-slate-500">Response: {i.response}</p>}
                <p className="text-xs text-slate-500">{formatDate(i.created_at)}</p>
              </div>
              {i.status === "open" && <Button onClick={() => setAnswer(i)}>Respond</Button>}
            </li>
          ))}
        </ul>
      )}
      {answer && (
        <Dialog title={`Respond to ${answer.employee_name}`} onClose={() => setAnswer(null)}>
          <div className="space-y-3">
            <Field label="Response" htmlFor="ci-resp" required>
              <Textarea id="ci-resp" rows={3} maxLength={1000} value={text} onChange={(e) => setText(e.target.value)} />
            </Field>
            <div className="flex justify-end">
              <Button onClick={() => respond.mutate()} disabled={text.trim().length < 2} loading={respond.isPending}>
                Send
              </Button>
            </div>
          </div>
        </Dialog>
      )}
    </Card>
  );
}

function ManagePaths() {
  const qc = useQueryClient();
  const paths = useQuery({ queryKey: ["career-paths"], queryFn: careerPathsApi.paths });
  const designations = useQuery({ queryKey: ["designations"], queryFn: () => orgApi.designations() });
  const [name, setName] = useState("");
  const [step, setStep] = useState({ path: "", from: "", to: "", months: "12", rating: "", expectations: "" });
  const refresh = () => void qc.invalidateQueries({ queryKey: ["career-paths"] });
  const create = useMutation({
    mutationFn: () => careerPathsApi.create({ name: name.trim(), description: null }),
    onSuccess: (p) => {
      setName("");
      setStep({ ...step, path: p.id });
      refresh();
    },
    onError: (e) => toast(errorText(e, "Could not add the path"), "error"),
  });
  const add = useMutation({
    mutationFn: () =>
      careerPathsApi.addStep(step.path, {
        from_designation_id: step.from,
        to_designation_id: step.to,
        min_months_in_role: Number(step.months) || 0,
        min_rating: step.rating ? Number(step.rating) : null,
        expectations: step.expectations.trim() || null,
      }),
    onSuccess: () => {
      setStep({ ...step, from: "", to: "", expectations: "" });
      refresh();
    },
    onError: (e) => toast(errorText(e, "Could not add the step"), "error"),
  });
  const remove = useMutation({ mutationFn: ({ path, id }: { path: string; id: string }) => careerPathsApi.removeStep(path, id), onSuccess: refresh });
  const archive = useMutation({
    mutationFn: (p: { id: string; name: string; description: string | null; status: string }) =>
      careerPathsApi.update(p.id, { name: p.name, description: p.description, status: p.status === "active" ? "archived" : "active" }),
    onSuccess: refresh,
  });
  const monthsError = step.months && !(Number(step.months) >= 0 && Number(step.months) <= 240) ? "0–240" : undefined;
  return (
    <div className="space-y-4">
      <Card title="Paths">
        <form
          className="mb-4 flex gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            create.mutate();
          }}
        >
          <Input aria-label="New path name" placeholder="New path name, e.g. Engineering" value={name} maxLength={120} onChange={(e) => setName(e.target.value)} />
          <Button type="submit" disabled={name.trim().length < 2} loading={create.isPending}>
            Add path
          </Button>
        </form>
        {paths.isLoading ? (
          <LoadingState />
        ) : !paths.data?.length ? (
          <EmptyState title="No paths yet" />
        ) : (
          <div className="space-y-4">
            {paths.data.map((p) => (
              <div key={p.id} className="rounded-lg border border-slate-200 p-3">
                <div className="flex items-center justify-between">
                  <p className="font-medium">
                    {p.name} {p.status === "archived" && <Badge>archived</Badge>}
                  </p>
                  <Button variant="secondary" onClick={() => archive.mutate(p)}>
                    {p.status === "active" ? "Archive" : "Restore"}
                  </Button>
                </div>
                {!p.steps.length ? (
                  <p className="mt-2 text-sm text-slate-500">No steps yet.</p>
                ) : (
                  <ul className="mt-2 divide-y divide-slate-100 text-sm">
                    {p.steps.map((s) => (
                      <li key={s.id} className="flex items-center justify-between py-2">
                        <span>
                          {s.from_designation} → <span className="font-medium">{s.to_designation}</span>
                          <span className="ml-2 text-xs text-slate-500">
                            {s.min_months_in_role} months{s.min_rating ? ` · rating ≥ ${s.min_rating}` : ""}
                          </span>
                        </span>
                        <Button variant="secondary" aria-label={`Remove step to ${s.to_designation}`} onClick={() => remove.mutate({ path: p.id, id: s.id })}>
                          Remove
                        </Button>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            ))}
          </div>
        )}
      </Card>
      {!!paths.data?.length && (
        <Card title="Add a step">
          <form
            className="grid gap-3 sm:grid-cols-2"
            onSubmit={(e) => {
              e.preventDefault();
              add.mutate();
            }}
          >
            <Field label="Path" htmlFor="st-path">
              <Select id="st-path" value={step.path} onChange={(e) => setStep({ ...step, path: e.target.value })}>
                <option value="">Choose…</option>
                {paths.data.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </Select>
            </Field>
            <span />
            <Field label="From designation" htmlFor="st-from">
              <Select id="st-from" value={step.from} onChange={(e) => setStep({ ...step, from: e.target.value })}>
                <option value="">Choose…</option>
                {designations.data?.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.title}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="To designation" htmlFor="st-to" error={step.to && step.to === step.from ? "Choose a different designation" : undefined}>
              <Select id="st-to" value={step.to} onChange={(e) => setStep({ ...step, to: e.target.value })}>
                <option value="">Choose…</option>
                {designations.data?.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.title}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Months in current role" htmlFor="st-months" error={monthsError}>
              <Input id="st-months" type="number" min={0} max={240} value={step.months} onChange={(e) => setStep({ ...step, months: e.target.value })} />
            </Field>
            <Field label="Minimum final rating" htmlFor="st-rating">
              <Select id="st-rating" value={step.rating} onChange={(e) => setStep({ ...step, rating: e.target.value })}>
                <option value="">None</option>
                {[1, 2, 3, 4, 5].map((r) => (
                  <option key={r} value={r}>
                    {r}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Expectations" htmlFor="st-exp" className="sm:col-span-2" hint="Skill needs come from the target designation's skill requirements">
              <Textarea id="st-exp" rows={2} maxLength={4000} value={step.expectations} onChange={(e) => setStep({ ...step, expectations: e.target.value })} />
            </Field>
            <div>
              <Button type="submit" disabled={!step.path || !step.from || !step.to || step.from === step.to || !!monthsError} loading={add.isPending}>
                Add step
              </Button>
            </div>
          </form>
        </Card>
      )}
    </div>
  );
}

export function CareerPathsPage() {
  const { can, canAny } = useAuth();
  const tabs = [
    { id: "mine", label: "My next steps" },
    ...(canAny(Perm.EMPLOYEES_READ_TEAM, Perm.PERFORMANCE_MANAGE, Perm.PERFORMANCE_READ_ALL) ? [{ id: "interests", label: "Interests" }] : []),
    ...(can(Perm.PERFORMANCE_MANAGE) ? [{ id: "manage", label: "Manage paths" }] : []),
  ];
  const [tab, setTab] = useState("mine");
  return (
    <div>
      <PageHeader title="Career paths" description="Where your role can lead, what each step expects, and how your own records compare. Guidance only." />
      <Tabs label="Career paths" tabs={tabs} active={tab} onChange={setTab} />
      {tab === "mine" && <MyCareer />}
      {tab === "interests" && <Interests />}
      {tab === "manage" && <ManagePaths />}
    </div>
  );
}
