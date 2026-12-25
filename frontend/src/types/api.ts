// Mirrors the FastAPI response schemas (backend/app/schemas).

export type RoleCode =
  | "company_admin"
  | "hr_admin"
  | "hr_executive"
  | "manager"
  | "payroll_admin"
  | "finance"
  | "employee"
  | "platform_owner";

export type TenantStatus = "active" | "inactive";
export type HostKind = "apex" | "platform" | "tenant_subdomain" | "custom_domain";

export interface HostInfo {
  kind: HostKind;
  hostname: string;
  tenant_name: string | null;
  tenant_status: TenantStatus | null;
  /** The company's own logo, only when it passed its malware scan (Phase 9). */
  tenant_logo_url?: string | null;
  /** Sign-in methods besides passwords (Phase 7). */
  sso?: boolean;
  sso_name?: string | null;
  otp?: boolean;
}

export type EmployeeStatus = "probation" | "active" | "on_notice" | "exited";
export type EmploymentType = "full_time" | "part_time" | "contract" | "intern";
export type Gender = "female" | "male" | "non_binary" | "undisclosed";

export interface ApiErrorDetail {
  field?: string;
  message?: string;
}

export interface ApiErrorBody {
  error: { code: string; message: string; details: ApiErrorDetail[] | null; request_id: string | null };
}

export interface Page<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
  pages: number;
}

export interface Role {
  /** A system role code or a company's custom role code (prefixed "c_"). */
  code: RoleCode | string;
  name: string;
}

export interface MeTenant {
  id: string;
  name: string;
  slug: string;
  status: TenantStatus;
  hostname: string | null;
  timezone: string;
  default_currency: string;
}

export interface Me {
  id: string;
  email: string;
  full_name: string;
  email_verified: boolean;
  /** "tenant" for company users, "platform" for the platform-owner console. */
  scope: "tenant" | "platform";
  role: Role;
  permissions: string[];
  tenant: MeTenant | null;
  employee: {
    id: string;
    employee_code: string;
    full_name: string;
    department: string | null;
    designation: string | null;
  } | null;
}

export interface TokenResponse {
  access_token: string;
  token_type: "bearer";
  expires_in: number;
  user: Me;
}

export interface NamedRef {
  id: string;
  name: string;
}

export interface EmployeeRef {
  id: string;
  employee_code: string;
  full_name: string;
}

export interface EmployeeListItem {
  id: string;
  employee_code: string;
  first_name: string;
  last_name: string;
  full_name: string;
  work_email: string;
  status: EmployeeStatus;
  employment_type: EmploymentType;
  date_of_joining: string;
  department: NamedRef | null;
  designation: NamedRef | null;
  location: NamedRef | null;
  manager: EmployeeRef | null;
}

export interface Employee extends EmployeeListItem {
  middle_name: string | null;
  display_name: string | null;
  work_phone: string | null;
  preferred_language: string | null;
  has_photo: boolean;
  user_id: string | null;
  personal_email: string | null;
  phone: string | null;
  address: string | null;
  date_of_birth: string | null;
  gender: Gender | null;
  annual_ctc: string | null;
  currency: string | null;
  compensation_visible: boolean;
  /** Name of the role of this employee's user account, if any. */
  login_role: string | null;
  login_status?: MembershipStatus | null;
  archived_at: string | null;
  created_at: string;
  updated_at: string;
  version: number;
  can_edit: boolean;
}

export type EmployeeSort = "name" | "employee_code" | "date_of_joining" | "created_at" | "status";

export interface EmployeeQuery {
  q?: string;
  department_id?: string;
  designation_id?: string;
  location_id?: string;
  manager_id?: string;
  status?: EmployeeStatus;
  employment_type?: EmploymentType;
  include_archived?: boolean;
  sort?: EmployeeSort;
  order?: "asc" | "desc";
  page?: number;
  page_size?: number;
}

export interface EmployeeWrite {
  employee_code: string;
  first_name: string;
  middle_name?: string | null;
  last_name: string;
  display_name?: string | null;
  work_email: string;
  work_phone?: string | null;
  preferred_language?: string | null;
  personal_email?: string | null;
  phone?: string | null;
  address?: string | null;
  date_of_birth?: string | null;
  gender?: Gender | null;
  date_of_joining: string;
  employment_type: EmploymentType;
  status: EmployeeStatus;
  department_id?: string | null;
  designation_id?: string | null;
  location_id?: string | null;
  manager_id?: string | null;
  annual_ctc?: string | null;
  currency?: string;
}

