/** Phase 19 batch 3: learning paths, course assessments, course content, the HR helpdesk and HR
 * letters. */
import { api, apiRequest, downloadFile } from "@/api/client";

import type { PageOf } from "./phase19";

// --- Learning paths --------------------------------------------------------------------------------

export interface LearningPath {
  id: string;
  title: string;
  description: string | null;
  sequential: boolean;
  status: "draft" | "published" | "archived";
  steps: { id: string; course_id: string; course_title: string; course_status: string; position: number; required: boolean }[];
  assigned?: number;
  completed?: number;
}

export type StepState = "completed" | "in_progress" | "locked" | "available";

export interface PathProgress {
  id: string;
  path_id: string;
  path_title: string;
  sequential: boolean;
  employee_id: string;
  status: "active" | "completed" | "cancelled";
  source: "self" | "assigned";
  due_date: string | null;
  completed_at: string | null;
  required_done: number;
  required_total: number;
  steps: { step_id: string; course_id: string; course_title: string; required: boolean; state: StepState; enrolment_id: string | null; progress: number }[];
}

export interface PathReport {
  path: LearningPath;
  items: { assignment_id: string; employee_id: string; employee_name: string; status: string; due_date: string | null; overdue: boolean; required_done: number; required_total: number }[];
}

export interface PathWrite {
  title: string;
  description?: string | null;
  sequential: boolean;
  status?: "draft" | "published" | "archived";
}

export const pathsApi = {
  list: () => api.get<LearningPath[]>("/learning/paths"),
  create: (body: PathWrite) => api.post<LearningPath>("/learning/paths", body),
  update: (id: string, body: PathWrite) => api.put<LearningPath>(`/learning/paths/${id}`, body),
  setSteps: (id: string, steps: { course_id: string; required: boolean }[]) => api.put<LearningPath>(`/learning/paths/${id}/steps`, { steps }),
  assign: (id: string, body: { employee_ids?: string[]; due_date?: string | null }) => api.post<PathProgress[]>(`/learning/paths/${id}/assignments`, body),
  report: (id: string) => api.get<PathReport>(`/learning/paths/${id}/report`),
  mine: (employeeId?: string) => api.get<PathProgress[]>("/learning/my-paths", { employee_id: employeeId }),
  startStep: (assignmentId: string, stepId: string) => api.post<PathProgress>(`/learning/path-assignments/${assignmentId}/steps/${stepId}/start`),
  cancel: (assignmentId: string) => api.post<PathProgress>(`/learning/path-assignments/${assignmentId}/cancel`),
};

// --- Assessments -----------------------------------------------------------------------------------

export type QuestionKind = "single" | "multiple" | "true_false";

export interface QuestionWrite {
  kind: QuestionKind;
  prompt: string;
  options: { id: string; text: string }[];
  correct: string[];
  points: number;
  explanation?: string | null;
}

export interface Assessment {
  id: string;
  course_id: string;
  title: string;
  instructions: string | null;
  pass_mark: number;
  max_attempts: number;
  time_limit_minutes: number | null;
  required_for_completion: boolean;
  status: "draft" | "published" | "archived";
  questions_count: number;
  total_points: number;
  attempts: number;
  questions: (QuestionWrite & { id: string; position?: number })[];
}

export interface Attempt {
  id: string;
  attempt_no: number;
  status: "in_progress" | "submitted" | "expired";
  started_at: string;
  deadline_at: string | null;
  submitted_at: string | null;
  score_pct: number | string | null;
  score_points: number | null;
  max_points: number | null;
  passed: boolean | null;
  pass_mark: number;
  attempts_left: number | null;
  questions?: { id: string; kind: QuestionKind; prompt: string; options: { id: string; text: string }[]; points: number }[];
  answers?: Record<string, string[]>;
  review?: { question_id: string; correct: boolean; correct_options: string[]; explanation: string | null }[];
  enrolment_status?: string;
  employee_name?: string;
}

export type AssessmentWrite = Omit<Assessment, "id" | "course_id" | "questions_count" | "total_points" | "attempts" | "questions"> & { questions?: QuestionWrite[] };

export const assessmentApi = {
  get: (courseId: string) => api.get<Assessment | null>(`/learning/courses/${courseId}/assessment`),
  save: (courseId: string, body: AssessmentWrite) => api.put<Assessment>(`/learning/courses/${courseId}/assessment`, body),
  results: (courseId: string) => api.get<Attempt[]>(`/learning/courses/${courseId}/assessment/results`),
  mine: (courseId: string) => api.get<Assessment & { my_attempts: Attempt[] }>(`/learning/courses/${courseId}/assessment/me`),
  start: (courseId: string) => api.post<Attempt>(`/learning/courses/${courseId}/assessment/attempts`),
  submit: (courseId: string, attemptId: string, answers: Record<string, string[]>) =>
    api.post<Attempt>(`/learning/courses/${courseId}/assessment/attempts/${attemptId}/submit`, { answers }),
};

