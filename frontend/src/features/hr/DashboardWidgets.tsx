import { AlertTriangle, CheckCircle2, Circle, Megaphone } from "lucide-react";
import { Link } from "react-router";

import { Card, StatTile } from "@/components/ui";
import { Skeleton, toast } from "@/components/feedback";
import { errorMessage } from "@/features/admin/components";
import { useAuth } from "@/features/auth/AuthProvider";
import { useEntitlements } from "@/features/entitlements/EntitlementGate";
import { useAnnouncements, useChecklistActions, useChecklistReport, useDocumentReport, useHeadcount, useMyTasks } from "@/features/hr/hooks";
import type { MyTask } from "@/types/api";
import { formatDate, formatDateTime } from "@/utils/format";
import { Perm } from "@/utils/permissions";

function useAllowed() {
  const ents = useEntitlements();
  return new Set((ents.data ?? []).filter((e) => e.allowed).map((e) => e.feature_key));
}

/** HR KPIs from the report endpoints (real data only; hidden without reports access). */
export function HrKpis() {
  const { can } = useAuth();
  const allowed = useAllowed();
  const enabled = can(Perm.REPORTS_READ) && allowed.has("core.basic_hr_reports");
  const headcount = useHeadcount({}, enabled);
  const onboarding = useChecklistReport("onboarding", { page: 1 }, enabled);
  const offboarding = useChecklistReport("offboarding", { page: 1 }, enabled);
  const documents = useDocumentReport(1, enabled);
  if (!enabled) return null;
  const active = headcount.data?.by_status.find((b) => b.label === "active")?.count ?? 0;
  const docPct = documents.data && documents.data.employees ? Math.round((documents.data.complete_employees / documents.data.employees) * 100) : null;
  const tiles = [
    { label: "Total employees", value: headcount.data?.total, to: "/employees" },
    { label: "Active employees", value: active, to: "/employees?status=active" },
    { label: "Open onboarding", value: onboarding.data?.open_records, hint: onboarding.data?.overdue_tasks ? `${onboarding.data.overdue_tasks} overdue tasks` : undefined, to: "/onboarding" },
    { label: "Open offboarding", value: offboarding.data?.open_records, to: "/offboarding" },
    { label: "Required documents complete", value: docPct == null ? "—" : `${docPct}%`, to: "/reports" },
  ];
  return (
    <section aria-labelledby="hr-kpi-heading" className="space-y-4">
      <h2 id="hr-kpi-heading" className="text-base font-semibold text-slate-900">
        HR at a glance
      </h2>
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-5">
        {tiles.map((t) =>
          t.value === undefined ? (
            <Skeleton key={t.label} className="h-28" />
          ) : (
            <Link key={t.label} to={t.to} className="block rounded-xl focus-visible:outline-2">
              <StatTile label={t.label} value={t.value} hint={t.hint} />
            </Link>
          ),
        )}
      </div>
    </section>
  );
}

function TaskRow({ task }: { task: MyTask }) {
  const { updateTask } = useChecklistActions(task.kind);
  return (
    <li className="flex items-start gap-3 py-2.5">
      <button
        type="button"
        aria-label={`Mark “${task.title}” done`}
        disabled={updateTask.isPending}
        onClick={() =>
          updateTask
            .mutateAsync({ taskId: task.id, status: "completed" })
            .then(() => toast("Task completed."))
            .catch((e) => toast(errorMessage(e, "Could not complete the task"), "error"))
        }
        className="mt-0.5 text-slate-400 hover:text-success"
      >
        {updateTask.isSuccess ? <CheckCircle2 className="size-5 text-success" aria-hidden="true" /> : <Circle className="size-5" aria-hidden="true" />}
      </button>
      <div className="min-w-0 flex-1 text-sm">
        <Link to={`/${task.kind}/${task.record_id}`} className="font-medium text-slate-900 hover:text-brand-800">
          {task.title}
        </Link>
        <p className="text-xs text-slate-500">
          {task.kind === "onboarding" ? "Onboarding" : "Offboarding"} · {task.employee.full_name}
          {task.due_date && (
            <span className={task.overdue ? "font-medium text-warning" : undefined}>
              {" "}
              · {task.overdue ? (
                <>
                  <AlertTriangle className="inline size-3" aria-hidden="true" /> overdue since
                </>
              ) : (
                "due"
              )}{" "}
              {formatDate(task.due_date)}
            </span>
          )}
        </p>
      </div>
    </li>
  );
}

/** Onboarding/offboarding tasks assigned to the signed-in user. */
export function MyTasksCard() {
  const allowed = useAllowed();
  const enabled = allowed.has("core.onboarding") || allowed.has("core.offboarding");
  const tasks = useMyTasks(enabled);
  if (!enabled || !tasks.data?.length) return null;
  return (
    <Card title={`My tasks (${tasks.data.length})`}>
      <ul className="divide-y divide-slate-100">
        {tasks.data.slice(0, 8).map((t) => (
          <TaskRow key={t.id} task={t} />
        ))}
      </ul>
    </Card>
  );
}

export function LatestAnnouncements() {
  const { user } = useAuth();
  const allowed = useAllowed();
  const enabled = allowed.has("core.announcements");
  const list = useAnnouncements({ status: "published", page: 1, page_size: 3 }, enabled);
  if (!enabled || !list.data?.items.length) return null;
  return (
    <Card title="Announcements" actions={<Link to="/announcements" className="text-sm text-brand-700 hover:underline">All</Link>}>
      <ul className="space-y-4">
        {list.data.items.map((a) => (
          <li key={a.id}>
            <p className="flex items-center gap-2 text-sm font-medium text-slate-900">
              <Megaphone className="size-4 text-brand-700" aria-hidden="true" /> {a.title}
            </p>
            <p className="mt-1 line-clamp-2 text-sm text-slate-600">{a.body}</p>
            {a.published_at && <p className="mt-1 text-xs text-slate-400">{formatDateTime(a.published_at, user?.tenant?.timezone)}</p>}
          </li>
        ))}
      </ul>
    </Card>
  );
}