export type OrgStatus = "active" | "inactive";

export interface Location {
  id: string;
  name: string;
  code: string;
  address: string | null;
  city: string | null;
  region: string | null;
  postal_code: string | null;
  country: string | null;
  timezone: string | null;
  is_primary: boolean;
  status: OrgStatus;
  employee_count: number;
  created_at: string;
  updated_at: string;
}

export type LocationWrite = Partial<
  Pick<Location, "name" | "code" | "address" | "city" | "region" | "postal_code" | "country" | "timezone" | "is_primary" | "status">
>;

export interface Department {
  id: string;
  name: string;
  code: string;
  description: string | null;
  parent_department_id: string | null;
  parent: NamedRef | null;
  head: EmployeeRef | null;
  status: OrgStatus;
  employee_count: number;
  child_count: number;
  created_at: string;
  updated_at: string;
}

export interface DepartmentWrite {
  name?: string;
  code?: string;
  description?: string | null;
  parent_department_id?: string | null;
  head_employee_id?: string | null;
  status?: OrgStatus;
}

export interface Designation {
  id: string;
  title: string;
  level: number;
}

export interface Team {
  id: string;
  name: string;
  description: string | null;
  department: NamedRef | null;
  lead: EmployeeRef | null;
  status: OrgStatus;
  member_count: number;
  created_at: string;
  updated_at: string;
}

export interface TeamWrite {
  name?: string;
  description?: string | null;
  department_id?: string | null;
  lead_employee_id?: string | null;
  status?: OrgStatus;
}

export interface TeamMember {
  employee: EmployeeRef;
  designation: string | null;
  joined_at: string;
}

export interface OrgChartNode {
  employee: EmployeeRef;
  designation: string | null;
  department: string | null;
  direct_report_count: number;
}

export interface Assignment {
  department: NamedRef | null;
  location: NamedRef | null;
  manager: EmployeeRef | null;
  effective_from: string;
  effective_to: string | null;
}

export interface CountBucket {
  label: string;
  count: number;
}

export interface CompanyDashboard {
  headcount: number;
  active: number;
  probation: number;
  on_notice: number;
  new_joiners_30d: number;
  by_department: CountBucket[];
  by_location: CountBucket[];
  by_employment_type: CountBucket[];
  joiners_by_month: CountBucket[];
  generated_at: string;
}

export interface TeamDashboard {
  team_size: number;
  direct_reports: number;
  by_status: CountBucket[];
  by_designation: CountBucket[];
  direct_report_list: EmployeeListItem[];
}

export interface SelfDashboard {
  employee_id: string | null;
  full_name: string | null;
  employee_code: string | null;
  department: string | null;
  designation: string | null;
  location: string | null;
  date_of_joining: string | null;
  tenure_days: number | null;
  manager: EmployeeRef | null;
  status: EmployeeStatus | null;
}

export type MembershipStatus = "invited" | "active" | "deactivated";
export type AccountStatus = "invited" | "pending_verification" | "active" | "locked" | "deactivated";

export interface RoleRef {
  id: number;
  code: string;
  name: string;
  is_system: boolean;
}

export interface UserListItem {
  id: string;
  email: string;
  full_name: string;
  role: RoleRef;
  status: AccountStatus;
  email_verified: boolean;
  employee: EmployeeRef | null;
  department: NamedRef | null;
  location: NamedRef | null;
  last_login_at: string | null;
  created_at: string;
  can_manage: boolean;
}

export interface UserDetail extends UserListItem {
  designation: string | null;
  locked_until: string | null;
  deactivated_at: string | null;
  invitation: { id: string; status: InvitationStatus; expires_at: string; last_sent_at: string; send_count: number } | null;
  teams: NamedRef[];
  activity: { action: string; actor: string | null; created_at: string; metadata: Record<string, unknown> | null }[];
}

export type UserSort = "name" | "email" | "last_login" | "created";