// --- Course content --------------------------------------------------------------------------------

export interface CourseModule {
  id: string;
  title: string;
  kind: "document" | "link" | "video_link" | "text";
  url: string | null;
  body: string | null;
  duration_minutes: number | null;
  required: boolean;
  status: "active" | "archived";
  position: number;
  file: { name: string; content_type: string; size_bytes: number; available: boolean; scan_status: string } | null;
  external: boolean;
  done: boolean | null;
}

export interface ModuleList {
  course_id: string;
  enrolment_id: string | null;
  enrolment_status: string | null;
  can_open: boolean;
  modules: CourseModule[];
}

export const contentApi = {
  list: (courseId: string) => api.get<ModuleList>(`/learning/courses/${courseId}/modules`),
  add: (courseId: string, body: { kind: "link" | "video_link" | "text"; title: string; url?: string; body?: string; duration_minutes?: number | null; required: boolean }) =>
    api.post<CourseModule>(`/learning/courses/${courseId}/modules`, body),
  upload: (courseId: string, file: File, title: string, required: boolean) => {
    const form = new FormData();
    form.append("file", file);
    form.append("title", title);
    form.append("required", String(required));
    return apiRequest<CourseModule>(`/learning/courses/${courseId}/modules/upload`, { method: "POST", form });
  },
  update: (courseId: string, moduleId: string, body: Partial<Pick<CourseModule, "title" | "url" | "body" | "required" | "status" | "position">>) =>
    api.patch<CourseModule>(`/learning/courses/${courseId}/modules/${moduleId}`, body),
  done: (courseId: string, moduleId: string) => api.post<ModuleList>(`/learning/courses/${courseId}/modules/${moduleId}/done`),
  download: (courseId: string, m: CourseModule) => downloadFile(`/learning/courses/${courseId}/modules/${m.id}/file`, m.file?.name ?? "module"),
};

// --- Helpdesk --------------------------------------------------------------------------------------

export type TicketStatus = "open" | "in_progress" | "waiting" | "resolved" | "closed";
export type Priority = "low" | "normal" | "high" | "urgent";

export interface HelpdeskCategory {
  id: string;
  name: string;
  description: string | null;
  confidential: boolean;
  first_response_hours: number;
  resolution_hours: number;
  active: boolean;
}

export interface TicketSummary {
  id: string;
  number: string;
  subject: string;
  category_id: string;
  category: string | null;
  priority: Priority;
  status: TicketStatus;
  confidential: boolean;
  requester: string | null;
  assignee_user_id: string | null;
  assignee: string | null;
  created_at: string;
  updated_at: string;
  first_responded_at: string | null;
  resolved_at: string | null;
  closed_at: string | null;
  satisfaction: number | null;
  first_response_due_at: string;
  resolution_due_at: string;
  first_response_breached: boolean;
  resolution_breached: boolean;
}

export interface TicketMessage {
  id: number;
  kind: string;
  body: string | null;
  internal: boolean;
  author: string | null;
  mine: boolean;
  created_at: string;
  file: { id: string; name: string; available: boolean } | null;
}

export interface TicketDetail extends TicketSummary {
  description: string;
  satisfaction_comment: string | null;
  role: "requester" | "agent";
  can_reopen: boolean;
  messages: TicketMessage[];
}

export type CategoryWrite = Omit<HelpdeskCategory, "id">;

export interface HelpdeskReport {
  by_status: Record<string, number>;
  by_category: { category: string | null; count: number }[];
  resolution_within_target_pct: number | null;
  first_response_within_target_pct: number | null;
  average_satisfaction: number | null;
  open_past_target: number;
  note: string;
}

