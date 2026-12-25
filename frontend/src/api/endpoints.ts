import { api, refreshSession, session } from "@/api/client";
import { isMfaRequired, type MfaRequired } from "@/api/mfa";
import type {
  AdminOverview,
  Assignment,
  AuditLogEntry,
  AuditQuery,
  CompanyDashboard,
  CompanyProfile,
  CompanyProfileUpdate,
  CompanySettings,
  Department,
  DepartmentWrite,
  Designation,
  Employee,
  EmployeeListItem,
  EmployeeQuery,
  EmployeeWrite,
  HostInfo,
  Invitation,
  InvitationCreate,
  InvitationInfo,
  InvitationStatus,
  Location,
  LocationWrite,
  Me,
  MessageResponse,
  OrgChartNode,
  OrgStatus,
  Page,
  PermissionModule,
  PlatformOverview,
  RegisterCompanyRequest,
  RegisterCompanyResponse,
  RoleDetail,
  RoleSummary,
  SelfDashboard,
  Team,
  TeamDashboard,
  TeamMember,
  TeamWrite,
  TenantDetail,
  TenantListItem,
  TenantQuery,
  TenantStatus,
  TokenResponse,
  UserDetail,
  UserImport,
  UserImportRow,
  UserListItem,
  UserQuery,
} from "@/types/api";

export const authApi = {
  /** What the current hostname is (apex, platform console or a company). Public. */
  host: () => api.get<HostInfo>("/auth/host"),
  /** Either a session, or (Phase 19) a challenge for the second sign-in step. */
  async login(email: string, password: string): Promise<TokenResponse | MfaRequired> {
    const data = await api.post<TokenResponse | MfaRequired>("/auth/login", { email, password }, { noRetry: true });
    if (!isMfaRequired(data)) session.setToken(data.access_token);
    return data;
  },
  restore: refreshSession,
  async logout(): Promise<void> {
    try {
      await api.post<void>("/auth/logout", undefined, { noRetry: true });
    } finally {
      session.setToken(null);
    }
  },
  me: () => api.get<Me>("/auth/me"),
  changePassword: (current_password: string, new_password: string) =>
    api.post<void>("/auth/change-password", { current_password, new_password }),
  registerCompany: (body: RegisterCompanyRequest) =>
    api.post<RegisterCompanyResponse>("/auth/register-company", body, { noRetry: true }),
  forgotPassword: (email: string) => api.post<MessageResponse>("/auth/forgot-password", { email }, { noRetry: true }),
  resetPassword: (token: string, new_password: string) =>
    api.post<MessageResponse>("/auth/reset-password", { token, new_password }, { noRetry: true }),
  verifyEmail: (token: string) => api.post<MessageResponse>("/auth/verify-email", { token }, { noRetry: true }),
  resendVerification: (email: string) =>
    api.post<MessageResponse>("/auth/resend-verification", { email }, { noRetry: true }),
  /** Invitation tokens travel in the request body, never in an API URL. */
  invitationInfo: (token: string) => api.post<InvitationInfo>("/auth/invitation/lookup", { token }, { noRetry: true }),
  async acceptInvitation(body: { token: string; password: string; full_name?: string }): Promise<TokenResponse> {
    const data = await api.post<TokenResponse>("/auth/invitation/accept", body, { noRetry: true });
    session.setToken(data.access_token);
    return data;
  },
};

export const employeesApi = {
  list: (query: EmployeeQuery, signal?: AbortSignal) =>
    api.get<Page<EmployeeListItem>>("/employees", { ...query }, signal),
  get: (id: string) => api.get<Employee>(`/employees/${id}`),
  me: () => api.get<Employee>("/employees/me"),
  create: (body: EmployeeWrite) => api.post<Employee>("/employees", body),
  update: (id: string, body: Partial<EmployeeWrite> & { version: number }) =>
    api.patch<Employee>(`/employees/${id}`, body),
  updateMe: (body: { version: number; phone?: string | null; personal_email?: string | null; address?: string | null }) =>
    api.patch<Employee>("/employees/me", body),
  archive: (id: string) => api.delete(`/employees/${id}`),
};