export interface UserQuery {
  q?: string;
  role_id?: number;
  status?: AccountStatus;
  department_id?: string;
  location_id?: string;
  sort?: UserSort;
  order?: "asc" | "desc";
  page?: number;
  page_size?: number;
}

export interface RoleSummary {
  id: number;
  code: string;
  name: string;
  description: string;
  is_system: boolean;
  status: OrgStatus;
  permission_count: number;
  member_count: number;
  can_assign: boolean;
  can_edit: boolean;
}

export interface RoleDetail extends RoleSummary {
  permissions: string[];
  created_at: string;
  updated_at: string;
}

export interface PermissionInfo {
  code: string;
  description: string;
  module: string;
}

export interface PermissionModule {
  module: string;
  label: string;
  permissions: PermissionInfo[];
}

export type InvitationStatus = "pending" | "accepted" | "revoked" | "expired";

export interface Invitation {
  id: string;
  email: string;
  status: InvitationStatus;
  role: RoleRef;
  employee: EmployeeRef | null;
  invited_by: string | null;
  expires_at: string;
  last_sent_at: string;
  send_count: number;
  accepted_at: string | null;
  revoked_at: string | null;
  created_at: string;
  can_manage: boolean;
}

export interface NewEmployeeFields {
  first_name: string;
  last_name: string;
  employee_code?: string | null;
  department_id?: string | null;
  location_id?: string | null;
  designation_id?: string | null;
  manager_id?: string | null;
  date_of_joining?: string | null;
  employment_type?: EmploymentType;
}

export interface InvitationCreate {
  email: string;
  role_id: number;
  employee_id?: string | null;
  new_employee?: NewEmployeeFields | null;
  full_name?: string | null;
}

export interface InvitationInfo {
  company: string;
  email: string;
  role: string;
  invited_by: string | null;
  expires_at: string;
  existing_account: boolean;
}

export type ImportStatus = "validated" | "queued" | "processing" | "completed" | "failed" | "cancelled";
export type ImportRowStatus = "invalid" | "pending" | "created" | "failed";

export interface UserImport {
  id: string;
  status: ImportStatus;
  original_name: string | null;
  send_invitations: boolean;
  total_rows: number;
  valid_rows: number;
  invalid_rows: number;
  processed_rows: number;
  succeeded_rows: number;
  failed_rows: number;
  new_employees: number;
  employee_slots_left: number | null;
  user_seats_left: number | null;
  ignored_columns: string[];
  last_error: string | null;
  created_by: string | null;
  created_at: string;
  confirmed_at: string | null;
  started_at: string | null;
  finished_at: string | null;
}

export interface UserImportRow {
  row_number: number;
  status: ImportRowStatus;
  email: string | null;
  full_name: string | null;
  role: string | null;
  department: string | null;
  location: string | null;
  manager_email: string | null;
  action: string | null;
  errors: { field: string; message: string }[];
}

export interface AdminOverview {
  users_by_status: Record<AccountStatus, number> | null;
  pending_invitations: number | null;
  departments: Record<OrgStatus, number>;
  locations: Record<OrgStatus, number>;
  teams: Record<OrgStatus, number>;
  employees: number;
  employees_without_manager: number;
  employees_without_department: number;
  employees_without_location: number;
  usage: { key: string; description: string; used: number; limit: number | null }[] | null;
  recent_activity: { action: string; actor: string | null; resource_type: string; created_at: string }[] | null;
  recent_imports: number | null;
}

export interface AuditLogEntry {
  id: number;
  actor_user_id: string | null;
  actor_email: string | null;
  action: string;
  resource_type: string;
  resource_id: string | null;
  metadata: Record<string, unknown> | null;
  ip_address: string | null;
  created_at: string;
}

export interface AuditQuery {
  resource_type?: string;
  resource_id?: string;
  action?: string;
  category?: string;
  q?: string;
  created_from?: string;
  created_to?: string;
  page?: number;
  page_size?: number;
}

export interface CompanyProfile {
  tenant_id: string;
  slug: string;
  hostname: string | null;
  status: TenantStatus;
  display_name: string;
  legal_name: string | null;
  business_email: string | null;
  country: string;
  timezone: string;
  default_currency: string;
  fiscal_year_start_month: number;
  work_week: number[];
  website: string | null;
  phone: string | null;
  address_line1: string | null;
  address_line2: string | null;
  city: string | null;
  region: string | null;
  postal_code: string | null;
  logo_url: string | null;
  created_at: string;
  updated_at: string;
}

