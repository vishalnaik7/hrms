import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router";

import { downloadFile } from "@/api/client";
import { compensationApi, type CompProposal, type CycleStatus, type ProposalStatus } from "@/api/phase18";
import { ConfirmDialog, toast } from "@/components/feedback";
import { Badge, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select, StatTile, Textarea } from "@/components/ui";
import { useAuth } from "@/features/auth/AuthProvider";
import { formatDate, formatDateTime, formatMoney } from "@/utils/format";
import { Perm } from "@/utils/permissions";

import { errorText } from "./shared";

const CYCLE_TONE: Record<CycleStatus, "gray" | "indigo" | "amber" | "green" | "red"> = { draft: "gray", open: "indigo", closed: "amber", applied: "green", cancelled: "red" };
const PROPOSAL_TONE: Record<ProposalStatus, "gray" | "indigo" | "amber" | "green" | "red" | "blue"> = {
  draft: "gray",
  submitted: "indigo",
  approved: "green",
  rejected: "red",
  applied: "blue",
  withdrawn: "gray",
};

function NewCycle() {
  const qc = useQueryClient();
  const [name, setName] = useState("");
  const [effective, setEffective] = useState("");
  const [budget, setBudget] = useState("");
  const [minService, setMinService] = useState("");
  const [note, setNote] = useState("");
  const budgetError = budget && (Number(budget) < 0 || Number(budget) > 100) ? "Between 0 and 100" : undefined;
  const create = useMutation({
    mutationFn: () =>
      compensationApi.createCycle({
        name: name.trim(),
        effective_date: effective,
        budget_percent: budget || null,
        min_service_months: minService ? Number(minService) : null,
        note: note.trim() || null,
      }),
    onSuccess: () => {
      toast("Revision cycle created.");
      setName("");
      setEffective("");
      setBudget("");
      setMinService("");
      setNote("");
      void qc.invalidateQueries({ queryKey: ["comp-cycles"] });
    },
    onError: (e) => toast(errorText(e, "Could not create the cycle"), "error"),
  });
  return (
    <Card title="New revision cycle">
      <form
        className="grid gap-3 sm:grid-cols-2"
        onSubmit={(e) => {
          e.preventDefault();
          create.mutate();
        }}
      >
        <Field label="Name" htmlFor="cy-name" required hint="At least 3 characters">
          <Input id="cy-name" maxLength={150} value={name} onChange={(e) => setName(e.target.value)} />
        </Field>
        <Field label="Effective date" htmlFor="cy-eff" required>
          <Input id="cy-eff" type="date" value={effective} onChange={(e) => setEffective(e.target.value)} />
        </Field>
        <Field label="Budget (% of eligible monthly fixed pay)" htmlFor="cy-budget" error={budgetError}>
          <Input id="cy-budget" type="number" step="0.01" min={0} max={100} value={budget} aria-invalid={!!budgetError} onChange={(e) => setBudget(e.target.value)} />
        </Field>
        <Field label="Minimum service (months)" htmlFor="cy-svc">
          <Input id="cy-svc" type="number" min={0} max={600} value={minService} onChange={(e) => setMinService(e.target.value)} />
        </Field>
        <Field label="Note" htmlFor="cy-note" className="sm:col-span-2">
          <Input id="cy-note" maxLength={1000} value={note} onChange={(e) => setNote(e.target.value)} />
        </Field>
        <div>
          <Button type="submit" loading={create.isPending} disabled={name.trim().length < 3 || !effective || !!budgetError}>
            Create cycle
          </Button>
        </div>
      </form>
    </Card>
  );
}

/** Compensation revision cycles (Phase 18). Salary changes happen only after an authorised approval. */
export function CompensationPage() {
  const { can } = useAuth();
  const cycles = useQuery({ queryKey: ["comp-cycles"], queryFn: () => compensationApi.cycles() });
  return (
    <div className="space-y-6">
      <PageHeader title="Compensation revisions" description="Plan salary revisions in cycles. Every revision needs approval by someone other than the proposer before it takes effect." />
      <Card title="Cycles">
        {cycles.isLoading ? (
          <LoadingState />
        ) : cycles.isError ? (
          <ErrorState error={cycles.error} onRetry={() => void cycles.refetch()} />
        ) : !cycles.data?.items.length ? (
          <EmptyState title="No revision cycles yet" />
        ) : (
          <ul className="divide-y divide-slate-100 text-sm">
            {cycles.data.items.map((c) => (
              <li key={c.id} className="flex flex-wrap items-center gap-2 py-2.5">
                <Link className="font-medium text-brand-700 hover:underline" to={`/compensation/cycles/${c.id}`}>
                  {c.name}
                </Link>
                <Badge tone={CYCLE_TONE[c.status]}>{c.status}</Badge>
                <span className="text-slate-500">effective {formatDate(c.effective_date)}</span>
                <span className="ml-auto text-xs text-slate-500">
                  {Object.entries(c.proposal_counts)
                    .map(([k, v]) => `${v} ${k}`)
                    .join(" · ") || "No proposals"}
                </span>
              </li>
            ))}
          </ul>
        )}
      </Card>
      {can(Perm.COMPENSATION_MANAGE) && <NewCycle />}
    </div>
  );
}

