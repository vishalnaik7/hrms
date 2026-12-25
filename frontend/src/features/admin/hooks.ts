import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { auditApi, companyApi, importsApi, invitationsApi, orgApi, rolesApi, usersApi } from "@/api/endpoints";
import type {
  AuditQuery,
  CompanyProfileUpdate,
  CompanySettings,
  DepartmentWrite,
  InvitationCreate,
  InvitationStatus,
  LocationWrite,
  OrgStatus,
  TeamWrite,
  UserImport,
  UserQuery,
} from "@/types/api";

export const adminKeys = {
  users: (q: UserQuery) => ["users", "list", q] as const,
  user: (id: string) => ["users", "detail", id] as const,
  assignableRoles: ["users", "assignable-roles"] as const,
  invitations: (q: object) => ["invitations", q] as const,
  roles: ["roles"] as const,
  role: (id: number) => ["roles", id] as const,
  permissions: ["permissions"] as const,
  audit: (q: AuditQuery) => ["audit", q] as const,
  profile: ["company", "profile"] as const,
  settings: ["company", "settings"] as const,
  overview: ["company", "overview"] as const,
  imports: (page: number) => ["imports", "list", page] as const,
  import: (id: string) => ["imports", "detail", id] as const,
  importRows: (id: string, q: object) => ["imports", "rows", id, q] as const,
};

// --- Users ------------------------------------------------------------------------------

export function useUsers(query: UserQuery) {
  return useQuery({
    queryKey: adminKeys.users(query),
    queryFn: ({ signal }) => usersApi.list(query, signal),
    placeholderData: keepPreviousData,
  });
}

export function useUser(id: string) {
  return useQuery({ queryKey: adminKeys.user(id), queryFn: () => usersApi.get(id), enabled: !!id });
}

export function useAssignableRoles(enabled = true) {
  return useQuery({ queryKey: adminKeys.assignableRoles, queryFn: usersApi.assignableRoles, enabled, staleTime: 60_000 });
}

function useInvalidate(...keys: string[]) {
  const qc = useQueryClient();
  return () => Promise.all(keys.map((k) => qc.invalidateQueries({ queryKey: [k] })));
}

export function useUserActions() {
  const invalidate = useInvalidate("users", "invitations", "company", "roles");
  const opts = { onSuccess: invalidate };
  return {
    changeRole: useMutation({ mutationFn: ({ id, roleId }: { id: string; roleId: number }) => usersApi.changeRole(id, roleId), ...opts }),
    deactivate: useMutation({ mutationFn: ({ id, reason }: { id: string; reason?: string }) => usersApi.deactivate(id, reason), ...opts }),
    reactivate: useMutation({ mutationFn: (id: string) => usersApi.reactivate(id), ...opts }),
    unlock: useMutation({ mutationFn: (id: string) => usersApi.unlock(id), ...opts }),
  };
}

// --- Invitations ------------------------------------------------------------------------

export function useInvitations(query: { status?: InvitationStatus; q?: string; page?: number; page_size?: number }) {
  return useQuery({
    queryKey: adminKeys.invitations(query),
    queryFn: ({ signal }) => invitationsApi.list(query, signal),
    placeholderData: keepPreviousData,
  });
}

export function useInvitationActions() {
  const invalidate = useInvalidate("invitations", "users", "employees", "company");
  const opts = { onSuccess: invalidate };
  return {
    invite: useMutation({ mutationFn: (body: InvitationCreate) => invitationsApi.create(body), ...opts }),
    resend: useMutation({ mutationFn: (id: string) => invitationsApi.resend(id), ...opts }),
    revoke: useMutation({ mutationFn: (id: string) => invitationsApi.revoke(id), ...opts }),
  };
}

// --- Roles ------------------------------------------------------------------------------

export function useRoles() {
  return useQuery({ queryKey: adminKeys.roles, queryFn: rolesApi.list });
}

export function useRole(id: number | null) {
  return useQuery({ queryKey: adminKeys.role(id ?? 0), queryFn: () => rolesApi.get(id!), enabled: id != null });
}

export function usePermissionCatalogue() {
  return useQuery({ queryKey: adminKeys.permissions, queryFn: rolesApi.permissions, staleTime: Infinity });
}

export function useRoleActions() {
  const invalidate = useInvalidate("roles", "users");
  const opts = { onSuccess: invalidate };
  return {
    create: useMutation({ mutationFn: rolesApi.create, ...opts }),
    update: useMutation({
      mutationFn: ({ id, ...body }: { id: number; name?: string; description?: string; permissions?: string[] }) => rolesApi.update(id, body),
      ...opts,
    }),
    clone: useMutation({ mutationFn: ({ id, name }: { id: number; name: string }) => rolesApi.clone(id, name), ...opts }),
    setStatus: useMutation({ mutationFn: ({ id, status }: { id: number; status: OrgStatus }) => rolesApi.setStatus(id, status), ...opts }),
  };
}

// --- Audit ------------------------------------------------------------------------------

export function useAuditLogs(query: AuditQuery) {
  return useQuery({
    queryKey: adminKeys.audit(query),
    queryFn: ({ signal }) => auditApi.list(query, signal),
    placeholderData: keepPreviousData,
  });
}

// --- Company ----------------------------------------------------------------------------

export function useCompanyProfile() {
  return useQuery({ queryKey: adminKeys.profile, queryFn: companyApi.profile });
}

