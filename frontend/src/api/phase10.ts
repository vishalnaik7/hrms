import { api } from "@/api/client";

export interface Paged<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}

const qs = (params: Record<string, string | number | boolean | null | undefined>) => {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== "") p.set(k, String(v));
  const s = p.toString();
  return s ? `?${s}` : "";
};

// --- Recruitment --------------------------------------------------------------------------------

export type RequisitionStatus = "draft" | "pending_approval" | "approved" | "rejected" | "published" | "paused" | "closed" | "archived";

export interface Requisition {
  id: string;
  code: string;
  title: string;
  description: string;
  department: { id: string; name: string } | null;
  hiring_manager: { id: string; name: string } | null;
  employment_type: string;
  workplace: string;
  location: string | null;
  skills: string[];
  min_experience_years: string | null;
  vacancies: number;
  salary_min: string | null;
  salary_max: string | null;
  salary_currency: string | null;
  salary_visible: boolean;
  priority: string;
  deadline: string | null;
  status: RequisitionStatus;
  applications: number;
}

export interface Stage {
  id: string;
  key: string;
  label: string;
  kind: "active" | "hired" | "rejected" | "withdrawn";
  position: number;
  active: boolean;
  count?: number;
}

export interface Candidate {
  id: string;
  first_name: string;
  last_name: string;
  full_name: string;
  email: string | null;
  phone: string | null;
  location: string | null;
  source: string;
  skills: string[];
  experience_years: string | null;
  certifications: string[];
  contact_visible: boolean;
  consent_at: string | null;
  status: string;
  documents?: { id: string; kind: string; file_name: string | null; scan_status: string; parse_status: string; created_at: string }[];
}

export interface Application {
  id: string;
  requisition_id: string;
  candidate: { id: string; full_name: string; skills: string[] };
  stage: Stage;
  status: "active" | "hired" | "rejected" | "withdrawn";
  rejection_reason: string | null;
  version: number;
  updated_at: string;
}

export interface Match {
  skills: { skill: string; status: "matched" | "unverified" | "missing"; evidence: string | null }[];
  coverage: { matched: number; required: number };
  experience: { required: string | null; candidate: string | null; status: string };
  notice: string;
}

export interface Interview {
  id: string;
  application_id: string;
  round: number;
  title: string;
  starts_at: string;
  ends_at: string;
  timezone: string;
  local_start: string;
  location: string | null;
  meeting_link: string | null;
  status: string;
  calendar_status: string;
  competencies: string[];
  panel: { user_id: string; name: string | null }[];
}

export interface Feedback {
  id: string;
  interviewer_id: string;
  ratings: { criterion: string; rating: number; evidence?: string | null }[];
  strengths: string | null;
  concerns: string | null;
  recommendation: string;
  status: "draft" | "submitted";
  revision: number;
}

export interface Offer {
  id: string;
  version: number;
  job_title: string;
  salary_amount: string | null;
  salary_currency: string | null;
  salary_visible: boolean;
  start_date: string | null;
  expires_on: string | null;
  status: string;
  preboarding_record_id: string | null;
}

