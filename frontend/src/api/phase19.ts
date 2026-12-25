/** Phase 19 batch 1: roster planning and shift rotation, biometric device ingestion, compensatory
 * off and the public career portal. */
import { api, apiRequest } from "@/api/client";

export interface PageOf<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}

// --- Rosters ---------------------------------------------------------------------------------------

export type RosterStatus = "draft" | "submitted" | "approved" | "rejected" | "cancelled";
export type EntryKind = "shift" | "off";

export interface RosterRules {
  min_rest_hours: number;
  max_weekly_hours: number;
  max_consecutive_days: number;
  note: string;
}

export interface RosterSummary {
  id: string;
  name: string;
  department_id: string | null;
  department: string | null;
  period_start: string;
  period_end: string;
  status: RosterStatus;
  employees: number;
  entries: number;
  submitted_at: string | null;
  decided_at: string | null;
  published_at: string | null;
  version: number;
}

export interface RosterEntry {
  work_date: string;
  kind: EntryKind | null;
  shift_template_id: string | null;
  source: "manual" | "rotation" | "override";
  note: string | null;
  published_kind: EntryKind | null;
  published_shift_id: string | null;
}

export interface RosterShift {
  id: string;
  name: string;
  code: string;
  start_time: string;
  end_time: string;
  color: string | null;
  status: string;
}

export interface RosterDetail extends RosterSummary {
  note: string | null;
  decision_comment: string | null;
  employees_total: number;
  page: number;
  page_size: number;
  rows: { employee_id: string; employee_name: string; employee_code: string; entries: RosterEntry[] }[];
  shifts: RosterShift[];
  can_edit: boolean;
  can_submit: boolean;
  can_decide: boolean;
  can_revise: boolean;
  can_cancel: boolean;
  can_override: boolean;
}

export interface RosterConflict {
  employee_id: string;
  employee_name: string;
  work_date: string;
  code: string;
  severity: "error" | "warning";
  message: string;
}

export interface RosterEvent {
  id: number;
  action: string;
  from_status: string | null;
  to_status: string | null;
  actor: string | null;
  comment: string | null;
  data: Record<string, unknown> | null;
  created_at: string;
}

export interface ScheduleDay {
  work_date: string;
  is_working_day: boolean;
  day_type: "working" | "weekly_off" | "holiday";
  holiday_name: string | null;
  shift_id: string | null;
  shift_name: string | null;
  scheduled_start: string | null;
  scheduled_end: string | null;
  scheduled_minutes: number;
  source: "roster" | "assignment" | "calendar";
}

export interface TeamScheduleRow {
  employee_id: string;
  employee_name: string;
  days: { work_date: string; day_type: string; shift_id: string | null; shift_name: string | null }[];
}

export type AvailabilityKind = "unavailable" | "preferred_off" | "preferred_shift";

export interface Availability {
  id: string;
  employee_id: string;
  start_date: string;
  end_date: string;
  kind: AvailabilityKind;
  shift_template_id: string | null;
  note: string | null;
  status: "active" | "withdrawn";
  created_at: string;
}

export interface RotationPattern {
  id: string;
  name: string;
  unit: "day" | "week" | "month";
  steps: (string | null)[];
  rest_days: number[];
  status: "active" | "inactive";
  updated_at: string;
}

export interface RotationGroup {
  id: string;
  name: string;
  pattern_id: string;
  anchor_date: string;
  department_id: string | null;
  status: "active" | "inactive";
  members: { employee_id: string; employee_name: string; step_offset: number }[];
}

export interface EntryWrite {
  employee_id: string;
  work_date: string;
  kind: EntryKind;
  shift_template_id?: string | null;
  note?: string | null;
}

export type PatternWrite = Pick<RotationPattern, "name" | "unit" | "steps" | "rest_days"> & { status?: "active" | "inactive" };
export type GroupWrite = { name: string; pattern_id: string; anchor_date: string; department_id?: string | null; status?: "active" | "inactive" };

