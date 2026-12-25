import { Link } from "react-router";

import { Card, ErrorState, LoadingState, PageHeader, StatTile } from "@/components/ui";
import { UsageMeter } from "@/components/subscription";
import { ACCOUNT_STATUS } from "@/features/admin/components";
import { useAdminOverview } from "@/features/admin/hooks";
import { useAuth } from "@/features/auth/AuthProvider";
import type { AccountStatus } from "@/types/api";
import { formatDateTime } from "@/utils/format";
import { Perm } from "@/utils/permissions";

const ACTION_LABELS: Record<string, string> = {
  "user.invited": "invited a user",
  "user.invitation_accepted": "accepted an invitation",
  "user.role_changed": "changed a user's role",
  "user.deactivated": "deactivated a user",
  "user.reactivated": "reactivated a user",
  "role.created": "created a role",
  "role.updated": "changed a role",
  "department.created": "added a department",
  "location.created": "added a location",
  "team.created": "created a team",
  "company.updated": "updated the company profile",
  "company.logo_updated": "changed the logo",
  "company.settings_updated": "changed company settings",
  "import.confirmed": "started a bulk import",
  "import.completed": "bulk import finished",
};

export function AdminOverviewPage() {
  const { user, can } = useAuth();
  const overview = useAdminOverview();
  if (overview.isLoading) return <LoadingState />;
  if (overview.error || !overview.data) return <ErrorState error={overview.error} onRetry={() => overview.refetch()} />;
  const o = overview.data;
  const gaps = [
    { label: "without a manager", value: o.employees_without_manager },
    { label: "without a department", value: o.employees_without_department },
    { label: "without a location", value: o.employees_without_location },
  ];

  return (
    <>
      <PageHeader title="Administration" description={`An overview of ${user?.tenant?.name ?? "your company"}'s users and structure.`} />
      <div className="space-y-6">
        {o.users_by_status && (
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
            {(Object.keys(ACCOUNT_STATUS) as AccountStatus[]).map((s) => (
              <Link key={s} to={`/admin/users?status=${s}`} className="block">
                <StatTile label={`${ACCOUNT_STATUS[s].label} users`} value={o.users_by_status![s] ?? 0} />
              </Link>
            ))}
          </div>
        )}
        <div className="grid gap-6 lg:grid-cols-3">
          <Card title="Structure">
            <dl className="space-y-2 text-sm">
              {(
                [
                  ["Departments", o.departments, "/admin/departments"],
                  ["Locations", o.locations, "/admin/locations"],
                  ["Teams", o.teams, "/admin/teams"],
                ] as const
              ).map(([label, counts, to]) => (
                <div key={label} className="flex justify-between">
                  <dt>
                    <Link to={to} className="text-brand-700 hover:underline">
                      {label}
                    </Link>
                  </dt>
                  <dd className="tabular-nums text-slate-700">
                    {counts.active} active{counts.inactive ? ` · ${counts.inactive} inactive` : ""}
                  </dd>
                </div>
              ))}
              {o.pending_invitations != null && (
                <div className="flex justify-between">
                  <dt>
                    <Link to="/admin/invitations" className="text-brand-700 hover:underline">
                      Pending invitations
                    </Link>
                  </dt>
                  <dd className="tabular-nums text-slate-700">{o.pending_invitations}</dd>
                </div>
              )}
            </dl>
          </Card>
          <Card title={`Data gaps (${o.employees} employees)`}>
            <ul className="space-y-2 text-sm">
              {gaps.map((g) => (
                <li key={g.label} className="flex justify-between">
                  <span>Employees {g.label}</span>
                  <span className={g.value ? "font-medium text-amber-700 tabular-nums" : "text-slate-500 tabular-nums"}>{g.value}</span>
                </li>
              ))}
            </ul>
            {can(Perm.EMPLOYEES_READ_ALL) && (
              <Link to="/employees" className="mt-3 inline-block text-sm text-brand-700 hover:underline">
                Open the employee directory
              </Link>
            )}
          </Card>
          {o.usage && (
            <Card title="Plan usage">
              <div className="space-y-4">
                {o.usage.map((u) => (
                  <UsageMeter key={u.key} line={{ ...u, enforced: true, overridden: false, over_limit: u.limit != null && u.used > u.limit }} />
                ))}
              </div>
            </Card>
          )}
        </div>
        {o.recent_activity && (
          <Card title="Recent administrative changes" actions={can(Perm.AUDIT_READ) && <Link to="/admin/audit" className="text-sm text-brand-700 hover:underline">Audit log</Link>}>
            {o.recent_activity.length ? (
              <ol className="divide-y divide-slate-100 text-sm">
                {o.recent_activity.map((a, i) => (
                  <li key={i} className="flex flex-wrap justify-between gap-2 py-2.5">
                    <span>
                      <span className="font-medium">{a.actor ?? "System"}</span> {ACTION_LABELS[a.action] ?? a.action}
                    </span>
                    <time className="text-slate-500">{formatDateTime(a.created_at, user?.tenant?.timezone)}</time>
                  </li>
                ))}
              </ol>
            ) : (
              <p className="text-sm text-slate-500">No changes yet.</p>
            )}
          </Card>
        )}
      </div>
    </>
  );
}
