/** Phase 19 batch 2: job board channels, ATS connections, succession planning, the 9-box grid and
 * career paths. */
import { api } from "@/api/client";

import type { PageOf } from "./phase19";

// --- Job boards ------------------------------------------------------------------------------------

export interface BoardProvider {
  key: string;
  name: string;
  kind: string;
  live: boolean;
  description: string;
}

export interface Channel {
  id: string;
  name: string;
  provider: string;
  provider_name: string;
  live: boolean;
  status: "active" | "disabled";
  auto_post: boolean;
  token_hint: string | null;
  last_fetched_at: string | null;
  fetch_count: number;
  live_postings: number;
  applications: number;
  hired: number;
  created_at: string;
}

export type ChannelWithToken = Channel & { feed_token: string; feed_urls: { xml: string | null; json: string | null } };

export interface Posting {
  id: string;
  channel_id: string;
  channel: string;
  provider: string;
  status: "live" | "pending" | "failed" | "removed";
  visible: boolean;
  posted_at: string | null;
  removed_at: string | null;
  applications: number;
}

const JB = "/recruitment/job-boards";
export const jobBoardsApi = {
  providers: () => api.get<BoardProvider[]>(`${JB}/providers`),
  channels: () => api.get<Channel[]>(`${JB}/channels`),
  create: (body: { provider: string; name: string; auto_post: boolean }) => api.post<ChannelWithToken>(`${JB}/channels`, body),
  update: (id: string, body: { name?: string; status?: "active" | "disabled"; auto_post?: boolean }) => api.patch<Channel>(`${JB}/channels/${id}`, body),
  rotate: (id: string) => api.post<ChannelWithToken>(`${JB}/channels/${id}/rotate-token`, {}),
  postings: (requisitionId: string) => api.get<Posting[]>(`${JB}/requisitions/${requisitionId}/postings`),
  post: (requisitionId: string, channelIds: string[]) => api.post<Posting[]>(`${JB}/requisitions/${requisitionId}/postings`, { channel_ids: channelIds }),
  unpost: (requisitionId: string, channelId: string) => api.delete<Posting[]>(`${JB}/requisitions/${requisitionId}/postings/${channelId}`),
};

// --- ATS -------------------------------------------------------------------------------------------

export interface AtsProvider {
  key: string;
  name: string;
  live: boolean;
  description: string;
}

export type AtsEventStatus = "received" | "processed" | "failed" | "ignored";

export interface AtsConnection {
  id: string;
  name: string;
  provider: string;
  status: "active" | "disabled";
  secret_hint: string;
  source_label: string | null;
  endpoint_path: string;
  last_received_at: string | null;
  last_error: string | null;
  events: Partial<Record<AtsEventStatus, number>>;
  mappings: number;
  created_at: string;
}

export interface AtsMapping {
  id: string;
  external_job_id: string;
  requisition_id: string;
  requisition: string;
  requisition_status: string;
}

export interface AtsEvent {
  id: number;
  external_event_id: string;
  event_type: string;
  job_id: string | null;
  email: string | null;
  status: AtsEventStatus;
  attempts: number;
  last_error: string | null;
  next_attempt_at: string | null;
  candidate_id: string | null;
  application_id: string | null;
  received_at: string;
  processed_at: string | null;
}

const ATS = "/recruitment/ats";
export const atsApi = {
  providers: () => api.get<AtsProvider[]>(`${ATS}/providers`),
  connections: () => api.get<AtsConnection[]>(`${ATS}/connections`),
  create: (body: { provider: string; name: string; source_label: string | null }) => api.post<AtsConnection & { secret: string }>(`${ATS}/connections`, body),
  update: (id: string, body: { status?: "active" | "disabled"; source_label?: string | null }) => api.patch<AtsConnection>(`${ATS}/connections/${id}`, body),
  rotate: (id: string) => api.post<AtsConnection & { secret: string }>(`${ATS}/connections/${id}/rotate-secret`, {}),
  mappings: (id: string) => api.get<AtsMapping[]>(`${ATS}/connections/${id}/mappings`),
  addMapping: (id: string, body: { external_job_id: string; requisition_id: string }) =>
    api.post<{ id: string; requeued_events: number }>(`${ATS}/connections/${id}/mappings`, body),
  removeMapping: (id: string, mappingId: string) => api.delete(`${ATS}/connections/${id}/mappings/${mappingId}`),
  events: (id: string, q: { status?: string; page?: number } = {}) => api.get<PageOf<AtsEvent>>(`${ATS}/connections/${id}/events`, q),
  retry: (id: string, eventIds?: number[]) => api.post<Record<string, number>>(`${ATS}/connections/${id}/events/retry`, { event_ids: eventIds ?? null }),
};