export type CompanyProfileUpdate = Partial<
  Pick<
    CompanyProfile,
    | "display_name"
    | "legal_name"
    | "business_email"
    | "country"
    | "timezone"
    | "default_currency"
    | "fiscal_year_start_month"
    | "work_week"
    | "website"
    | "phone"
    | "address_line1"
    | "address_line2"
    | "city"
    | "region"
    | "postal_code"
  >
>;

export interface CompanySettings {
  default_language: "en-IN" | "en-US" | "en-GB";
  date_format: "DD/MM/YYYY" | "MM/DD/YYYY" | "YYYY-MM-DD" | "DD MMM YYYY";
  time_format: "24h" | "12h";
  week_starts_on: "monday" | "sunday";
  employee_code_prefix: string;
}

export interface RegisterCompanyRequest {
  company: { name: string; subdomain: string; business_email: string; country: string; timezone: string };
  admin: { full_name: string; email: string; password: string; confirm_password: string };
}

export interface RegisterCompanyResponse {
  tenant_id: string;
  slug: string;
  hostname: string;
  login_url: string;
  email_verification_required: boolean;
  message: string;
}

export interface MessageResponse {
  message: string;
}

export interface PlatformOverview {
  tenants_total: number;
  tenants_active: number;
  tenants_inactive: number;
  tenants_new_30d: number;
  users_total: number;
  memberships_active: number;
  generated_at: string;
}

export interface TenantListItem {
  id: string;
  name: string;
  slug: string;
  status: TenantStatus;
  country: string;
  timezone: string;
  hostname: string | null;
  user_count: number;
  created_at: string;
}

export interface TenantDetail extends TenantListItem {
  legal_name: string | null;
  business_email: string | null;
  default_currency: string;
  fiscal_year_start_month: number;
  work_week: number[];
  active_user_count: number;
  domains: { hostname: string; is_primary: boolean; is_verified: boolean; created_at: string }[];
  updated_at: string;
}

export interface TenantQuery {
  q?: string;
  status?: TenantStatus;
  page?: number;
  page_size?: number;
}

// --- Plans, subscriptions, billing, entitlements (Phase 2) -------------------------------

export type BillingInterval = "monthly" | "yearly" | "one_time";
export type SubscriptionStatus =
  | "trialing"
  | "active"
  | "past_due"
  | "grace_period"
  | "cancel_at_period_end"
  | "cancelled"
  | "expired"
  | "suspended";
export type Access = "full" | "read_only" | "none";

export interface FeatureInfo {
  key: string;
  name: string;
  category: string;
  description: string;
  implemented: boolean;
}

export interface PlanFeature extends FeatureInfo {
  limit_value: number | null;
}

export interface FeatureMatrixRow extends FeatureInfo {
  status: string;
  included_in: string[];
  active_overrides: number;
}

export interface PlanTerms {
  billing_interval: BillingInterval;
  currency: string;
  price_minor: number;
  trial_days: number;
  employee_limit: number | null;
  admin_limit: number | null;
  user_limit: number | null;
  storage_limit_mb: number | null;
  api_requests_monthly: number | null;
}

export interface PlanVersion extends PlanTerms {
  id: string;
  version: number;
  status: "draft" | "published" | "superseded";
  created_at: string;
  published_at: string | null;
  features: PlanFeature[];
  subscriber_count: number;
}

export interface PlanSummary {
  id: string;
  code: string;
  name: string;
  description: string;
  category: string;
  status: "draft" | "active" | "archived";
  is_public: boolean;
  display_order: number;
  current_version: PlanVersion | null;
  has_draft: boolean;
  subscriber_count: number;
}

export interface PlanDetail extends PlanSummary {
  versions: PlanVersion[];
  created_at: string;
  updated_at: string;
}

export interface PlanFeatureInput {
  feature_key: string;
  limit_value?: number | null;
}

export interface PlanCreate extends PlanTerms {
  code: string;
  name: string;
  description: string;
  category: string;
  is_public: boolean;
  display_order: number;
  features: PlanFeatureInput[];
}

export type PlanUpdate = Partial<Omit<PlanCreate, "code" | "category">>;