function ProposeDialog({ cycleId, employee, onClose }: { cycleId: string; employee: { id: string; name: string; current: string | null }; onClose: () => void }) {
  const qc = useQueryClient();
  const [type, setType] = useState<"percent" | "fixed">("percent");
  const [value, setValue] = useState("");
  const [why, setWhy] = useState("");
  const n = Number(value);
  const valueError = !value ? undefined : type === "percent" ? (n < -50 || n > 200 ? "Between -50 and 200" : undefined) : n <= 0 ? "Must be more than 0" : undefined;
  const save = useMutation({
    mutationFn: () => compensationApi.propose(cycleId, { employee_id: employee.id, change_type: type, change_value: value, justification: why.trim() || null }),
    onSuccess: () => {
      toast("Proposal saved as a draft.");
      void qc.invalidateQueries({ queryKey: ["comp-cycle", cycleId] });
      onClose();
    },
    onError: (e) => toast(errorText(e, "Could not save the proposal"), "error"),
  });
  return (
    <ConfirmDialog title={`Propose a revision for ${employee.name}`} confirmLabel="Save draft" tone="primary" busy={save.isPending} onConfirm={() => !valueError && value && save.mutate()} onCancel={onClose}>
      <p className="mb-3">Current monthly fixed pay: {employee.current ?? "—"}</p>
      <div className="grid gap-3">
        <Field label="Change" htmlFor="pp-type">
          <Select id="pp-type" value={type} onChange={(e) => setType(e.target.value as "percent" | "fixed")}>
            <option value="percent">Percentage change</option>
            <option value="fixed">New monthly fixed pay</option>
          </Select>
        </Field>
        <Field label={type === "percent" ? "Change (%)" : "New monthly fixed pay"} htmlFor="pp-val" required error={valueError}>
          <Input id="pp-val" type="number" step="0.01" value={value} aria-invalid={!!valueError} onChange={(e) => setValue(e.target.value)} />
        </Field>
        <Field label="Justification" htmlFor="pp-why" hint="Required before submitting for approval">
          <Textarea id="pp-why" rows={2} maxLength={1000} value={why} onChange={(e) => setWhy(e.target.value)} />
        </Field>
      </div>
    </ConfirmDialog>
  );
}

function ProposalRow({ p, cycleId, cycleOpen }: { p: CompProposal; cycleId: string; cycleOpen: boolean }) {
  const { can, user } = useAuth();
  const qc = useQueryClient();
  const [comment, setComment] = useState("");
  const refresh = () => void qc.invalidateQueries({ queryKey: ["comp-cycle", cycleId] });
  const act = useMutation({
    mutationFn: (a: "submit" | "withdraw" | "approve" | "reject" | "revise") =>
      a === "submit"
        ? compensationApi.submit(p.id)
        : a === "withdraw"
          ? compensationApi.withdraw(p.id)
          : a === "revise"
            ? compensationApi.updateProposal(p.id, { justification: comment.trim() || p.justification, version: p.version })
            : compensationApi.decide(p.id, a === "approve", comment.trim() || null),
    onSuccess: (r) => {
      toast(`Proposal ${r.status}.`);
      setComment("");
      refresh();
    },
    onError: (e) => toast(errorText(e, "Could not update the proposal"), "error"),
  });
  const manage = can(Perm.COMPENSATION_MANAGE);
  const ownProposal = p.proposed_by === user?.id;
  const canDecide = can(Perm.COMPENSATION_APPROVE) && p.status === "submitted" && !ownProposal && p.employee?.id !== user?.employee?.id;
  return (
    <li className="space-y-2 py-3 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">{p.employee?.name ?? "—"}</span>
        <span className="text-slate-500">{p.employee?.employee_code}</span>
        <Badge tone={PROPOSAL_TONE[p.status]}>{p.status}</Badge>
        <span className="ml-auto tabular-nums">
          {formatMoney(p.current_monthly, p.currency)} → <span className="font-semibold">{formatMoney(p.proposed_monthly, p.currency)}</span>
          {p.increase_percent && <span className="text-slate-500"> ({p.increase_percent}%)</span>}
        </span>
      </div>
      {p.justification && <p className="text-slate-600">{p.justification}</p>}
      {p.decision_comment && (
        <p className="text-xs text-slate-500">
          Decision note: {p.decision_comment} · {formatDateTime(p.decided_at)}
        </p>
      )}
      <div className="flex flex-wrap items-end gap-2">
        {manage && cycleOpen && p.status === "draft" && (
          <Button variant="secondary" loading={act.isPending} disabled={!p.justification} onClick={() => act.mutate("submit")}>
            Submit for approval
          </Button>
        )}
        {manage && cycleOpen && p.status === "rejected" && (
          <>
            <Field label="Revised justification" htmlFor={`rj-${p.id}`}>
              <Input id={`rj-${p.id}`} maxLength={1000} value={comment} onChange={(e) => setComment(e.target.value)} />
            </Field>
            <Button variant="secondary" onClick={() => act.mutate("revise")}>
              Revise as draft
            </Button>
          </>
        )}
        {manage && ["draft", "submitted", "rejected"].includes(p.status) && (
          <Button variant="ghost" onClick={() => act.mutate("withdraw")}>
            Withdraw
          </Button>
        )}
        {canDecide && (
          <>
            <Field label="Decision note" htmlFor={`dc-${p.id}`} hint="Required to reject">
              <Input id={`dc-${p.id}`} maxLength={1000} value={comment} onChange={(e) => setComment(e.target.value)} />
            </Field>
            <Button variant="secondary" disabled={!comment.trim()} onClick={() => act.mutate("reject")}>
              Reject
            </Button>
            <Button loading={act.isPending} onClick={() => act.mutate("approve")}>
              Approve
            </Button>
          </>
        )}
        {p.status === "submitted" && ownProposal && <span className="text-xs text-slate-500">Awaiting approval by another approver.</span>}
        {p.has_letter && (
          <Button variant="ghost" onClick={() => void downloadFile(compensationApi.letterPath(p.id), `revision-letter-${p.employee?.employee_code ?? p.id}.pdf`)}>
            Letter (PDF)
          </Button>
        )}
      </div>
    </li>
  );
}

