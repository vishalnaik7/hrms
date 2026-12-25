import { api } from "@/api/client";

export interface Paged<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}

// --- Performance ---------------------------------------------------------------------------------

export interface KeyResult {
  id?: string;
  title: string;
  start_value: string | number;
  target_value: string | number;
  current_value?: string | number | null;
  unit?: string | null;
}

export interface Goal {
  id: string;
  employee_id: string;
  employee_name: string | null;
  cycle_id: string | null;
  parent_goal_id: string | null;
  title: string;
  description: string;
  weight: number;
  status: "draft" | "active" | "completed" | "cancelled";
  progress: number;
  due_date: string | null;
  version: number;
  key_results: KeyResult[];
}

export interface Competency {
  key: string;
  label: string;
}

export interface Cycle {
  id: string;
  name: string;
  kind: "quarterly" | "annual" | "custom";
  period_start: string;
  period_end: string;
  self_review_due: string | null;
  manager_review_due: string | null;
  status: "draft" | "active" | "calibration" | "closed";
  competencies: Competency[];
  department_ids: string[];
  reviews: Record<string, number>;
}

export interface ReviewRow {
  id: string;
  cycle_id: string;
  cycle_name: string;
  employee_id: string;
  employee_name: string;
  status: string;
  manager_rating: number | null;
  final_rating: number | null;
}

export interface Assessment {
  summary: string;
  competencies: Record<string, number>;
}

export interface Review {
  id: string;
  cycle: { id: string; name: string; status: string; competencies: Competency[] };
  employee_id: string;
  employee_name: string | null;
  manager_name: string | null;
  status: "self_review" | "manager_review" | "calibration" | "completed";
  my_role: "self" | "manager" | "hr";
  self_assessment: Assessment | null;
  manager_assessment: Assessment | null;
  manager_rating: number | null;
  final_rating: number | null;
  calibration_note: string | null;
  acknowledged_at: string | null;
  feedback: {
    requested: number;
    submitted: number;
    min_responses: number;
    visible: boolean;
    averages: Record<string, number>;
    comments: string[];
    reviewers: { name: string; relationship: string; status: string }[] | null;
  };
  history: { action: string; from_status: string | null; to_status: string | null; at: string }[];
}

export interface FeedbackRequest {
  id: string;
  review_id: string;
  employee_name: string;
  cycle_name: string;
  cycle_status: string;
  competencies: Competency[];
  relationship: string;
  status: "requested" | "submitted" | "declined";
}

export interface Plan {
  id: string;
  employee_id: string;
  employee_name: string | null;
  reason: string;
  objectives: { title: string; measure: string; met: boolean | null }[];
  start_date: string;
  end_date: string;
  status: "draft" | "active" | "extended" | "succeeded" | "not_met" | "cancelled";
  outcome_note: string | null;
  employee_acknowledged_at: string | null;
  my_role: "self" | "manager" | "hr";
  checkins: { author: string | null; note: string; at: string }[];
}

export interface Calibration {
  manager_distribution: Record<string, number>;
  final_distribution: Record<string, number>;
  by_department: { department: string; reviews: number; avg_manager_rating: number | null; avg_final_rating: number | null }[];
  changed_in_calibration: number;
}

export interface SkillsGap {
  skills: { skill: string; level: number }[];
  requirements: { skill: string; level: number }[];
  gaps: { skill: string; required_level: number; current_level: number; gap: number }[];
}

type Scope = "mine" | "team" | "all";

