import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, X } from "lucide-react";
import { useState } from "react";
import { Link, useSearchParams } from "react-router";

import { correctionsApi } from "@/api/ess";
import { attendanceApi, expensesApi, leaveApi, overtimeApi } from "@/api/time";
import { TableSkeleton, TabPanel, Tabs, toast, type TabItem } from "@/components/feedback";
import { Button, Card, EmptyState, ErrorState, Field, Input, PageHeader } from "@/components/ui";
import { tableHeader } from "@/features/admin/components";
import { useAuth } from "@/features/auth/AuthProvider";
import { CLAIM_STATUS, DecisionDialog, SESSION_LABELS, StatusBadge, formatAmount, formatMinutes, formatTime } from "@/features/time/shared";
import { formatDate, formatDateTime } from "@/utils/format";
import { Perm } from "@/utils/permissions";

type Decision = { id: string; approve: boolean; label: string; extra?: number } | null;

function Row({ who, what, when, onApprove, onReject, children }: {
  who: string;
  what: React.ReactNode;
  when: string;
  onApprove: () => void;
  onReject: () => void;
  children?: React.ReactNode;
}) {
  return (
    <tr>
      <td className="px-4 py-3 font-medium text-slate-900">{who}</td>
      <td className="px-4 py-3 text-slate-700">{what}</td>
      <td className="px-4 py-3 text-xs text-slate-500">{when}</td>
      <td className="px-4 py-3">
        <div className="flex justify-end gap-2">
          {children}
          <Button variant="secondary" onClick={onReject} aria-label={`Reject ${who}`}>
            <X className="size-4" aria-hidden="true" /> Reject
          </Button>
          <Button onClick={onApprove} aria-label={`Approve ${who}`}>
            <Check className="size-4" aria-hidden="true" /> Approve
          </Button>
        </div>
      </td>
    </tr>
  );
}

function Table({ children }: { children: React.ReactNode }) {
  return (
    <div className="overflow-x-auto">
      <table className="min-w-full divide-y divide-slate-200 text-sm">
        <thead className="bg-slate-50">
          <tr>
            <th scope="col" className={tableHeader}>Employee</th>
            <th scope="col" className={tableHeader}>Request</th>
            <th scope="col" className={tableHeader}>Submitted</th>
            <th scope="col" className={tableHeader}><span className="sr-only">Decision</span></th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100 bg-white">{children}</tbody>
      </table>
    </div>
  );
}

function Pending<T extends { employee: { id: string } | null }>({
  query,
  render,
  empty,
}: {
  query: { isLoading: boolean; error: unknown; data?: { items: T[] }; refetch: () => unknown };
  render: (items: T[]) => React.ReactNode;
  empty: string;
}) {
  const { user } = useAuth();
  if (query.isLoading) return <TableSkeleton />;
  if (query.error) return <ErrorState error={query.error} onRetry={() => query.refetch()} />;
  // The lists include the reviewer's own requests (visible to them), which they cannot decide.
  const items = (query.data?.items ?? []).filter((i) => !user?.employee || i.employee?.id !== user.employee.id);
  if (!items.length) return <EmptyState title={empty} />;
  return <>{render(items)}</>;
}

function LeaveApprovals() {
  const qc = useQueryClient();
  const [decision, setDecision] = useState<Decision>(null);
  const list = useQuery({ queryKey: ["leave", "requests", "pending"], queryFn: () => leaveApi.requests({ status: "pending", page_size: 100 }) });
  return (
    <Card className="overflow-hidden [&>div]:p-0">
      <Pending
        query={list}
        empty="No leave requests are waiting for you"
        render={(items) => (
          <Table>
            {items.map((r) => (
              <Row
                key={r.id}
                who={r.employee?.full_name ?? ""}
                when={formatDateTime(r.created_at)}
                onApprove={() => setDecision({ id: r.id, approve: true, label: r.employee?.full_name ?? "" })}
                onReject={() => setDecision({ id: r.id, approve: false, label: r.employee?.full_name ?? "" })}
                what={
                  <>
                    <span className="font-medium">{r.leave_type?.name}</span> · {formatDate(r.start_date)}
                    {r.end_date !== r.start_date && ` – ${formatDate(r.end_date)}`} · {r.days} day(s)
                    {r.start_session !== "full" && ` (${SESSION_LABELS[r.start_session]})`}
                    {r.reason && <p className="text-xs text-slate-500">“{r.reason}”</p>}
                  </>
                }
              />
            ))}
          </Table>
        )}
      />
      {decision && (
        <DecisionDialog
          title={`${decision.approve ? "Approve" : "Reject"} leave for ${decision.label}`}
          approve={decision.approve}
          onClose={() => setDecision(null)}
          onSubmit={async (comment) => {
            await leaveApi.decide(decision.id, decision.approve, comment);
            toast(decision.approve ? "Leave approved." : "Leave rejected.");
            await qc.invalidateQueries({ queryKey: ["leave"] });
          }}
        />
      )}
    </Card>
  );
}