export function CompensationCyclePage() {
  const { id = "" } = useParams();
  const { can } = useAuth();
  const qc = useQueryClient();
  const manage = can(Perm.COMPENSATION_MANAGE);
  const cycle = useQuery({ queryKey: ["comp-cycle", id, "cycle"], queryFn: () => compensationApi.cycle(id) });
  const budget = useQuery({ queryKey: ["comp-cycle", id, "budget"], queryFn: () => compensationApi.budget(id) });
  const proposals = useQuery({ queryKey: ["comp-cycle", id, "proposals"], queryFn: () => compensationApi.proposals(id) });
  const [q, setQ] = useState("");
  const eligible = useQuery({ queryKey: ["comp-cycle", id, "eligible", q], queryFn: () => compensationApi.eligible(id, { q: q.trim() || undefined }), enabled: manage });
  const [proposing, setProposing] = useState<{ id: string; name: string; current: string | null } | null>(null);
  const [confirmApply, setConfirmApply] = useState(false);
  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ["comp-cycle", id] });
    void qc.invalidateQueries({ queryKey: ["comp-cycles"] });
  };
  const transition = useMutation({
    mutationFn: (to: "open" | "closed" | "cancelled") => compensationApi.transition(id, to),
    onSuccess: (c) => {
      toast(`Cycle ${c.status}.`);
      refresh();
    },
    onError: (e) => toast(errorText(e, "Could not change the cycle"), "error"),
  });
  const apply = useMutation({
    mutationFn: () => compensationApi.apply(id),
    onSuccess: () => {
      toast("Approved revisions applied as new salary configurations.");
      setConfirmApply(false);
      refresh();
    },
    onError: (e) => {
      toast(errorText(e, "Could not apply the cycle"), "error");
      setConfirmApply(false);
    },
  });
  if (cycle.isLoading) return <LoadingState />;
  if (cycle.isError) return <ErrorState error={cycle.error} onRetry={() => void cycle.refetch()} />;
  const c = cycle.data!;
  return (
    <div className="space-y-6">
      <PageHeader
        title={c.name}
        description={
          <>
            <Badge tone={CYCLE_TONE[c.status]}>{c.status}</Badge> Effective {formatDate(c.effective_date)} · <Link className="text-brand-700 underline" to="/compensation">All cycles</Link>
          </>
        }
        actions={
          manage && (
            <>
              {c.status === "draft" && <Button onClick={() => transition.mutate("open")}>Open for proposals</Button>}
              {c.status === "open" && (
                <Button variant="secondary" onClick={() => transition.mutate("closed")}>
                  Close proposals
                </Button>
              )}
              {(c.status === "open" || c.status === "closed") && <Button onClick={() => setConfirmApply(true)}>Apply approved revisions</Button>}
              {["draft", "open", "closed"].includes(c.status) && (
                <Button variant="ghost" onClick={() => transition.mutate("cancelled")}>
                  Cancel cycle
                </Button>
              )}
            </>
          )
        }
      />
      {budget.data && (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <StatTile label="Eligible monthly fixed pay" value={formatMoney(budget.data.eligible_monthly_total, budget.data.currency)} />
          <StatTile label="Budget per month" value={budget.data.budget_monthly ? formatMoney(budget.data.budget_monthly, budget.data.currency) : "No budget set"} hint={budget.data.budget_percent ? `${budget.data.budget_percent}%` : undefined} />
          <StatTile label="Proposed increase per month" value={formatMoney(budget.data.proposed_increase_monthly, budget.data.currency)} hint={budget.data.over_budget ? "Over budget" : undefined} />
          <StatTile label="Approved increase per month" value={formatMoney(budget.data.approved_increase_monthly, budget.data.currency)} />
        </div>
      )}
      <Card title="Proposals">
        {proposals.isLoading ? (
          <LoadingState />
        ) : proposals.isError ? (
          <ErrorState error={proposals.error} />
        ) : !proposals.data?.items.length ? (
          <EmptyState title="No proposals yet" description={manage ? "Propose revisions for eligible employees below." : undefined} />
        ) : (
          <ul className="divide-y divide-slate-100">
            {proposals.data.items.map((p) => (
              <ProposalRow key={p.id} p={p} cycleId={id} cycleOpen={c.status === "open"} />
            ))}
          </ul>
        )}
      </Card>
      {manage && ["draft", "open"].includes(c.status) && (
        <Card title="Eligible employees">
          <Field label="Search" htmlFor="el-q" className="mb-3 max-w-sm">
            <Input id="el-q" value={q} onChange={(e) => setQ(e.target.value)} />
          </Field>
          {eligible.isLoading ? (
            <LoadingState />
          ) : eligible.isError ? (
            <ErrorState error={eligible.error} />
          ) : !eligible.data?.items.length ? (
            <EmptyState title="No eligible employees" description="Check the cycle's department, designation, employment type and service filters." />
          ) : (
            <ul className="divide-y divide-slate-100 text-sm">
              {eligible.data.items.map((e) => (
                <li key={e.employee_id} className="flex flex-wrap items-center gap-2 py-2">
                  <span className="font-medium">{e.name}</span>
                  <span className="text-slate-500">{e.employee_code}</span>
                  <span className="ml-auto tabular-nums">{e.current_monthly ? formatMoney(e.current_monthly, c.currency) : "No salary set"}</span>
                  {e.has_proposal ? (
                    <Badge tone="indigo">Proposed</Badge>
                  ) : (
                    <Button variant="secondary" disabled={!e.has_salary} onClick={() => setProposing({ id: e.employee_id, name: e.name, current: e.current_monthly })}>
                      Propose
                    </Button>
                  )}
                </li>
              ))}
            </ul>
          )}
        </Card>
      )}
      {proposing && <ProposeDialog cycleId={id} employee={proposing} onClose={() => setProposing(null)} />}
      {confirmApply && (
        <ConfirmDialog title="Apply approved revisions?" confirmLabel="Apply" tone="primary" busy={apply.isPending} onConfirm={() => apply.mutate()} onCancel={() => setConfirmApply(false)}>
          Each approved proposal becomes a new salary configuration effective {formatDate(c.effective_date)}, and a revision letter is issued. Payroll
          runs already processed are not changed. Drafts and rejected proposals are withdrawn.
        </ConfirmDialog>
      )}
    </div>
  );
}