const R = "/recruitment";
export const recruitmentApi = {
  requisitions: (p: { status?: string; q?: string; page?: number }) => api.get<Paged<Requisition>>(`${R}/requisitions${qs(p)}`),
  requisition: (id: string) => api.get<Requisition>(`${R}/requisitions/${id}`),
  createRequisition: (body: Record<string, unknown>) => api.post<Requisition>(`${R}/requisitions`, body),
  requisitionAction: (id: string, action: string, comment?: string) => api.post<Requisition>(`${R}/requisitions/${id}/${action}`, { comment }),
  history: (id: string) => api.get<{ from_status: string | null; to_status: string; comment: string | null; at: string }[]>(`${R}/requisitions/${id}/history`),
  pipeline: (id: string) => api.get<Stage[]>(`${R}/requisitions/${id}/pipeline`),
  stages: () => api.get<Stage[]>(`${R}/stages`),
  candidates: (p: { q?: string; page?: number }) => api.get<Paged<Candidate>>(`${R}/candidates${qs(p)}`),
  candidate: (id: string) => api.get<Candidate>(`${R}/candidates/${id}`),
  createCandidate: (body: Record<string, unknown>, force = false) => api.post<Candidate>(`${R}/candidates${force ? "?force=true" : ""}`, body),
  uploadDocument: (id: string, file: File) => api.upload<Candidate>(`${R}/candidates/${id}/documents`, file),
  parsed: (cid: string, did: string) => api.get<{ parse_status: string; parse_error: string | null; result: { skills: { value: string; excerpt: string }[]; experience_years: { value: number; excerpt: string } | null; limitations: string[] } | null }>(`${R}/candidates/${cid}/documents/${did}/parsed`),
  applyParsed: (cid: string, did: string, body: { skills: string[]; experience_years?: number | null }) => api.post<Candidate>(`${R}/candidates/${cid}/documents/${did}/apply`, body),
  notes: (id: string) => api.get<{ id: string; body: string; created_at: string }[]>(`${R}/candidates/${id}/notes`),
  addNote: (id: string, body: string) => api.post<{ id: string; body: string; created_at: string }[]>(`${R}/candidates/${id}/notes`, { body }),
  applications: (p: { requisition_id?: string; stage_id?: string; status?: string; page?: number; page_size?: number }) => api.get<Paged<Application>>(`${R}/applications${qs(p)}`),
  apply: (candidate_id: string, requisition_id: string) => api.post<Application>(`${R}/applications`, { candidate_id, requisition_id }),
  move: (id: string, stage_id: string, version: number) => api.post<Application>(`${R}/applications/${id}/move`, { stage_id, version }),
  reject: (id: string, reason: string) => api.post<Application>(`${R}/applications/${id}/reject`, { reason }),
  appHistory: (id: string) => api.get<{ to_stage: string | null; status: string; reason: string | null; at: string }[]>(`${R}/applications/${id}/history`),
  match: (id: string) => api.get<Match>(`${R}/applications/${id}/match`),
  interviews: (p: { application_id?: string; mine?: boolean }) => api.get<Interview[]>(`${R}/interviews${qs(p)}`),
  interview: (id: string) => api.get<Interview>(`${R}/interviews/${id}`),
  schedule: (aid: string, body: Record<string, unknown>) => api.post<Interview>(`${R}/applications/${aid}/interviews`, body),
  feedback: (iid: string) => api.get<Feedback[]>(`${R}/interviews/${iid}/feedback`),
  saveFeedback: (iid: string, body: Record<string, unknown>) => api.put<Feedback>(`${R}/interviews/${iid}/feedback`, body),
  offers: (aid: string) => api.get<Offer[]>(`${R}/applications/${aid}/offers`),
  createOffer: (aid: string, body: Record<string, unknown>) => api.post<Offer>(`${R}/applications/${aid}/offers`, body),
  offerAction: (oid: string, action: string, comment?: string) => api.post<Offer>(`${R}/offers/${oid}/${action}`, { comment }),
  offerResponse: (oid: string, accepted: boolean, note?: string) => api.post<Offer>(`${R}/offers/${oid}/response`, { accepted, note }),
  handoff: (oid: string) => api.post<Offer>(`${R}/offers/${oid}/handoff`, {}),
};

// --- Projects -----------------------------------------------------------------------------------

export interface TaskStatusDef {
  id: string;
  key: string;
  label: string;
  category: "todo" | "in_progress" | "done";
  active: boolean;
}

export interface Project {
  id: string;
  key: string;
  name: string;
  description: string;
  status: string;
  priority: string;
  start_date: string | null;
  target_date: string | null;
  budget_amount: string | null;
  budget_currency: string | null;
  budget_visible: boolean;
  track_time: boolean;
  archived: boolean;
  my_role: string | null;
  tasks_total: number;
  tasks_done: number;
  tasks_overdue: number;
  statuses?: TaskStatusDef[];
  members?: { user_id: string; role: string; name: string }[];
  milestones?: { id: string; name: string; due_date: string | null; status: string; tasks_total: number; tasks_done: number }[];
}

export interface Task {
  id: string;
  project_id: string;
  ref: string;
  title: string;
  description: string;
  assignee: { id: string; name: string | null } | null;
  priority: string;
  status: { id: string; key: string; label: string; category: string };
  due_date: string | null;
  labels: string[];
  version: number;
}