export const rosterApi = {
  rules: () => api.get<RosterRules>("/rosters/rules"),
  saveRules: (body: Omit<RosterRules, "note">) => api.put<RosterRules>("/rosters/rules", body),
  me: (start: string, end: string) => api.get<ScheduleDay[]>("/rosters/me", { start, end }),
  team: (start: string, end: string, page = 1) => api.get<PageOf<TeamScheduleRow>>("/rosters/team", { start, end, page }),
  availability: (q: { employee_id?: string; start?: string; end?: string } = {}) => api.get<Availability[]>("/rosters/availability", q),
  addAvailability: (body: { employee_id?: string | null; start_date: string; end_date: string; kind: AvailabilityKind; shift_template_id?: string | null; note?: string | null }) =>
    api.post<Availability>("/rosters/availability", body),
  withdrawAvailability: (id: string) => api.post<Availability>(`/rosters/availability/${id}/withdraw`),
  patterns: () => api.get<RotationPattern[]>("/rosters/rotation/patterns"),
  validatePattern: (body: PatternWrite) => api.post<{ valid: boolean; issues: { code: string; message: string }[] }>("/rosters/rotation/patterns/validate", body),
  createPattern: (body: PatternWrite) => api.post<RotationPattern>("/rosters/rotation/patterns", body),
  updatePattern: (id: string, body: PatternWrite) => api.put<RotationPattern>(`/rosters/rotation/patterns/${id}`, body),
  groups: () => api.get<RotationGroup[]>("/rosters/rotation/groups"),
  createGroup: (body: GroupWrite) => api.post<RotationGroup>("/rosters/rotation/groups", body),
  updateGroup: (id: string, body: GroupWrite) => api.put<RotationGroup>(`/rosters/rotation/groups/${id}`, body),
  setMembers: (id: string, members: { employee_id: string; step_offset: number }[]) => api.put<RotationGroup>(`/rosters/rotation/groups/${id}/members`, { members }),
  list: (q: { status?: string; department_id?: string; page?: number } = {}) => api.get<PageOf<RosterSummary>>("/rosters", q),
  create: (body: { name: string; department_id?: string | null; period_start: string; period_end: string; note?: string | null }) => api.post<RosterSummary>("/rosters", body),
  get: (id: string, page = 1) => api.get<RosterDetail>(`/rosters/${id}`, { page }),
  setEntries: (id: string, items: EntryWrite[], remove: { employee_id: string; work_date: string }[] = []) =>
    api.put<{ changed: number; removed: number; version: number }>(`/rosters/${id}/entries`, { items, remove }),
  applyRotation: (id: string, group_id: string, overwrite: boolean) =>
    api.post<{ created: number; updated: number; skipped: number; outside_department: number }>(`/rosters/${id}/apply-rotation`, { group_id, overwrite }),
  conflicts: (id: string) => api.get<{ items: RosterConflict[]; errors: number; warnings: number }>(`/rosters/${id}/conflicts`),
  submit: (id: string, comment?: string | null) => api.post<RosterSummary>(`/rosters/${id}/submit`, { comment: comment ?? null }),
  decide: (id: string, approve: boolean, comment?: string | null) => api.post<RosterSummary>(`/rosters/${id}/decide`, { approve, comment: comment ?? null }),
  revise: (id: string, reason: string) => api.post<RosterSummary>(`/rosters/${id}/revise`, { reason }),
  cancel: (id: string, reason: string) => api.post<RosterSummary>(`/rosters/${id}/cancel`, { reason }),
  override: (id: string, body: EntryWrite & { reason: string }) =>
    api.post<{ rule_warnings: { code: string; message: string }[] }>(`/rosters/${id}/override`, body),
  history: (id: string) => api.get<RosterEvent[]>(`/rosters/${id}/history`),
};

// --- Biometric devices -------------------------------------------------------------------------------

export type DeviceHealth = "online" | "stale" | "offline" | "never_connected" | "disabled";
export type EventStatus = "received" | "processed" | "duplicate" | "unmapped" | "failed" | "ignored";

export interface BiometricProvider {
  key: string;
  name: string;
  live: boolean;
  description: string;
}

export interface BiometricDevice {
  id: string;
  name: string;
  serial_number: string;
  provider: string;
  location_id: string | null;
  location: string | null;
  status: "active" | "disabled";
  health: DeviceHealth;
  secret_hint: string;
  duplicate_window_seconds: number;
  last_seen_at: string | null;
  last_event_at: string | null;
  last_error: string | null;
  created_at: string;
  last_24h?: Partial<Record<EventStatus, number>>;
}

export interface Enrollment {
  id: string;
  device_user_code: string;
  employee_id: string;
  employee_name: string;
  employee_code: string;
  created_at: string;
}