/** An employee's own salary revision letters. */
export function MyRevisionLettersPage() {
  const letters = useQuery({ queryKey: ["my-revision-letters"], queryFn: compensationApi.myLetters });
  return (
    <div className="space-y-6">
      <PageHeader title="Salary revision letters" description="Letters for revisions that have taken effect." />
      <Card>
        {letters.isLoading ? (
          <LoadingState />
        ) : letters.isError ? (
          <ErrorState error={letters.error} onRetry={() => void letters.refetch()} />
        ) : !letters.data?.length ? (
          <EmptyState title="No revision letters yet" />
        ) : (
          <ul className="divide-y divide-slate-100 text-sm">
            {letters.data.map((l) => (
              <li key={l.proposal_id} className="flex flex-wrap items-center justify-between gap-2 py-2">
                <span>
                  <span className="font-medium">{l.cycle ?? "Salary revision"}</span> · effective {formatDate(l.effective_date)}
                  <span className="block text-xs text-slate-500">Issued {formatDate(l.issued_on)}</span>
                </span>
                <Button
                  variant="secondary"
                  onClick={() =>
                    void downloadFile(compensationApi.letterPath(l.proposal_id), `revision-letter-${l.effective_date ?? l.proposal_id}.pdf`).catch((e: unknown) =>
                      toast(errorText(e, "Could not download"), "error"),
                    )
                  }
                >
                  Download PDF
                </Button>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  );
}
