import clsx from "clsx";
import { useState } from "react";
import { Link, useSearchParams } from "react-router";

import { Pagination } from "@/components/Pagination";
import { Button, Card, EmptyState, ErrorState, Input, LoadingState, PageHeader, Select } from "@/components/ui";
import { ACCOUNT_STATUS, AccessTabs, AccountStatusBadge, tableHeader } from "@/features/admin/components";
import { useRoles, useUsers } from "@/features/admin/hooks";
import { InviteUserDialog } from "@/features/admin/InviteUserDialog";
import { useAuth } from "@/features/auth/AuthProvider";
import { useOrgReference } from "@/features/employees/hooks";
import { useDebouncedValue } from "@/hooks/useDebouncedValue";
import type { AccountStatus, UserSort } from "@/types/api";
import { formatDateTime } from "@/utils/format";
import { Perm } from "@/utils/permissions";

const PAGE_SIZE = 25;

export function UsersPage() {
  const { user: me, can } = useAuth();
  const [search, setSearch] = useState("");
  const [roleId, setRoleId] = useState("");
  const [params] = useSearchParams();
  const [status, setStatus] = useState<AccountStatus | "">((params.get("status") as AccountStatus | null) ?? "");
  const [departmentId, setDepartmentId] = useState("");
  const [locationId, setLocationId] = useState("");
  const [sort, setSort] = useState<UserSort>("name");
  const [page, setPage] = useState(1);
  const [inviting, setInviting] = useState(false);
  const q = useDebouncedValue(search.trim(), 300);

  const users = useUsers({
    q: q || undefined,
    role_id: roleId ? Number(roleId) : undefined,
    status: status || undefined,
    department_id: departmentId || undefined,
    location_id: locationId || undefined,
    sort,
    order: sort === "last_login" || sort === "created" ? "desc" : "asc",
    page,
    page_size: PAGE_SIZE,
  });
  const roles = useRoles();
  const ref = useOrgReference();

  const filter = <T,>(setter: (v: T) => void) => (v: T) => {
    setter(v);
    setPage(1);
  };

  return (
    <>
      <PageHeader
        title="Users & access"
        description="Everyone who can sign in to your company. Role changes and deactivation take effect immediately."
        actions={can(Perm.USERS_INVITE) && <Button onClick={() => setInviting(true)}>Invite user</Button>}
      />
      <AccessTabs />

      <Card className="overflow-hidden [&>div]:p-0">
        <div className="grid gap-3 border-b border-slate-100 p-4 sm:grid-cols-2 lg:grid-cols-6">
          <Input
            type="search"
            aria-label="Search users"
            placeholder="Search name, e-mail or employee code"
            className="lg:col-span-2"
            value={search}
            onChange={(e) => filter(setSearch)(e.target.value)}
          />
          <Select aria-label="Filter by role" value={roleId} onChange={(e) => filter(setRoleId)(e.target.value)}>
            <option value="">All roles</option>
            {(roles.data ?? []).map((r) => (
              <option key={r.id} value={r.id}>
                {r.name}
              </option>
            ))}
          </Select>
          <Select aria-label="Filter by status" value={status} onChange={(e) => filter(setStatus)(e.target.value as AccountStatus | "")}>
            <option value="">Any status</option>
            {Object.entries(ACCOUNT_STATUS).map(([value, meta]) => (
              <option key={value} value={value}>
                {meta.label}
              </option>
            ))}
          </Select>
          <Select aria-label="Filter by department" value={departmentId} onChange={(e) => filter(setDepartmentId)(e.target.value)}>
            <option value="">All departments</option>
            {ref.departments.map((d) => (
              <option key={d.id} value={d.id}>
                {d.name}
              </option>
            ))}
          </Select>
          <Select aria-label="Filter by location" value={locationId} onChange={(e) => filter(setLocationId)(e.target.value)}>
            <option value="">All locations</option>
            {ref.locations.map((l) => (
              <option key={l.id} value={l.id}>
                {l.name}
              </option>
            ))}
          </Select>
        </div>
        <div className="flex items-center justify-end gap-2 border-b border-slate-100 px-4 py-2 text-sm text-slate-600">
          <label htmlFor="user-sort">Sort by</label>
          <Select id="user-sort" className="w-auto" value={sort} onChange={(e) => filter(setSort)(e.target.value as UserSort)}>
            <option value="name">Name</option>
            <option value="email">E-mail</option>
            <option value="last_login">Last sign-in</option>
            <option value="created">Recently added</option>
          </Select>
        </div>

        {users.isLoading ? (
          <LoadingState />
        ) : users.error ? (
          <div className="p-4">
            <ErrorState error={users.error} onRetry={() => users.refetch()} />
          </div>
        ) : !users.data?.items.length ? (
          <EmptyState title="No users found" description="Try a different search or filter, or invite someone." />
        ) : (
          <>
            <div className="overflow-x-auto">
              <table className={clsx("min-w-full divide-y divide-slate-200 text-sm", users.isFetching && "opacity-60")} aria-busy={users.isFetching}>
                <thead className="bg-slate-50">
                  <tr>
                    <th scope="col" className={tableHeader}>User</th>
                    <th scope="col" className={tableHeader}>Role</th>
                    <th scope="col" className={tableHeader}>Status</th>
                    <th scope="col" className={clsx(tableHeader, "hidden md:table-cell")}>Department</th>
                    <th scope="col" className={clsx(tableHeader, "hidden lg:table-cell")}>Last sign-in</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 bg-white">
                  {users.data.items.map((u) => (
                    <tr key={u.id}>
                      <td className="px-4 py-3">
                        <Link to={`/admin/users/${u.id}`} className="font-medium text-slate-900 hover:text-brand-800">
                          {u.employee?.full_name ?? u.full_name}
                        </Link>
                        <p className="text-xs text-slate-500 [overflow-wrap:anywhere]">{u.email}</p>
                      </td>
                      <td className="px-4 py-3">
                        {u.role.name}
                        {!u.role.is_system && <span className="ml-1 text-xs text-slate-400">(custom)</span>}
                      </td>
                      <td className="px-4 py-3">
                        <AccountStatusBadge status={u.status} />
                      </td>
                      <td className="hidden px-4 py-3 text-slate-600 md:table-cell">{u.department?.name ?? "—"}</td>
                      <td className="hidden px-4 py-3 text-slate-600 lg:table-cell">
                        {u.last_login_at ? formatDateTime(u.last_login_at, me?.tenant?.timezone) : "Never"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pagination page={page} pages={users.data.pages} total={users.data.total} pageSize={PAGE_SIZE} onPageChange={setPage} />
          </>
        )}
      </Card>
      {inviting && <InviteUserDialog onClose={() => setInviting(false)} />}
    </>
  );
}