export interface BiometricEvent {
  id: number;
  device_id: string;
  device: string;
  device_event_id: string;
  device_user_code: string;
  employee_id: string | null;
  employee_name: string | null;
  occurred_at: string;
  direction: "in" | "out" | null;
  status: EventStatus;
  attempts: number;
  last_error: string | null;
  next_attempt_at: string | null;
  punch_id: string | null;
  received_at: string;
}

export interface ReconciliationRow {
  device_id: string;
  device: string | null;
  day: string;
  received: number;
  processed: number;
  duplicate: number;
  unmapped: number;
  failed: number;
  ignored: number;
  pending: number;
  punches: number;
  unreconciled: number;
}

export const biometricApi = {
  providers: () => api.get<BiometricProvider[]>("/biometric/providers"),
  devices: () => api.get<BiometricDevice[]>("/biometric/devices"),
  createDevice: (body: { name: string; serial_number: string; provider: string; location_id?: string | null; duplicate_window_seconds?: number }) =>
    api.post<BiometricDevice & { secret: string }>("/biometric/devices", body),
  updateDevice: (id: string, body: { name?: string; location_id?: string | null; duplicate_window_seconds?: number; status?: "active" | "disabled" }) =>
    api.patch<BiometricDevice>(`/biometric/devices/${id}`, body),
  rotateSecret: (id: string) => api.post<BiometricDevice & { secret: string }>(`/biometric/devices/${id}/rotate-secret`),
  enrollments: (q: { q?: string; page?: number } = {}) => api.get<PageOf<Enrollment>>("/biometric/enrollments", q),
  addEnrollment: (device_user_code: string, employee_id: string) =>
    api.post<{ id: string; requeued_events: number }>("/biometric/enrollments", { device_user_code, employee_id }),
  removeEnrollment: (id: string) => api.delete(`/biometric/enrollments/${id}`),
  events: (q: { status?: string; device_id?: string; start?: string; end?: string; page?: number } = {}) => api.get<PageOf<BiometricEvent>>("/biometric/events", q),
  retry: (body: { event_ids?: number[]; status?: "failed" | "unmapped" }) => api.post<Record<string, number>>("/biometric/events/retry", body),
  reconciliation: (start: string, end: string) =>
    api.get<{ items: ReconciliationRow[]; totals: Record<string, number> }>("/biometric/reconciliation", { start, end }),
  health: () => api.get<BiometricDevice[]>("/biometric/health"),
};

// --- Compensatory off ----------------------------------------------------------------------------------

export type CompOffStatus = "pending" | "approved" | "rejected" | "cancelled" | "revoked";

export interface CompOffSettings {
  enabled: boolean;
  leave_type_id: string | null;
  leave_type: string | null;
  validity_days: number;
  half_day_minutes: number;
  full_day_minutes: number;
  allow_weekly_off: boolean;
  allow_holiday: boolean;
  allow_working_day_extra: boolean;
  working_day_extra_minutes: number;
  request_window_days: number;
  updated_at: string | null;
}

export interface EligibleDay {
  work_date: string;
  eligible: boolean;
  max_days: string | null;
  reason: string | null;
  day_type: string;
  worked_minutes: number;
  scheduled_minutes: number;
  extra_minutes?: number;
}

export interface CompOffRequest {
  id: string;
  employee_id: string;
  employee_name: string | null;
  work_date: string;
  day_type: string;
  worked_minutes: number;
  extra_minutes: number;
  days: string;
  reason: string;
  status: CompOffStatus;
  review_comment: string | null;
  reviewed_at: string | null;
  expires_on: string | null;
  expired_days: string | null;
  created_at: string;
}

export interface CompOffBalance {
  enabled: boolean;
  leave_type_id?: string | null;
  balance: string;
  credits: CompOffRequest[];
  usage: { kind: string; days: string; effective_date: string; note: string | null }[];
}

export type CompOffSettingsWrite = Omit<CompOffSettings, "leave_type" | "updated_at"> & { create_leave_type?: boolean };