export const orgApi = {
  departments: (query: { parent_id?: string; roots?: boolean; status?: OrgStatus; q?: string } = {}) =>
    api.get<Department[]>("/org/departments", { ...query }),
  department: (id: string) => api.get<Department>(`/org/departments/${id}`),
  createDepartment: (body: DepartmentWrite) => api.post<Department>("/org/departments", body),
  updateDepartment: (id: string, body: DepartmentWrite) => api.patch<Department>(`/org/departments/${id}`, body),
  locations: (query: { status?: OrgStatus } = {}) => api.get<Location[]>("/org/locations", { ...query }),
  createLocation: (body: LocationWrite) => api.post<Location>("/org/locations", body),
  updateLocation: (id: string, body: LocationWrite) => api.patch<Location>(`/org/locations/${id}`, body),
  teams: (query: { department_id?: string; status?: OrgStatus } = {}) => api.get<Team[]>("/org/teams", { ...query }),
  createTeam: (body: TeamWrite) => api.post<Team>("/org/teams", body),
  updateTeam: (id: string, body: TeamWrite) => api.patch<Team>(`/org/teams/${id}`, body),
  teamMembers: (id: string) => api.get<TeamMember[]>(`/org/teams/${id}/members`),
  addTeamMembers: (id: string, employee_ids: string[]) => api.post<Team>(`/org/teams/${id}/members`, { employee_ids }),
  removeTeamMember: (id: string, employeeId: string) => api.delete(`/org/teams/${id}/members/${employeeId}`),
  designations: () => api.get<Designation[]>("/org/designations"),
  createDesignation: (body: { title: string; level: number }) => api.post<Designation>("/org/designations", body),
  updateDesignation: (id: string, body: { title?: string; level?: number }) =>
    api.patch<Designation>(`/org/designations/${id}`, body),
  chart: (managerId?: string) => api.get<OrgChartNode[]>("/org/chart", { manager_id: managerId }),
  assignments: (employeeId: string) => api.get<Assignment[]>(`/org/employees/${employeeId}/assignments`),
};

export const companyApi = {
  profile: () => api.get<CompanyProfile>("/company/profile"),
  updateProfile: (body: CompanyProfileUpdate) => api.patch<CompanyProfile>("/company/profile", body),
  settings: () => api.get<CompanySettings>("/company/settings"),
  updateSettings: (body: Partial<CompanySettings>) => api.patch<CompanySettings>("/company/settings", body),
  uploadLogo: (file: File) => api.upload<CompanyProfile>("/company/logo", file),
  removeLogo: () => api.delete<CompanyProfile>("/company/logo"),
  overview: () => api.get<AdminOverview>("/company/overview"),
};

export const dashboardApi = {
  company: () => api.get<CompanyDashboard>("/dashboard/company"),
  team: () => api.get<TeamDashboard>("/dashboard/team"),
  me: () => api.get<SelfDashboard>("/dashboard/me"),
};

export const usersApi = {
  list: (query: UserQuery, signal?: AbortSignal) => api.get<Page<UserListItem>>("/company/users", { ...query }, signal),
  get: (id: string) => api.get<UserDetail>(`/company/users/${id}`),
  assignableRoles: () => api.get<RoleSummary[]>("/company/users/assignable-roles"),
  changeRole: (id: string, role_id: number) => api.put<UserDetail>(`/company/users/${id}/role`, { role_id }),
  deactivate: (id: string, reason?: string) =>
    api.post<UserDetail>(`/company/users/${id}/deactivate`, { reason: reason || null }),
  reactivate: (id: string) => api.post<UserDetail>(`/company/users/${id}/reactivate`),
  unlock: (id: string) => api.post<UserDetail>(`/company/users/${id}/unlock`),
};