export const projectsApi = {
  list: (p: { q?: string; page?: number; archived?: boolean }) => api.get<Paged<Project>>(`/projects${qs(p)}`),
  get: (id: string) => api.get<Project>(`/projects/${id}`),
  create: (body: Record<string, unknown>) => api.post<Project>("/projects", body),
  setMember: (id: string, user_id: string, role: string | null) => api.put<Project["members"]>(`/projects/${id}/members`, { user_id, role }),
  addMilestone: (id: string, body: Record<string, unknown>) => api.post(`/projects/${id}/milestones`, body),
  tasks: (p: Record<string, string | number | boolean | undefined>) => api.get<Paged<Task>>(`/tasks${qs(p)}`),
  createTask: (pid: string, body: Record<string, unknown>) => api.post<Task>(`/projects/${pid}/tasks`, body),
  updateTask: (tid: string, body: Record<string, unknown>) => api.patch<Task>(`/tasks/${tid}`, body),
  task: (tid: string) => api.get<Task & { dependencies: { id: string; ref: string; title: string }[]; subtasks: { id: string; ref: string; title: string }[] }>(`/tasks/${tid}`),
  comments: (tid: string) => api.get<{ id: string; author: string | null; body: string; created_at: string }[]>(`/tasks/${tid}/comments`),
  addComment: (tid: string, body: string) => api.post<{ id: string; author: string | null; body: string; created_at: string }[]>(`/tasks/${tid}/comments`, { body }),
  workload: (pid: string) =>
    api.get<{ user_id: string | null; name: string; open_tasks: number; overdue_tasks: number; open_estimate_hours: string; done_tasks: number; logged_minutes: number | null; away_days_next_14: number | null }[]>(`/projects/${pid}/workload`),
  report: (pid: string) => api.get<{ by_status: { status: string; count: number }[]; overdue: number; effort?: { estimate_hours: string; logged_hours: string } }>(`/projects/${pid}/report`),
  activity: (pid: string) => api.get<{ action: string; actor: string | null; at: string }[]>(`/projects/${pid}/activity`),
};

// --- Assistant ----------------------------------------------------------------------------------

export interface AssistantStatus {
  provider: string;
  model: string | null;
  provider_configured: boolean;
  company_enabled: boolean;
  generation_available: boolean;
}

export interface PolicyAnswer {
  request_id: string;
  status: "answered" | "setup_required" | "insufficient_evidence" | "ungrounded" | "refused" | "unavailable";
  answer: string | null;
  citations: number[];
  sources: { index: number; title: string; version: number; heading: string | null; excerpt: string }[];
  notice: string;
}

export interface ToolDef {
  name: string;
  description: string;
  risk: "read" | "draft" | "approval";
}

export interface ToolResult {
  id: string;
  tool: string;
  risk: string;
  status: string;
  summary?: string;
  result?: Record<string, unknown> | null;
  error?: string | null;
}

export interface KnowledgeDoc {
  id: string;
  title: string;
  version: number;
  status: string;
  audience: string;
  source: string;
  error: string | null;
  chunks: number | null;
  effective_from: string | null;
}

export const assistantApi = {
  status: () => api.get<AssistantStatus>("/assistant/status"),
  ask: (question: string) => api.post<PolicyAnswer>("/assistant/policy-questions", { question }),
  feedback: (id: string, value: 1 | -1) => api.post<void>(`/assistant/requests/${id}/feedback`, { value }),
  tools: () => api.get<ToolDef[]>("/assistant/tools"),
  runTool: (name: string, args: Record<string, unknown>) => api.post<ToolResult>(`/assistant/tools/${name}`, { arguments: args }),
  confirm: (id: string) => api.post<ToolResult>(`/assistant/tool-calls/${id}/confirm`),
  reject: (id: string) => api.post<ToolResult>(`/assistant/tool-calls/${id}/reject`),
  chat: (message: string) => api.post<{ status: string; reply: string | null; tool: ToolResult | null; notice: string | null }>("/assistant/chat", { message }),
  knowledge: () => api.get<KnowledgeDoc[]>("/assistant/knowledge"),
  addKnowledge: (body: Record<string, unknown>) => api.post<KnowledgeDoc>("/assistant/knowledge", body),
  importPolicies: () => api.post<{ added: number }>("/assistant/knowledge/import-policies"),
  deleteKnowledge: (id: string) => api.delete<void>(`/assistant/knowledge/${id}`),
  setEnabled: (external_ai_enabled: boolean) => api.put<AssistantStatus>("/assistant/settings", { external_ai_enabled }),
  usage: () => api.get<{ by_day: { day: string; status: string; requests: number; input_tokens: number; output_tokens: number }[]; feedback: Record<string, number> }>("/assistant/usage"),
};