function CorrectionApprovals() {
  const qc = useQueryClient();
  const [decision, setDecision] = useState<Decision>(null);
  const list = useQuery({ queryKey: ["attendance", "corrections", "pending"], queryFn: () => attendanceApi.corrections({ status: "pending" }) });
  return (
    <Card className="overflow-hidden [&>div]:p-0">
      <Pending
        query={list}
        empty="No attendance corrections are waiting for you"
        render={(items) => (
          <Table>
            {items.map((c) => (
              <Row
                key={c.id}
                who={c.employee?.full_name ?? ""}
                when={formatDateTime(c.created_at)}
                onApprove={() => setDecision({ id: c.id, approve: true, label: c.employee?.full_name ?? "" })}
                onReject={() => setDecision({ id: c.id, approve: false, label: c.employee?.full_name ?? "" })}
                what={
                  <>
                    <span className="font-medium">{formatDate(c.work_date)}</span>
                    {c.requested_in && ` · in ${formatTime(c.requested_in)}`}
                    {c.requested_out && ` · out ${formatTime(c.requested_out)}`}
                    <p className="text-xs text-slate-500">
                      Was: {c.original.punches?.length ? c.original.punches.map((p) => `${p.kind} ${formatTime(p.at)}`).join(", ") : "no punches"} · “{c.reason}”
                    </p>
                  </>
                }
              />
            ))}
          </Table>
        )}
      />
      {decision && (
        <DecisionDialog
          title={`${decision.approve ? "Approve" : "Reject"} correction for ${decision.label}`}
          approve={decision.approve}
          onClose={() => setDecision(null)}
          onSubmit={async (comment) => {
            await attendanceApi.reviewCorrection(decision.id, decision.approve, comment);
            toast(decision.approve ? "Correction approved." : "Correction rejected.");
            await qc.invalidateQueries({ queryKey: ["attendance"] });
          }}
        />
      )}
    </Card>
  );
}

function OvertimeApprovals() {
  const qc = useQueryClient();
  const [decision, setDecision] = useState<Decision>(null);
  const [minutes, setMinutes] = useState("");
  const list = useQuery({ queryKey: ["overtime", "pending"], queryFn: () => overtimeApi.list({ status: "pending" }) });
  return (
    <Card className="overflow-hidden [&>div]:p-0">
      <Pending
        query={list}
        empty="No overtime claims are waiting for you"
        render={(items) => (
          <Table>
            {items.map((o) => (
              <Row
                key={o.id}
                who={o.employee?.full_name ?? ""}
                when={formatDateTime(o.created_at)}
                onApprove={() => (setMinutes(String(o.claimed_minutes)), setDecision({ id: o.id, approve: true, label: o.employee?.full_name ?? "", extra: o.claimed_minutes }))}
                onReject={() => setDecision({ id: o.id, approve: false, label: o.employee?.full_name ?? "" })}
                what={
                  <>
                    <span className="font-medium">{formatDate(o.work_date)}</span> · {formatMinutes(o.claimed_minutes)} claimed of {formatMinutes(o.eligible_minutes)} eligible
                    <p className="text-xs text-slate-500">“{o.reason}”</p>
                  </>
                }
              />
            ))}
          </Table>
        )}
      />
      {decision && (
        <DecisionDialog
          title={`${decision.approve ? "Approve" : "Reject"} overtime for ${decision.label}`}
          approve={decision.approve}
          onClose={() => setDecision(null)}
          extra={
            decision.approve && (
              <Field label="Approved minutes" htmlFor="ot-approved" hint={`At most ${decision.extra} (claimed).`}>
                <Input id="ot-approved" type="number" min={0} max={decision.extra} value={minutes} onChange={(e) => setMinutes(e.target.value)} />
              </Field>
            )
          }
          onSubmit={async (comment) => {
            await overtimeApi.decide(decision.id, { approve: decision.approve, approved_minutes: decision.approve ? Number(minutes) : null, comment });
            toast(decision.approve ? "Overtime approved." : "Overtime rejected.");
            await qc.invalidateQueries({ queryKey: ["overtime"] });
          }}
        />
      )}
    </Card>
  );
}