export const performanceApi = {
  goals: (scope: Scope = "mine", employee_id?: string) => api.get<Goal[]>("/goals", { scope, employee_id }),
  createGoal: (body: { title: string; description?: string; due_date?: string | null; employee_id?: string; key_results: KeyResult[] }) =>
    api.post<Goal>("/goals", body),
  updateGoal: (id: string, body: Partial<Pick<Goal, "title" | "description" | "status" | "progress" | "version">> & { key_results?: KeyResult[] }) =>
    api.patch<Goal>(`/goals/${id}`, body),
  cycles: () => api.get<Cycle[]>("/performance/cycles"),
  createCycle: (body: { name: string; kind: Cycle["kind"]; period_start: string; period_end: string; competencies: Competency[] }) =>
    api.post<Cycle>("/performance/cycles", body),
  cycleAction: (id: string, action: "launch" | "calibrate" | "close") => api.post<Cycle>(`/performance/cycles/${id}/${action}`),
  calibration: (id: string) => api.get<Calibration>(`/performance/cycles/${id}/calibration`),
  reviews: (scope: Scope, page = 1, cycle_id?: string) => api.get<Paged<ReviewRow>>("/performance/reviews", { scope, page, cycle_id }),
  review: (id: string) => api.get<Review>(`/performance/reviews/${id}`),
  submitSelf: (id: string, body: Assessment) => api.post<Review>(`/performance/reviews/${id}/self`, body),
  submitManager: (id: string, body: Assessment & { rating: number }) => api.post<Review>(`/performance/reviews/${id}/manager`, body),
  calibrate: (id: string, final_rating: number, note: string | null) => api.post<Review>(`/performance/reviews/${id}/calibrate`, { final_rating, note }),
  acknowledge: (id: string) => api.post<Review>(`/performance/reviews/${id}/acknowledge`),
  requestFeedback: (id: string, user_ids: string[]) => api.post<Review>(`/performance/reviews/${id}/feedback-requests`, { user_ids, relationship: "peer" }),
  feedbackCandidates: (id: string, q: string) =>
    api.get<{ user_id: string; name: string; department: string | null }[]>(`/performance/reviews/${id}/feedback-candidates`, { q }),
  feedbackRequests: () => api.get<FeedbackRequest[]>("/performance/feedback"),
  giveFeedback: (id: string, ratings: Record<string, number>, comments: string) => api.post<{ status: string }>(`/performance/feedback/${id}`, { ratings, comments }),
  declineFeedback: (id: string) => api.post<{ status: string }>(`/performance/feedback/${id}/decline`),
  plans: () => api.get<Plan[]>("/performance/plans"),
  plan: (id: string) => api.get<Plan>(`/performance/plans/${id}`),
  createPlan: (body: { employee_id: string; reason: string; objectives: { title: string; measure: string }[]; start_date: string; end_date: string }) =>
    api.post<Plan>("/performance/plans", body),
  planAction: (id: string, action: string, body: { note?: string; end_date?: string; objectives_met?: boolean[] } = {}) =>
    api.post<Plan>(`/performance/plans/${id}/${action}`, body),
  skillsGap: (employeeId: string) => api.get<SkillsGap>(`/employees/${employeeId}/skills-gap`),
};

// --- Learning ------------------------------------------------------------------------------------

export interface Course {
  id: string;
  title: string;
  description: string;
  category: string | null;
  format: "online" | "classroom" | "external" | "video";
  duration_hours: string | null;
  provider: string | null;
  url: string | null;
  skills: { skill: string; level: number }[];
  status: "draft" | "published" | "archived";
  certificate_validity_months: number | null;
  enrolled: number;
  completed: number;
}

export interface EnrolmentRow {
  id: string;
  course_id: string;
  course_title: string;
  employee_id: string;
  employee_name: string | null;
  source: "self" | "assigned";
  due_date: string | null;
  overdue: boolean;
  status: "enrolled" | "in_progress" | "completed" | "cancelled";
  progress: number;
  completed_at: string | null;
  certificate_number: string | null;
  certificate_expires_on: string | null;
}

export interface LearningDashboard {
  scope: "team" | "company";
  assigned: number;
  completed: number;
  open: number;
  overdue: number;
  completion_rate: number | null;
  by_course: { course: string; assigned: number; completed: number }[];
}

export const learningApi = {
  courses: (q = "", page = 1) => api.get<Paged<Course>>("/learning/courses", { q: q || undefined, page }),
  createCourse: (body: Partial<Course> & { title: string }) => api.post<Course>("/learning/courses", body),
  updateCourse: (id: string, body: Partial<Course>) => api.patch<Course>(`/learning/courses/${id}`, body),
  enrol: (courseId: string, body: { employee_ids?: string[]; department_id?: string; due_date?: string | null } = {}) =>
    api.post<EnrolmentRow[]>(`/learning/courses/${courseId}/enrolments`, body),
  enrolments: (scope: Scope = "mine", page = 1, overdue = false) => api.get<Paged<EnrolmentRow>>("/learning/enrolments", { scope, page, overdue: overdue || undefined }),
  updateEnrolment: (id: string, body: { action: "progress" | "complete" | "cancel"; progress?: number }) => api.patch<EnrolmentRow>(`/learning/enrolments/${id}`, body),
  dashboard: () => api.get<LearningDashboard>("/learning/dashboard"),
};

