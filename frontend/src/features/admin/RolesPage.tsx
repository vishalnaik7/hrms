import clsx from "clsx";
import { Link } from "react-router";

import { Badge, Card, EmptyState, ErrorState, LoadingState, PageHeader, buttonClass } from "@/components/ui";
import { AccessTabs, OrgStatusBadge, tableHeader } from "@/features/admin/components";
import { useRoles } from "@/features/admin/hooks";
import { useAuth } from "@/features/auth/AuthProvider";
import { Perm } from "@/utils/permissions";

export function RolesPage() {
  const { can } = useAuth();
  const roles = useRoles();

  return (
    <>
      <PageHeader
        title="Users & access"
        description="System roles are maintained by ConnectHiveCRM. Clone one, or create a custom role, to tailor access."
        actions={
          can(Perm.ROLES_MANAGE) && (
            <Link
              to="/admin/roles/new"
              className={buttonClass()}
            >
              Create role
            </Link>
          )
        }
      />
      <AccessTabs />
      {roles.isLoading ? (
        <LoadingState />
      ) : roles.error ? (
        <ErrorState error={roles.error} onRetry={() => roles.refetch()} />
      ) : !roles.data?.length ? (
        <EmptyState title="No roles" />
      ) : (
        <Card className="overflow-hidden [&>div]:p-0">
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 text-sm">
              <thead className="bg-slate-50">
                <tr>
                  <th scope="col" className={tableHeader}>Role</th>
                  <th scope="col" className={tableHeader}>Type</th>
                  <th scope="col" className={clsx(tableHeader, "text-right")}>Permissions</th>
                  <th scope="col" className={clsx(tableHeader, "text-right")}>Users</th>
                  <th scope="col" className={tableHeader}>Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 bg-white">
                {roles.data.map((r) => (
                  <tr key={r.id}>
                    <td className="px-4 py-3">
                      <Link to={`/admin/roles/${r.id}`} className="font-medium text-slate-900 hover:text-brand-800">
                        {r.name}
                      </Link>
                      {r.description && <p className="max-w-md text-xs text-slate-500">{r.description}</p>}
                    </td>
                    <td className="px-4 py-3">{r.is_system ? <Badge>System</Badge> : <Badge tone="indigo">Custom</Badge>}</td>
                    <td className="px-4 py-3 text-right tabular-nums">{r.permission_count}</td>
                    <td className="px-4 py-3 text-right tabular-nums">{r.member_count}</td>
                    <td className="px-4 py-3">
                      <OrgStatusBadge status={r.status} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}
    </>
  );
}