export interface PublicPlan {
  code: string;
  name: string;
  description: string;
  category: string;
  billing_interval: BillingInterval;
  currency: string;
  price_minor: number;
  trial_days: number;
  employee_limit: number | null;
  admin_limit: number | null;
  user_limit: number | null;
  storage_limit_mb: number | null;
  features: FeatureInfo[];
}

export interface PlanRef {
  plan_id: string;
  plan_version_id: string;
  code: string;
  name: string;
  category: string;
  version: number;
  billing_interval: BillingInterval;
  currency: string;
  price_minor: number;
}

export interface SubscriptionItem {
  id: string;
  kind: "base" | "addon";
  category: string;
  plan: PlanRef;
  quantity: number;
  unit_price_minor: number;
  currency: string;
  started_at: string;
  ended_at: string | null;
}

export interface Subscription {
  id: string;
  tenant_id: string;
  status: SubscriptionStatus;
  access: Access;
  billing_mode: "manual" | "provider";
  plan: PlanRef;
  items: SubscriptionItem[];
  trial_ends_at: string | null;
  current_period_start: string | null;
  current_period_end: string | null;
  past_due_since: string | null;
  grace_ends_at: string | null;
  cancelled_at: string | null;
  suspended_at: string | null;
  pending_plan: PlanRef | null;
  simulated_billing: boolean;
  provider_configured: boolean;
  cancellation_policy: string;
  version: number;
}

export interface UsageLine {
  key: string;
  description: string;
  used: number;
  limit: number | null;
  enforced: boolean;
  overridden: boolean;
  over_limit: boolean;
  /** Phase 17: ok, near (at least 80%), at_limit or over. Older servers omit it. */
  warning?: "ok" | "near" | "at_limit" | "over";
}

export interface QuoteLine {
  description: string;
  quantity: number;
  unit_amount_minor: number;
  amount_minor: number;
}

export interface ChangePreview {
  plan_code: string;
  plan_name: string;
  direction: "upgrade" | "downgrade" | "same" | "new";
  action: "checkout" | "scheduled" | "immediate";
  effective_at: string | null;
  currency: string;
  lines: QuoteLine[];
  subtotal_minor: number;
  tax_minor: number;
  total_minor: number;
  over_limit: { key: string; used: number; limit: number }[];
  message: string;
}

/** Public values for Razorpay Checkout (Phase 12); the key secret never reaches the browser. */
export interface CheckoutOptions {
  provider: string;
  key_id: string;
  order_id: string;
  amount_minor: number;
  currency: string;
  name: string;
  description: string;
  invoice_id: string;
  invoice_number: string;
  payment_id: string;
  prefill_email: string | null;
  plan_name: string | null;
  period_start: string | null;
  period_end: string | null;
  subtotal_minor: number;
  tax_minor: number;
  total_minor: number;
}

export interface ChangeResult {
  action: "checkout" | "scheduled" | "applied" | "cancelled" | "resumed";
  message: string;
  checkout_url: string | null;
  checkout?: CheckoutOptions | null;
  invoice_id: string | null;
  subscription: Subscription;
}

export interface VerifyResult {
  status: "succeeded" | "pending" | "failed";
  message: string;
  subscription: Subscription;
}

export interface TenantPayment {
  id: string;
  created_at: string;
  status: "pending" | "succeeded" | "failed" | "refunded";
  amount_minor: number;
  currency: string;
  refunded_minor: number;
  invoice_id: string | null;
  invoice_number: string | null;
  provider: string;
  provider_order_id: string | null;
  provider_payment_id: string | null;
  failure_reason: string | null;
  is_simulated: boolean;
  can_retry: boolean;
  refunds: { amount_minor: number; status: string; created_at: string }[];
}

export interface InvoiceLine {
  description: string;
  quantity: number;
  unit_amount_minor: number;
  amount_minor: number;
  period_start: string | null;
  period_end: string | null;
}