export const helpdeskApi = {
  categories: (includeInactive = false) => api.get<HelpdeskCategory[]>("/helpdesk/categories", { include_inactive: includeInactive || undefined }),
  createCategory: (body: CategoryWrite) => api.post<HelpdeskCategory>("/helpdesk/categories", body),
  updateCategory: (id: string, body: CategoryWrite) => api.put<HelpdeskCategory>(`/helpdesk/categories/${id}`, body),
  create: (body: { category_id: string; subject: string; description: string; priority: Priority }) => api.post<TicketDetail>("/helpdesk/tickets", body),
  mine: (page = 1) => api.get<PageOf<TicketSummary>>("/helpdesk/tickets/mine", { page }),
  queue: (q: { status?: string; category_id?: string; mine?: boolean; breached?: boolean; q?: string; page?: number }) =>
    api.get<PageOf<TicketSummary>>("/helpdesk/queue", {
      status: q.status || undefined,
      category_id: q.category_id || undefined,
      mine: q.mine || undefined,
      breached: q.breached || undefined,
      q: q.q || undefined,
      page: q.page,
    }),
  report: () => api.get<HelpdeskReport>("/helpdesk/report"),
  get: (id: string) => api.get<TicketDetail>(`/helpdesk/tickets/${id}`),
  update: (id: string, body: { priority?: Priority; category_id?: string }) => api.patch<TicketDetail>(`/helpdesk/tickets/${id}`, body),
  reply: (id: string, body: string, internal: boolean) => api.post<TicketDetail>(`/helpdesk/tickets/${id}/messages`, { body, internal }),
  attach: (id: string, file: File, internal: boolean) => {
    const form = new FormData();
    form.append("file", file);
    form.append("internal", String(internal));
    return apiRequest<TicketDetail>(`/helpdesk/tickets/${id}/attachments`, { method: "POST", form });
  },
  download: (id: string, m: TicketMessage) => downloadFile(`/helpdesk/tickets/${id}/messages/${m.id}/file`, m.file?.name ?? "attachment"),
  assignable: (id: string) => api.get<{ user_id: string; name: string | null }[]>(`/helpdesk/tickets/${id}/assignable`),
  assign: (id: string, userId: string | null) => api.post<TicketDetail>(`/helpdesk/tickets/${id}/assign`, { user_id: userId }),
  transition: (id: string, body: { to: TicketStatus; note?: string | null; satisfaction?: number | null; comment?: string | null }) =>
    api.post<TicketDetail>(`/helpdesk/tickets/${id}/transition`, body),
};

// --- HR letters ------------------------------------------------------------------------------------

export type LetterKind = "employment_verification" | "experience" | "address_proof" | "salary_certificate" | "relieving" | "noc" | "custom";
export type LetterStatus = "requested" | "pending_approval" | "approved" | "rejected" | "issued" | "cancelled";

export const LETTER_KIND_LABEL: Record<LetterKind, string> = {
  employment_verification: "Employment verification",
  experience: "Experience letter",
  address_proof: "Address proof",
  salary_certificate: "Salary certificate",
  relieving: "Relieving letter",
  noc: "No-objection certificate",
  custom: "Other",
};

export interface LetterTemplate {
  id: string;
  name: string;
  kind: LetterKind;
  subject?: string;
  body?: string;
  sensitive: boolean;
  employee_requestable?: boolean;
  status?: "active" | "archived";
  version?: number;
  placeholders?: string[];
}

export interface HrLetter {
  id: string;
  number: string;
  template_id: string;
  template: string | null;
  kind: LetterKind | null;
  employee_id: string;
  employee_name: string | null;
  purpose: string | null;
  addressee: string | null;
  sensitive: boolean;
  status: LetterStatus;
  subject: string | null;
  body: string | null;
  requested_by: string | null;
  prepared_by: string | null;
  approver: string | null;
  decided_at: string | null;
  decision_comment: string | null;
  issued_at: string | null;
  issued_by: string | null;
  sha256: string | null;
  created_at: string;
  can_approve: boolean;
  can_issue: boolean;
}

export interface TemplateWrite {
  name: string;
  kind: LetterKind;
  subject: string;
  body: string;
  sensitive: boolean;
  employee_requestable: boolean;
  status?: "active" | "archived";
}

export const lettersApi = {
  fields: () => api.get<{ key: string; label: string; sensitive: boolean }[]>("/letters/fields"),
  templates: () => api.get<LetterTemplate[]>("/letters/templates"),
  createTemplate: (body: TemplateWrite) => api.post<LetterTemplate>("/letters/templates", body),
  updateTemplate: (id: string, body: TemplateWrite) => api.put<LetterTemplate>(`/letters/templates/${id}`, body),
  list: (scope: "mine" | "all", status = "", page = 1) => api.get<PageOf<HrLetter>>("/letters", { scope, status: status || undefined, page }),
  request: (body: { template_id: string; purpose?: string | null; addressee?: string | null }) => api.post<HrLetter>("/letters/requests", body),
  prepare: (body: { letter_id?: string; template_id?: string; employee_id?: string; purpose?: string | null; addressee?: string | null }) =>
    api.post<HrLetter>("/letters/prepare", body),
  decide: (id: string, approve: boolean, comment?: string | null) => api.post<HrLetter>(`/letters/${id}/decision`, { approve, comment }),
  issue: (id: string) => api.post<HrLetter>(`/letters/${id}/issue`),
  cancel: (id: string, reason: string) => api.post<HrLetter>(`/letters/${id}/cancel`, { reason }),
  download: (l: HrLetter) => downloadFile(`/letters/${l.id}/pdf`, `${l.number}.pdf`),
};