function ExpenseApprovals() {
  const qc = useQueryClient();
  const [decision, setDecision] = useState<Decision>(null);
  const submitted = useQuery({ queryKey: ["expenses", "claims", "review"], queryFn: async () => {
    const [a, b] = await Promise.all([expensesApi.claims({ status: "submitted" }), expensesApi.claims({ status: "under_review" })]);
    return { items: [...a.items, ...b.items] };
  } });
  const review = useMutation({
    mutationFn: (id: string) => expensesApi.decide(id, "start_review"),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["expenses"] }),
  });
  return (
    <Card className="overflow-hidden [&>div]:p-0">
      <Pending
        query={submitted}
        empty="No expense claims are waiting for you"
        render={(items) => (
          <Table>
            {items.map((c) => (
              <Row
                key={c.id}
                who={c.employee?.full_name ?? ""}
                when={formatDateTime(c.submitted_at)}
                onApprove={() => setDecision({ id: c.id, approve: true, label: c.number })}
                onReject={() => setDecision({ id: c.id, approve: false, label: c.number })}
                what={
                  <>
                    <Link to={`/expenses/${c.id}`} className="font-medium text-slate-900 hover:text-brand-800">
                      {c.number}: {c.title}
                    </Link>{" "}
                    · {formatAmount(c.total_amount, c.currency)} <StatusBadge map={CLAIM_STATUS} value={c.status} />
                  </>
                }
              >
                {c.status === "submitted" && (
                  <Button variant="ghost" onClick={() => review.mutate(c.id)}>
                    Start review
                  </Button>
                )}
              </Row>
            ))}
          </Table>
        )}
      />
      {decision && (
        <DecisionDialog
          title={`${decision.approve ? "Approve" : "Reject"} ${decision.label}`}
          approve={decision.approve}
          requireComment={!decision.approve}
          onClose={() => setDecision(null)}
          onSubmit={async (comment) => {
            await expensesApi.decide(decision.id, decision.approve ? "approve" : "reject", comment);
            toast(decision.approve ? "Claim approved. Reimbursement is recorded separately." : "Claim rejected.");
            await qc.invalidateQueries({ queryKey: ["expenses"] });
          }}
        />
      )}
    </Card>
  );
}

function ProfileCorrectionApprovals() {
  const qc = useQueryClient();
  const [decision, setDecision] = useState<Decision>(null);
  const list = useQuery({
    queryKey: ["profile-corrections", "pending"],
    queryFn: async () => ({ items: await correctionsApi.list("pending") }),
  });
  return (
    <Card className="overflow-hidden [&>div]:p-0">
      <Pending
        query={list}
        empty="No profile corrections are waiting"
        render={(items) => (
          <Table>
            {items.map((c) => (
              <Row
                key={c.id}
                who={c.employee?.full_name ?? ""}
                when={formatDateTime(c.created_at)}
                onApprove={() => setDecision({ id: c.id, approve: true, label: c.employee?.full_name ?? "" })}
                onReject={() => setDecision({ id: c.id, approve: false, label: c.employee?.full_name ?? "" })}
                what={
                  <>
                    <span className="font-medium">{c.field_label}</span>: {c.current_label ?? "—"} → {c.requested_label ?? "—"}
                    <p className="text-xs text-slate-500">“{c.reason}”</p>
                  </>
                }
              />
            ))}
          </Table>
        )}
      />
      {decision && (
        <DecisionDialog
          title={`${decision.approve ? "Approve" : "Reject"} correction for ${decision.label}`}
          approve={decision.approve}
          requireComment={!decision.approve}
          extra={decision.approve && <p className="text-sm text-slate-600">Approving changes the official employee record immediately.</p>}
          onClose={() => setDecision(null)}
          onSubmit={async (comment) => {
            await correctionsApi.decide(decision.id, decision.approve, comment);
            toast(decision.approve ? "Record updated." : "Correction rejected.");
            await qc.invalidateQueries({ queryKey: ["profile-corrections"] });
          }}
        />
      )}
    </Card>
  );
}

export function ApprovalsPage() {
  const { can } = useAuth();
  const [params, setParams] = useSearchParams();
  const tabs: TabItem[] = [
    ...(can(Perm.LEAVE_APPROVE) ? [{ id: "leave", label: "Leave" }] : []),
    ...(can(Perm.ATTENDANCE_CORRECT) ? [{ id: "corrections", label: "Attendance corrections" }] : []),
    ...(can(Perm.OVERTIME_APPROVE) ? [{ id: "overtime", label: "Overtime" }] : []),
    ...(can(Perm.EXPENSES_APPROVE) ? [{ id: "expenses", label: "Expenses" }] : []),
    ...(can(Perm.PROFILE_CORRECTION_REVIEW) ? [{ id: "profile", label: "Profile corrections" }] : []),
  ];
  const active = tabs.find((t) => t.id === params.get("tab"))?.id ?? tabs[0]?.id ?? "leave";
  return (
    <>
      <PageHeader title="Approvals" description="Requests from people you can approve for. You never see your own requests here." />
      <Tabs tabs={tabs} active={active} onChange={(id) => setParams({ tab: id }, { replace: true })} label="Approval types" />
      <TabPanel id={active}>
        {active === "leave" && <LeaveApprovals />}
        {active === "corrections" && <CorrectionApprovals />}
        {active === "overtime" && <OvertimeApprovals />}
        {active === "expenses" && <ExpenseApprovals />}
        {active === "profile" && <ProfileCorrectionApprovals />}
      </TabPanel>
    </>
  );
}