export function useUpdateCompanyProfile() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: CompanyProfileUpdate) => companyApi.updateProfile(body),
    onSuccess: (data) => qc.setQueryData(adminKeys.profile, data),
  });
}

export function useLogoActions() {
  const qc = useQueryClient();
  const onSuccess = (data: Awaited<ReturnType<typeof companyApi.profile>>) => qc.setQueryData(adminKeys.profile, data);
  return {
    upload: useMutation({ mutationFn: (file: File) => companyApi.uploadLogo(file), onSuccess }),
    remove: useMutation({ mutationFn: () => companyApi.removeLogo(), onSuccess }),
  };
}

export function useCompanySettings() {
  return useQuery({ queryKey: adminKeys.settings, queryFn: companyApi.settings });
}

export function useUpdateCompanySettings() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: Partial<CompanySettings>) => companyApi.updateSettings(body),
    onSuccess: (data) => qc.setQueryData(adminKeys.settings, data),
  });
}

export function useAdminOverview() {
  return useQuery({ queryKey: adminKeys.overview, queryFn: companyApi.overview });
}

// --- Organisation -----------------------------------------------------------------------

export function useDepartmentLevel(parentId: string | null, enabled = true) {
  return useQuery({
    queryKey: ["org", "departments", "level", parentId ?? "root"],
    queryFn: () => orgApi.departments(parentId ? { parent_id: parentId } : { roots: true }),
    enabled,
  });
}

export function useDepartmentActions() {
  const invalidate = useInvalidate("org", "company");
  const opts = { onSuccess: invalidate };
  return {
    create: useMutation({ mutationFn: (body: DepartmentWrite) => orgApi.createDepartment(body), ...opts }),
    update: useMutation({ mutationFn: ({ id, ...body }: DepartmentWrite & { id: string }) => orgApi.updateDepartment(id, body), ...opts }),
  };
}

export function useLocations() {
  return useQuery({ queryKey: ["org", "locations", "all"], queryFn: () => orgApi.locations() });
}

export function useLocationActions() {
  const invalidate = useInvalidate("org", "company");
  const opts = { onSuccess: invalidate };
  return {
    create: useMutation({ mutationFn: (body: LocationWrite) => orgApi.createLocation(body), ...opts }),
    update: useMutation({ mutationFn: ({ id, ...body }: LocationWrite & { id: string }) => orgApi.updateLocation(id, body), ...opts }),
  };
}

export function useTeams() {
  return useQuery({ queryKey: ["org", "teams"], queryFn: () => orgApi.teams() });
}

export function useTeamMembers(teamId: string | null) {
  return useQuery({ queryKey: ["org", "teams", teamId, "members"], queryFn: () => orgApi.teamMembers(teamId!), enabled: !!teamId });
}

export function useTeamActions() {
  const invalidate = useInvalidate("org", "company");
  const opts = { onSuccess: invalidate };
  return {
    create: useMutation({ mutationFn: (body: TeamWrite) => orgApi.createTeam(body), ...opts }),
    update: useMutation({ mutationFn: ({ id, ...body }: TeamWrite & { id: string }) => orgApi.updateTeam(id, body), ...opts }),
    addMembers: useMutation({ mutationFn: ({ id, ids }: { id: string; ids: string[] }) => orgApi.addTeamMembers(id, ids), ...opts }),
    removeMember: useMutation({
      mutationFn: ({ id, employeeId }: { id: string; employeeId: string }) => orgApi.removeTeamMember(id, employeeId),
      ...opts,
    }),
  };
}

export function useOrgChartLevel(managerId: string | null, enabled = true) {
  return useQuery({ queryKey: ["org", "chart", managerId ?? "top"], queryFn: () => orgApi.chart(managerId ?? undefined), enabled });
}

export function useAssignmentHistory(employeeId: string, enabled = true) {
  return useQuery({ queryKey: ["org", "assignments", employeeId], queryFn: () => orgApi.assignments(employeeId), enabled });
}

// --- Imports ----------------------------------------------------------------------------

const RUNNING: UserImport["status"][] = ["queued", "processing"];

export function useImports(page: number) {
  return useQuery({ queryKey: adminKeys.imports(page), queryFn: () => importsApi.list(page) });
}

/** One import, polled every 2 s while the worker is processing it. */
export function useImport(id: string | null) {
  return useQuery({
    queryKey: adminKeys.import(id ?? ""),
    queryFn: () => importsApi.get(id!),
    enabled: !!id,
    refetchInterval: (q) => (q.state.data && RUNNING.includes(q.state.data.status) ? 2000 : false),
  });
}

export function useImportRows(id: string | null, query: { status?: string; page?: number }) {
  return useQuery({
    queryKey: adminKeys.importRows(id ?? "", query),
    queryFn: () => importsApi.rows(id!, { ...query, page_size: 50 }),
    enabled: !!id,
    placeholderData: keepPreviousData,
  });
}

export function useImportActions() {
  const invalidate = useInvalidate("imports", "users", "invitations", "employees");
  const opts = { onSuccess: invalidate };
  return {
    upload: useMutation({ mutationFn: (file: File) => importsApi.upload(file), ...opts }),
    confirm: useMutation({ mutationFn: ({ id, send }: { id: string; send: boolean }) => importsApi.confirm(id, send), ...opts }),
    cancel: useMutation({ mutationFn: (id: string) => importsApi.cancel(id), ...opts }),
    retry: useMutation({ mutationFn: (id: string) => importsApi.retry(id), ...opts }),
  };
}