export interface Invoice {
  id: string;
  number: string;
  status: "draft" | "open" | "paid" | "void" | "uncollectible";
  purpose: string;
  currency: string;
  subtotal_minor: number;
  tax_minor: number;
  total_minor: number;
  amount_paid_minor: number;
  issued_at: string;
  due_at: string | null;
  paid_at: string | null;
  period_start: string | null;
  period_end: string | null;
  is_simulated: boolean;
  lines: InvoiceLine[];
  payment_status: string | null;
  payment_id?: string | null;
  refunded_minor?: number;
  /** Frozen tax components (Phase 9); null for invoices issued before. */
  tax_lines?: { component: string; rate_bp: number; taxable_minor: number; amount_minor: number }[] | null;
}

export interface TaxProfile {
  legal_name: string;
  tax_id: string | null;
  country: string;
  region: string | null;
  address: string | null;
  updated_at?: string;
}

export interface TaxRate {
  id: string;
  country: string;
  component: string;
  rate_bp: number;
  applies_to: "any" | "same_region" | "other_region" | "cross_border";
  effective_from: string;
  effective_to: string | null;
  approval_note: string;
  created_at: string;
}

export interface Refund {
  id: string;
  payment_id: string;
  amount_minor: number;
  currency: string;
  reason: string;
  status: "requested" | "pending" | "succeeded" | "failed";
  provider_refund_id: string | null;
  failure_reason: string | null;
  is_simulated: boolean;
  created_at: string;
  completed_at: string | null;
}

export interface SubscriptionEvent {
  id: number;
  event_type: string;
  from_status: string | null;
  to_status: string | null;
  from_plan: string | null;
  to_plan: string | null;
  source: string;
  actor_email: string | null;
  reason: string | null;
  metadata: Record<string, unknown> | null;
  created_at: string;
}

export interface EntitlementOverride {
  id: string;
  feature_key: string | null;
  enabled: boolean | null;
  limit_key: string | null;
  limit_value: number | null;
  reason: string;
  expires_at: string | null;
  created_by_email: string | null;
  created_at: string;
  revoked_at: string | null;
}

export interface SubscriptionDetail {
  subscription: Subscription;
  tenant_name: string;
  tenant_slug: string;
  tenant_status: TenantStatus;
  events: SubscriptionEvent[];
  overrides: EntitlementOverride[];
  usage: UsageLine[];
}

export interface TenantSubscriptionRow {
  subscription_id: string;
  tenant_id: string;
  tenant_name: string;
  tenant_slug: string;
  tenant_status: TenantStatus;
  status: SubscriptionStatus;
  billing_mode: "manual" | "provider";
  plan_code: string;
  plan_name: string;
  price_minor: number;
  currency: string;
  billing_interval: BillingInterval;
  trial_ends_at: string | null;
  current_period_end: string | null;
  updated_at: string;
}

export interface MoneyByCurrency {
  currency: string;
  amount_minor: number;
}

export interface BillingOverview {
  tenants_total: number;
  tenants_inactive: number;
  by_status: Record<SubscriptionStatus, number>;
  mrr_estimate: MoneyByCurrency[];
  arr_estimate: MoneyByCurrency[];
  collected_30d: MoneyByCurrency[];
  simulated_collected_30d: MoneyByCurrency[];
  simulated_billing: boolean;
  recent_events: { tenant: string; event_type: string; to_status: string | null; source: string; created_at: string }[];
  generated_at: string;
}

export type EntitlementReason =
  | "TENANT_INACTIVE"
  | "SUBSCRIPTION_INACTIVE"
  | "FEATURE_NOT_INCLUDED"
  | "FEATURE_NOT_IMPLEMENTED"
  | "USAGE_LIMIT_EXCEEDED"
  | "PERMISSION_DENIED";

export interface Entitlement {
  feature_key: string;
  name: string;
  category: string;
  allowed: boolean;
  reason: EntitlementReason | null;
  message: string | null;
  implemented: boolean;
  included: boolean;
  upgrade_plans: string[];
  access: Access | null;
}

// --- Foundation HR modules (Phase 4) ------------------------------------------------------

export interface ActivityEntry {
  action: string;
  actor: string | null;
  created_at: string;
  fields: string[];
}

export interface DocumentCategory {
  id: string;
  name: string;
  code: string;
  description: string | null;
  is_sensitive: boolean;
  is_required: boolean;
  status: OrgStatus;
}

export type ReviewStatus = "submitted" | "verified" | "rejected";