export const compOffApi = {
  settings: () => api.get<CompOffSettings>("/comp-off/settings"),
  saveSettings: (body: CompOffSettingsWrite) => api.put<CompOffSettings>("/comp-off/settings", body),
  eligible: () => api.get<{ items: EligibleDay[]; checked_days: number }>("/comp-off/eligible-days"),
  balance: (employee_id?: string) => api.get<CompOffBalance>("/comp-off/balance", { employee_id }),
  requests: (q: { scope?: "mine" | "team"; status?: string; page?: number } = {}) => api.get<PageOf<CompOffRequest>>("/comp-off/requests", q),
  create: (body: { work_date: string; days: string; reason: string }) => api.post<CompOffRequest>("/comp-off/requests", body),
  decide: (id: string, approve: boolean, comment?: string | null) => api.post<CompOffRequest>(`/comp-off/requests/${id}/decide`, { approve, comment: comment ?? null }),
  cancel: (id: string) => api.post<CompOffRequest>(`/comp-off/requests/${id}/cancel`),
  revoke: (id: string, reason: string) => api.post<CompOffRequest>(`/comp-off/requests/${id}/revoke`, { reason }),
};

// --- Career portal -----------------------------------------------------------------------------------

export interface CareerSiteSettings {
  enabled: boolean;
  headline: string | null;
  intro: string | null;
  privacy_notice: string | null;
  min_fill_seconds: number;
  updated_at?: string | null;
  applications_this_month?: number;
  published_jobs?: number;
}

export interface PublicSite {
  company: string;
  headline: string | null;
  intro: string | null;
  privacy_notice: string | null;
}

export interface PublicJob {
  id: string;
  title: string;
  department: string | null;
  location: string | null;
  employment_type: string;
  workplace: string;
  published_at: string | null;
  deadline: string | null;
  salary?: { min: string; max: string | null; currency: string | null };
  description?: string;
  skills?: string[];
  min_experience_years?: string | null;
}

export interface ApplicationReceipt {
  reference: string;
  status_token: string;
  job_title: string;
  message: string;
}

export interface ApplicationForm {
  first_name: string;
  last_name: string;
  email: string;
  phone?: string;
  location?: string;
  cover_note?: string;
  consent: boolean;
  form_token: string;
  /** Honeypot: never shown to people; must stay empty. */
  website?: string;
  /** Job-board channel id from the feed link (?ch=). */
  channel?: string;
}

export const careersAdminApi = {
  settings: () => api.get<CareerSiteSettings>("/recruitment/careers/settings"),
  save: (body: Omit<CareerSiteSettings, "updated_at" | "applications_this_month" | "published_jobs">) => api.put<CareerSiteSettings>("/recruitment/careers/settings", body),
};

export const careersApi = {
  site: () => api.get<PublicSite>("/careers/site"),
  jobs: (q: { q?: string; department?: string; location?: string; page?: number } = {}) =>
    api.get<PageOf<PublicJob> & { departments: string[] }>("/careers/jobs", q),
  job: (id: string) => api.get<PublicJob>(`/careers/jobs/${id}`),
  form: (id: string) => api.get<{ token: string; expires_in: number }>(`/careers/jobs/${id}/form`),
  apply: (id: string, data: ApplicationForm, resume: File) => {
    const form = new FormData();
    for (const [k, v] of Object.entries(data)) if (v !== undefined && v !== null) form.append(k, typeof v === "boolean" ? String(v) : v);
    form.append("resume", resume);
    return apiRequest<ApplicationReceipt>(`/careers/jobs/${id}/apply`, { method: "POST", form });
  },
  status: (reference: string, token: string) =>
    api.post<{ reference: string; job_title: string; submitted_at: string; status: "received" | "in_review" | "offer_accepted" | "closed" }>("/careers/status", { reference, token }),
};

/** ISO dates helpers (local calendar days). */
export function isoDay(d: Date): string {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

export function addDays(iso: string, n: number): string {
  const [y, m, d] = iso.split("-").map(Number);
  return isoDay(new Date(y!, m! - 1, d! + n));
}

export function daysBetween(start: string, end: string): string[] {
  const out: string[] = [];
  for (let d = start; d <= end && out.length < 100; d = addDays(d, 1)) out.push(d);
  return out;
}

export function mondayOf(day: Date): string {
  const d = new Date(day.getFullYear(), day.getMonth(), day.getDate());
  d.setDate(d.getDate() - ((d.getDay() + 6) % 7));
  return isoDay(d);
}

export const minutesLabel = (m: number) => `${Math.floor(m / 60)}h${m % 60 ? ` ${m % 60}m` : ""}`;
