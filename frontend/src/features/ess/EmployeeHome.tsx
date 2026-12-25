import { useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { CalendarDays, Clock, FileText, Folder, Inbox, LogIn, LogOut, Megaphone, Wallet } from "lucide-react";
import type { ReactNode } from "react";
import { Link } from "react-router";

import { meApi } from "@/api/ess";
import { Skeleton, toast } from "@/components/feedback";
import { Badge, Button, ErrorState } from "@/components/ui";
import { usePunch } from "@/features/strength/VerifiedPunch";
import { ATTENDANCE_STATUS, StatusBadge, formatAmount, formatMinutes, formatTime } from "@/features/time/shared";
import type { MyDashboard, SectionReason } from "@/types/ess";
import type { AttendanceStatus } from "@/types/time";
import { formatDate } from "@/utils/format";

const REASONS: Record<Exclude<SectionReason, null>, string> = {
  not_in_plan: "Not included in your company's plan.",
  no_permission: "Not available for your role.",
  no_employee_record: "Your account is not linked to an employee record.",
  not_configured: "Not set up by your company yet.",
};

export function useMyDashboard(enabled = true) {
  return useQuery({ queryKey: ["me", "dashboard"], queryFn: meApi.dashboard, enabled, staleTime: 30_000 });
}

function Tile({ title, icon: Icon, link, linkLabel, children, className }: {
  title: string;
  icon: typeof Clock;
  link?: string;
  linkLabel?: string;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={clsx("flex flex-col rounded-xl bg-white p-5 shadow-xs ring-1 ring-slate-200", className)} aria-label={title}>
      <header className="mb-3 flex items-center justify-between gap-2">
        <h2 className="flex items-center gap-2 text-sm font-semibold text-slate-900">
          <Icon className="size-4 text-brand-700" aria-hidden="true" /> {title}
        </h2>
        {link && (
          <Link to={link} className="text-sm font-medium text-brand-700 hover:text-brand-800">
            {linkLabel ?? "Open"}
          </Link>
        )}
      </header>
      <div className="flex-1 text-sm text-slate-700">{children}</div>
    </section>
  );
}

function Unavailable({ reason }: { reason: SectionReason }) {
  return <p className="text-slate-500">{reason ? REASONS[reason] : "Not available."}</p>;
}

function AttendanceTile({ data }: { data: MyDashboard["attendance"] }) {
  const qc = useQueryClient();
  const punch = usePunch((_d, kind) => {
    qc.invalidateQueries({ queryKey: ["me", "dashboard"] });
    qc.invalidateQueries({ queryKey: ["attendance"] });
    toast(kind === "in" ? "Clocked in." : "Clocked out.");
  });
  return (
    <>
    <Tile title="Today" icon={Clock} link="/attendance" linkLabel="History">
      {!data.available ? (
        <Unavailable reason={data.reason} />
      ) : (
        <div className="space-y-3">
          <p className="flex flex-wrap items-center gap-2">
            {data.status ? (
              <StatusBadge map={ATTENDANCE_STATUS} value={data.status as AttendanceStatus} />
            ) : (
              <Badge>{data.day_type === "working" ? "Not clocked in" : data.day_type === "holiday" ? "Holiday" : "Day off"}</Badge>
            )}
            {data.first_in && (
              <span>
                In {formatTime(data.first_in, data.time_zone ?? undefined)}
                {data.last_out && ` · out ${formatTime(data.last_out, data.time_zone ?? undefined)}`}
              </span>
            )}
          </p>
          {data.worked_minutes > 0 && <p className="text-slate-600">Worked {formatMinutes(data.worked_minutes)}</p>}
          {data.can_clock_in ? (
            <Button className="min-h-11 w-full sm:w-auto" onClick={() => punch.start("in")} loading={punch.isPending}>
              <LogIn className="size-4" aria-hidden="true" /> Clock in
            </Button>
          ) : data.can_clock_out ? (
            <Button variant="secondary" className="min-h-11 w-full sm:w-auto" onClick={() => punch.start("out")} loading={punch.isPending}>
              <LogOut className="size-4" aria-hidden="true" /> Clock out
            </Button>
          ) : null}
        </div>
      )}
    </Tile>
    {punch.element}
    </>
  );
}

export function EmployeeHome() {
  const dashboard = useMyDashboard();
  if (dashboard.isLoading)
    return (
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3" aria-busy="true" aria-label="Loading your dashboard">
        {Array.from({ length: 6 }, (_, i) => (
          <Skeleton key={i} className="h-40 rounded-xl" />
        ))}
      </div>
    );
  if (dashboard.error || !dashboard.data) return <ErrorState error={dashboard.error} onRetry={() => dashboard.refetch()} />;
  const d = dashboard.data;
  if (!d.has_employee_record) return null;
  const w = d.welcome!;
  const r = d.requests;
  const openRequests = r.attendance_corrections + r.leave + r.overtime + r.expenses + r.profile_corrections;
  return (
    <section aria-labelledby="ess-heading" className="space-y-4">
      <h2 id="ess-heading" className="sr-only">
        My workspace
      </h2>
      <div className="rounded-xl bg-brand-50 p-5 ring-1 ring-brand-200">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <p className="text-lg font-semibold text-slate-900">{w.full_name}</p>
            <p className="text-sm text-slate-600">
              {[w.designation, w.department].filter(Boolean).join(" · ") || w.employee_code}
              {w.manager && ` · reports to ${w.manager.full_name}`}
            </p>
          </div>
          <div className="min-w-48">
            <div className="flex items-center justify-between text-sm">
              <span className="text-slate-600">Profile complete</span>
              <span className="font-semibold text-slate-900 tabular-nums">{w.profile_completion}%</span>
            </div>
            <div className="mt-1 h-2 overflow-hidden rounded-full bg-white" role="progressbar" aria-valuenow={w.profile_completion} aria-valuemin={0} aria-valuemax={100} aria-label="Profile completion">
              <div className="h-full rounded-full bg-brand-500" style={{ width: `${w.profile_completion}%` }} />
            </div>
            {w.missing.length > 0 && (
              <Link to="/profile" className="mt-1 block text-xs font-medium text-brand-700 hover:text-brand-800">
                Missing: {w.missing.slice(0, 3).join(", ")}
                {w.missing.length > 3 && ` +${w.missing.length - 3}`}
              </Link>
            )}
          </div>
        </div>
      </div>
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
        <AttendanceTile data={d.attendance} />
        <Tile title="Leave" icon={CalendarDays} link="/leave" linkLabel="Request leave">
          {!d.leave.available ? (
            <Unavailable reason={d.leave.reason} />
          ) : (
            <div className="space-y-2">
              <ul className="space-y-1">
                {d.leave.balances.slice(0, 4).map((b) => (
                  <li key={b.leave_type} className="flex justify-between">
                    <span>{b.leave_type}</span>
                    <span className="font-medium tabular-nums">{b.available} days</span>
                  </li>
                ))}
              </ul>
              {d.leave.pending_requests > 0 && <p className="text-warning">{d.leave.pending_requests} request(s) waiting for approval</p>}
              {d.leave.upcoming[0] && (
                <p className="text-slate-600">
                  Next: {d.leave.upcoming[0].leave_type}, {formatDate(d.leave.upcoming[0].start_date)}
                </p>
              )}
            </div>
          )}
        </Tile>
        <Tile title="Pay" icon={Wallet} link="/payslips" linkLabel="Payslips">
          {!d.payroll.available ? (
            <Unavailable reason={d.payroll.reason} />
          ) : d.payroll.payslip_id ? (
            <div className="space-y-1">
              <p className="text-slate-600">{d.payroll.period_name}</p>
              <p className="text-2xl font-semibold text-slate-900 tabular-nums">{formatAmount(d.payroll.net, d.payroll.currency ?? "INR")}</p>
              <p className="text-xs text-slate-500">
                Pay date {formatDate(d.payroll.pay_date)} · {d.payroll.payment_status === "paid" ? "recorded as paid" : "not yet recorded as paid"}
              </p>
              <Link to={`/payslips/${d.payroll.payslip_id}`} className="text-sm font-medium text-brand-700 hover:text-brand-800">
                View payslip
              </Link>
            </div>
          ) : (
            <p className="text-slate-500">No payslips yet. They appear once payroll for a period is approved.</p>
          )}
        </Tile>
        <Tile title="Documents" icon={Folder} link="/profile?tab=documents" linkLabel="My documents">
          {!d.documents.available ? (
            <Unavailable reason={d.documents.reason} />
          ) : (
            <div className="space-y-2">
              {d.documents.required_total > 0 && (
                <p className={d.documents.missing_required.length ? "text-warning" : "text-success"}>
                  {d.documents.required_done} of {d.documents.required_total} required documents
                  {d.documents.missing_required.length > 0 && ` · missing ${d.documents.missing_required.join(", ")}`}
                </p>
              )}
              {d.documents.recent.length ? (
                <ul className="space-y-1">
                  {d.documents.recent.map((doc) => (
                    <li key={doc.id} className="flex justify-between gap-2">
                      <span className="truncate">{doc.title}</span>
                      <span className="shrink-0 text-xs text-slate-500">{formatDate(doc.uploaded_at)}</span>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="text-slate-500">No documents yet.</p>
              )}
            </div>
          )}
        </Tile>
        <Tile title="My requests" icon={Inbox}>
          {openRequests === 0 && r.open_tasks === 0 ? (
            <p className="text-slate-500">Nothing waiting.</p>
          ) : (
            <ul className="space-y-1">
              {r.leave > 0 && <ReqLine to="/leave" label="Leave requests pending" n={r.leave} />}
              {r.attendance_corrections > 0 && <ReqLine to="/attendance" label="Attendance corrections pending" n={r.attendance_corrections} />}
              {r.overtime > 0 && <ReqLine to="/attendance?tab=overtime" label="Overtime claims pending" n={r.overtime} />}
              {r.expenses > 0 && <ReqLine to="/expenses" label="Expense claims in progress" n={r.expenses} />}
              {r.profile_corrections > 0 && <ReqLine to="/profile" label="Profile corrections pending" n={r.profile_corrections} />}
              {r.open_tasks > 0 && <ReqLine to="/my-onboarding" label="Tasks assigned to you" n={r.open_tasks} />}
            </ul>
          )}
        </Tile>
        <Tile title="Updates" icon={Megaphone} link="/announcements" linkLabel="Announcements">
          {d.notifications.available && (
            <p className="mb-2">
              <Link to="/notifications" className="font-medium text-brand-700 hover:text-brand-800">
                {d.notifications.unread} unread notification{d.notifications.unread === 1 ? "" : "s"}
              </Link>
            </p>
          )}
          {d.announcements.available ? (
            d.announcements.recent.length ? (
              <ul className="space-y-1">
                {d.announcements.recent.map((a) => (
                  <li key={a.id} className="flex items-center gap-2">
                    {!a.read && <span className="size-2 shrink-0 rounded-full bg-brand-500" aria-label="Unread" />}
                    <span className="truncate">{a.title}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-slate-500">No announcements.</p>
            )
          ) : (
            <Unavailable reason={d.announcements.reason} />
          )}
        </Tile>
      </div>
      <p className="flex items-center gap-1 text-xs text-slate-400">
        <FileText className="size-3" aria-hidden="true" /> Figures come from your records as of {new Date(d.generated_at).toLocaleTimeString()}.
      </p>
    </section>
  );
}

function ReqLine({ to, label, n }: { to: string; label: string; n: number }) {
  return (
    <li>
      <Link to={to} className="flex justify-between hover:text-brand-800">
        <span>{label}</span>
        <span className="font-semibold tabular-nums">{n}</span>
      </Link>
    </li>
  );
}