export const invitationsApi = {
  list: (query: { status?: InvitationStatus; q?: string; page?: number; page_size?: number }, signal?: AbortSignal) =>
    api.get<Page<Invitation>>("/company/invitations", { ...query }, signal),
  create: (body: InvitationCreate) => api.post<Invitation>("/company/invitations", body),
  resend: (id: string) => api.post<Invitation>(`/company/invitations/${id}/resend`),
  revoke: (id: string) => api.post<void>(`/company/invitations/${id}/revoke`),
};

export const rolesApi = {
  list: () => api.get<RoleSummary[]>("/company/roles"),
  get: (id: number) => api.get<RoleDetail>(`/company/roles/${id}`),
  create: (body: { name: string; description: string; permissions: string[] }) => api.post<RoleDetail>("/company/roles", body),
  update: (id: number, body: { name?: string; description?: string; permissions?: string[] }) =>
    api.patch<RoleDetail>(`/company/roles/${id}`, body),
  clone: (id: number, name: string) => api.post<RoleDetail>(`/company/roles/${id}/clone`, { name }),
  setStatus: (id: number, status: OrgStatus) => api.put<RoleDetail>(`/company/roles/${id}/status`, { status }),
  permissions: () => api.get<PermissionModule[]>("/company/permissions"),
};

export const importsApi = {
  list: (page = 1) => api.get<Page<UserImport>>("/company/imports", { page }),
  get: (id: string) => api.get<UserImport>(`/company/imports/${id}`),
  upload: (file: File) => api.upload<UserImport>("/company/imports", file),
  rows: (id: string, query: { status?: string; page?: number; page_size?: number }) =>
    api.get<Page<UserImportRow>>(`/company/imports/${id}/rows`, { ...query }),
  confirm: (id: string, send_invitations: boolean) =>
    api.post<UserImport>(`/company/imports/${id}/confirm`, { send_invitations }),
  cancel: (id: string) => api.post<UserImport>(`/company/imports/${id}/cancel`),
  retry: (id: string) => api.post<UserImport>(`/company/imports/${id}/retry`),
  templatePath: "/company/imports/template.csv",
  errorsPath: (id: string) => `/company/imports/${id}/errors.csv`,
};

export const auditApi = {
  list: (query: AuditQuery, signal?: AbortSignal) => api.get<Page<AuditLogEntry>>("/audit-logs", { ...query }, signal),
};

export const platformApi = {
  overview: () => api.get<PlatformOverview>("/platform/overview"),
  tenants: (query: TenantQuery, signal?: AbortSignal) =>
    api.get<Page<TenantListItem>>("/platform/tenants", { ...query }, signal),
  tenant: (id: string) => api.get<TenantDetail>(`/platform/tenants/${id}`),
  // Since Phase 17 a reason (3-500 characters) is required; it is recorded in the platform audit log.
  setStatus: (id: string, status: TenantStatus, reason: string) =>
    api.patch<TenantDetail>(`/platform/tenants/${id}/status`, { status, reason }),
  auditLogs: (query: { action?: string; page?: number; page_size?: number }, signal?: AbortSignal) =>
    api.get<Page<AuditLogEntry>>("/platform/audit-logs", { ...query }, signal),
};

export interface CompanyDomain {
  id: string;
  hostname: string;
  kind: "subdomain" | "custom";
  status: "pending" | "verified" | "failed";
  is_primary: boolean;
  routing: boolean;
  txt_name: string | null;
  txt_value: string | null;
  cname_target: string | null;
  last_checked_at: string | null;
  last_check_result: string | null;
  verified_at: string | null;
  expires_at: string | null;
  created_at: string;
}

export interface DomainList {
  available: boolean;
  items: CompanyDomain[];
}

export const domainsApi = {
  list: () => api.get<DomainList>("/company/domains"),
  add: (hostname: string) => api.post<CompanyDomain>("/company/domains", { hostname }),
  verify: (id: string) => api.post<CompanyDomain>(`/company/domains/${id}/verify`),
  makePrimary: (id: string) => api.post<DomainList>(`/company/domains/${id}/primary`),
  remove: (id: string) => api.delete<DomainList>(`/company/domains/${id}`),
};