// --- Succession ------------------------------------------------------------------------------------

export type Level = "low" | "medium" | "high";
export type Readiness = "ready_now" | "one_to_two_years" | "three_plus_years";
export type NominationStatus = "nominated" | "approved" | "rejected" | "withdrawn";

export const READINESS_LABEL: Record<Readiness, string> = {
  ready_now: "Ready now",
  one_to_two_years: "Ready in 1–2 years",
  three_plus_years: "Ready in 3+ years",
};

export interface CriticalRole {
  id: string;
  title: string;
  designation_id: string | null;
  designation: string | null;
  department_id: string | null;
  department: string | null;
  incumbent_employee_id: string | null;
  incumbent: string | null;
  criticality: Level;
  vacancy_risk: Level;
  notes: string | null;
  status: "active" | "archived";
  bench: { ready_now: number; one_to_two_years: number; three_plus_years: number; pending: number };
  at_risk: boolean;
  updated_at: string;
}

export interface Nomination {
  id: string;
  employee_id: string;
  employee_name: string;
  employee_code: string;
  current_designation: string | null;
  readiness: Readiness;
  rationale: string;
  development_plan: string | null;
  status: NominationStatus;
  nominated_by: string | null;
  decided_by: string | null;
  decided_at: string | null;
  decision_comment: string | null;
  created_at: string;
  can_decide: boolean;
}

export type RoleDetail = CriticalRole & { nominations: Nomination[] };

export interface RoleWrite {
  title: string;
  designation_id: string | null;
  department_id: string | null;
  incumbent_employee_id: string | null;
  criticality: Level;
  vacancy_risk: Level;
  notes: string | null;
  status?: "active" | "archived";
}

export const successionApi = {
  roles: (status: "active" | "archived" = "active") =>
    api.get<{ items: CriticalRole[]; summary: { roles: number; at_risk: number; with_ready_now: number; pending_nominations: number } }>("/succession/roles", { status }),
  role: (id: string) => api.get<RoleDetail>(`/succession/roles/${id}`),
  createRole: (body: RoleWrite) => api.post<RoleDetail>("/succession/roles", body),
  updateRole: (id: string, body: RoleWrite) => api.put<RoleDetail>(`/succession/roles/${id}`, body),
  nominate: (roleId: string, body: { employee_id: string; readiness: Readiness; rationale: string; development_plan: string | null }) =>
    api.post<RoleDetail>(`/succession/roles/${roleId}/nominations`, body),
  updateNomination: (id: string, body: { readiness?: Readiness; development_plan?: string | null }) => api.patch<RoleDetail>(`/succession/nominations/${id}`, body),
  decide: (id: string, approve: boolean, comment: string | null) => api.post<RoleDetail>(`/succession/nominations/${id}/decide`, { approve, comment }),
  withdraw: (id: string, reason: string) => api.post<RoleDetail>(`/succession/nominations/${id}/withdraw`, { reason }),
};

// --- 9-box -----------------------------------------------------------------------------------------

export interface TalentCycle {
  id: string;
  name: string;
  status: string;
  period_end: string;
}

export interface GridPerson {
  employee_id: string;
  employee_name: string;
  employee_code: string;
  department: string | null;
  final_rating: number | null;
  potential: number | null;
  potential_status: "draft" | "submitted" | "calibrated" | null;
  calibrated: boolean;
}

export interface TalentGrid {
  cycle: { id: string; name: string; status: string };
  boxes: { performance: number; potential: number; performance_level: Level; potential_level: Level; label: string; count: number }[];
  placed: (GridPerson & { performance: number; box: string })[];
  not_placed: (GridPerson & { reason: string })[];
  rules: string;
}