// --- Engagement ----------------------------------------------------------------------------------

export interface TrendPoint {
  survey_id: string;
  title: string;
  kind: string;
  date: string;
  responses: number;
  min_group_size: number;
  score: number | null;
  hidden: boolean;
  low: boolean;
}

export interface ActionPlan {
  id: string;
  survey_id: string | null;
  department_id: string | null;
  title: string;
  finding: string;
  actions: { title: string; owner_user_id: string | null; due_date: string | null; done: boolean }[];
  status: "open" | "in_progress" | "done" | "cancelled";
}

export interface DepartmentScores {
  survey_id: string;
  title: string;
  min_group_size: number;
  anonymous_responses: number;
  named_responses: number;
  departments: { department_id: string | null; department: string; responses: number; score: number | null; low: boolean }[];
  hidden_departments: number;
  note: string;
}

export type ActionPlanBody = Pick<ActionPlan, "survey_id" | "department_id" | "title" | "finding" | "actions"> & {
  owner_user_id?: string | null;
  status?: ActionPlan["status"];
};

/** Only the fields the API accepts: a plan read from the API also carries id and timestamps, which
 * the server rejects (it forbids unknown fields), so never send a fetched plan back as it is. */
export const actionPlanBody = (p: ActionPlanBody): ActionPlanBody => ({
  survey_id: p.survey_id,
  department_id: p.department_id,
  title: p.title,
  finding: p.finding,
  actions: p.actions.map((a) => ({ title: a.title, owner_user_id: a.owner_user_id, due_date: a.due_date, done: a.done })),
  ...(p.owner_user_id !== undefined ? { owner_user_id: p.owner_user_id } : {}),
  ...(p.status ? { status: p.status } : {}),
});

export const engagementApi = {
  trend: () => api.get<{ points: TrendPoint[]; latest_score: number | null; change: number | null; low_threshold: number; definition: string }>("/engagement/trend"),
  departments: (surveyId: string) => api.get<DepartmentScores>(`/engagement/surveys/${surveyId}/departments`),
  plans: () => api.get<ActionPlan[]>("/engagement/action-plans"),
  savePlan: (body: ActionPlanBody, id?: string) =>
    id ? api.put<ActionPlan>(`/engagement/action-plans/${id}`, actionPlanBody(body)) : api.post<ActionPlan>("/engagement/action-plans", actionPlanBody(body)),
};

// --- Workflow delegation and SLA -----------------------------------------------------------------

export interface Delegation {
  id: string;
  delegator_user_id: string;
  delegator: string | null;
  delegate_user_id: string;
  delegate: string | null;
  starts_on: string;
  ends_on: string;
  reason: string | null;
  revoked_at: string | null;
}

export interface SlaRow {
  workflow_id: string;
  workflow: string;
  decided: number;
  avg_hours_to_decide: number | null;
  within_sla_pct: number | null;
  pending: number;
  overdue: number;
  escalated_or_expired: number;
  decided_by_delegate: number;
}

export const delegationApi = {
  list: () => api.get<Delegation[]>("/workflow-approvals/delegations"),
  candidates: (q: string) => api.get<{ user_id: string; name: string }[]>("/workflow-approvals/delegations/candidates", { q }),
  create: (body: { delegate_user_id: string; starts_on: string; ends_on: string; reason?: string }) => api.post<Delegation>("/workflow-approvals/delegations", body),
  revoke: (id: string) => api.post<Delegation>(`/workflow-approvals/delegations/${id}/revoke`),
  sla: (days = 90) => api.get<SlaRow[]>("/workflows/sla", { days }),
};

// --- AI drafts -----------------------------------------------------------------------------------

export interface DraftResult {
  status: "template" | "answered" | "unavailable" | "refused" | "invalid_output";
  draft: Record<string, unknown> | null;
  notice: string;
}

export const draftsApi = {
  jobDescription: (body: { title: string; department?: string; skills: string[]; responsibilities: string[] }) => api.post<DraftResult>("/assistant/drafts/job-description", body),
  interviewQuestions: (body: { role: string; competencies: string[]; count: number }) => api.post<DraftResult>("/assistant/drafts/interview-questions", body),
  reportSummary: () => api.post<DraftResult>("/assistant/drafts/report-summary", {}),
};