export interface EmployeeDocument {
  id: string;
  employee_id: string;
  title: string;
  category: DocumentCategory;
  original_name: string | null;
  content_type: string;
  size_bytes: number;
  status: "active" | "archived";
  review_status: ReviewStatus;
  /** Malware-scan lifecycle of the stored file (Phase 9). Only clean files are opened normally. */
  scan_status: ScanStatus;
  notes: string | null;
  expires_on: string | null;
  uploaded_by: string | null;
  uploaded_at: string;
  reviewed_at: string | null;
  archived_at: string | null;
  can_manage: boolean;
}

export type ChecklistKind = "onboarding" | "offboarding";
export type ChecklistStatus = "not_started" | "in_progress" | "completed" | "cancelled";
export type TaskStatus = "pending" | "completed" | "cancelled";

export interface ChecklistTask {
  id: string;
  title: string;
  description: string | null;
  assignee: { id: string; full_name: string } | null;
  due_date: string | null;
  status: TaskStatus;
  overdue: boolean;
  completed_at: string | null;
  completed_by: string | null;
  can_complete: boolean;
  employee_visible?: boolean;
  category?: string | null;
  from_template?: boolean;
}

export interface ChecklistProgress {
  total: number;
  completed: number;
  overdue: number;
}

export interface ChecklistSummary {
  id: string;
  kind: ChecklistKind;
  employee: EmployeeRef;
  department: string | null;
  status: ChecklistStatus;
  start_date?: string | null;
  target_date?: string | null;
  exit_date?: string | null;
  progress: ChecklistProgress;
  created_at: string;
  completed_at: string | null;
}

export type ExitReason = "resignation" | "termination" | "retirement" | "contract_end" | "mutual" | "other";

export interface ChecklistDetail extends ChecklistSummary {
  notes: string | null;
  reason_category?: ExitReason | null;
  reason_notes?: string | null;
  finalized_at?: string | null;
  account_deactivated?: boolean | null;
  tasks: ChecklistTask[];
  can_manage: boolean;
  can_finalize: boolean;
  template?: { id: string; name: string; version: number } | null;
}

export interface MyTask extends ChecklistTask {
  kind: ChecklistKind;
  record_id: string;
  employee: EmployeeRef;
}

export interface AppNotification {
  id: number;
  type: string;
  title: string;
  body: string | null;
  resource_type: string | null;
  resource_id: string | null;
  link: string | null;
  read_at: string | null;
  created_at: string;
  // Phase 11: delivery of the recipient's own copies (null = not requested).
  email_status?: "pending" | "sent" | "failed" | null;
  push_status?: "pending" | "accepted" | "failed" | null;
}

export interface AnnouncementAudience {
  all: boolean;
  department_ids: string[];
  location_ids: string[];
}

export interface Announcement {
  id: string;
  title: string;
  body: string;
  audience: AnnouncementAudience;
  status: "draft" | "published" | "archived";
  published_at: string | null;
  archived_at: string | null;
  created_by: string | null;
  created_at: string;
  updated_at: string;
  can_manage: boolean;
  read?: boolean;
}

export interface HeadcountReport {
  total: number;
  by_status: CountBucket[];
  by_employment_type: CountBucket[];
  accounts: CountBucket[];
  joined_in_period: number;
  exited_in_period: number;
  period_from: string | null;
  period_to: string | null;
}

export interface GroupRow {
  id: string | null;
  name: string;
  employees: number;
  active: number;
  probation: number;
  on_notice: number;
}

export interface ChecklistReport {
  by_status: CountBucket[];
  open_records: number;
  overdue_tasks: number;
  rows: {
    record_id: string;
    employee: string;
    employee_code: string;
    department: string | null;
    status: ChecklistStatus;
    date: string | null;
    tasks_total: number;
    tasks_completed: number;
    tasks_overdue: number;
  }[];
  total_rows: number;
  page: number;
  pages: number;
}

export interface DocumentCompletionReport {
  employees: number;
  required_categories: { category: string; employees_with: number; employees_missing: number }[];
  complete_employees: number;
  rows: { employee_id: string; employee: string; employee_code: string; department: string | null; missing: string[] }[];
  total_rows: number;
  page: number;
  pages: number;
}

export type ScanStatus = "pending_scan" | "scanning" | "clean" | "infected" | "scan_failed" | "quarantined" | "not_required" | "not_scanned";