export interface Assessment {
  id: string;
  cycle_id: string;
  employee_id: string;
  potential: number;
  rationale: string;
  status: "draft" | "submitted" | "calibrated";
  assessed_by: string | null;
  submitted_at: string | null;
  calibrated_potential: number | null;
  calibration_note: string | null;
  calibrated_by: string | null;
  calibrated_at: string | null;
  version: number;
}

export const talentApi = {
  cycles: () => api.get<TalentCycle[]>("/talent/cycles"),
  grid: (cycleId: string, departmentId?: string) => api.get<TalentGrid>(`/talent/cycles/${cycleId}/grid`, departmentId ? { department_id: departmentId } : {}),
  assessment: (cycleId: string, employeeId: string) => api.get<Assessment | null>(`/talent/cycles/${cycleId}/assessments/${employeeId}`),
  assess: (cycleId: string, employeeId: string, body: { potential: number; rationale: string; submit: boolean; version: number | null }) =>
    api.put<Assessment>(`/talent/cycles/${cycleId}/assessments/${employeeId}`, body),
  calibrate: (cycleId: string, employeeId: string, potential: number, note: string) =>
    api.post<Assessment>(`/talent/cycles/${cycleId}/assessments/${employeeId}/calibrate`, { potential, note }),
};

// --- Career paths ----------------------------------------------------------------------------------

export interface PathStep {
  id: string;
  from_designation_id: string;
  from_designation: string | null;
  to_designation_id: string;
  to_designation: string | null;
  min_months_in_role: number;
  min_rating: number | null;
  expectations: string | null;
  position: number;
}

export interface CareerPath {
  id: string;
  name: string;
  description: string | null;
  status: "active" | "archived";
  steps: PathStep[];
  updated_at: string;
}

export type CheckStatus = "met" | "not_met" | "unknown";

export interface NextStep {
  step_id: string;
  path: string;
  to_designation_id: string;
  to_designation: string | null;
  expectations: string | null;
  checks: { item: "time_in_role" | "rating" | "skill"; label: string; status: CheckStatus; detail: string }[];
  met: number;
  total: number;
  skill_gaps: { skill: string; required: number; current: number | null }[];
  interest: { id: string; note: string | null; created_at: string } | null;
}

export interface MyCareer {
  employee_id: string;
  employee_name: string;
  designation: string | null;
  in_role_since: string;
  months_in_role: number;
  latest_rating: number | null;
  steps: NextStep[];
  note: string;
}

export interface CareerInterest {
  id: string;
  employee_id: string;
  employee_name: string;
  to_designation: string | null;
  note: string | null;
  status: "open" | "discussed" | "withdrawn";
  response: string | null;
  created_at: string;
  responded_at: string | null;
}

export const careerPathsApi = {
  paths: () => api.get<CareerPath[]>("/career-paths"),
  create: (body: { name: string; description: string | null }) => api.post<CareerPath>("/career-paths", body),
  update: (id: string, body: { name: string; description: string | null; status?: "active" | "archived" }) => api.put<CareerPath>(`/career-paths/${id}`, body),
  addStep: (
    id: string,
    body: { from_designation_id: string; to_designation_id: string; min_months_in_role: number; min_rating: number | null; expectations: string | null },
  ) => api.post<CareerPath>(`/career-paths/${id}/steps`, body),
  removeStep: (id: string, stepId: string) => api.delete<CareerPath>(`/career-paths/${id}/steps/${stepId}`),
  mine: (employeeId?: string) => api.get<MyCareer>("/career-paths/me", employeeId ? { employee_id: employeeId } : {}),
  interests: (status?: string) => api.get<CareerInterest[]>("/career-paths/interests", status ? { status } : {}),
  express: (stepId: string, note: string | null) => api.post<{ id: string; status: string }>("/career-paths/interests", { step_id: stepId, note }),
  withdraw: (id: string) => api.post<{ id: string; status: string }>(`/career-paths/interests/${id}/withdraw`, {}),
  respond: (id: string, response: string) => api.post(`/career-paths/interests/${id}/respond`, { response }),
};
