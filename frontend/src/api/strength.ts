import { api, apiRequest, downloadFile } from "@/api/client";
import type { MfaRequired } from "@/api/mfa";
import type { Page, TokenResponse } from "@/types/api";
import type {
  ActivityItem,
  AnswerIn,
  AssetCategory,
  AssetCondition,
  AssetDetail,
  AssetEvent,
  Asset,
  AssetSummary,
  AssetWrite,
  ChecklistKind,
  ESignConfig,
  Exemption,
  GenerateResult,
  Geofence,
  IndividualResponse,
  LoginMethods,
  MyAsset,
  MySurvey,
  MyVerificationPolicy,
  OnboardingDashboard,
  OtpChallenge,
  OtpSettings,
  OverdueTask,
  PeopleAnalytics,
  PhoneStatus,
  ReminderRule,
  ReportDefinition,
  ReportFilters,
  ReportPreview,
  ReportRun,
  SavedReport,
  SignatureRequest,
  SignatureRequestDetail,
  SsoConfig,
  SsoConfigWrite,
  SurveyDetail,
  SurveyForm,
  Survey,
  SurveyResults,
  SurveyWrite,
  TemplateDetail,
  TemplateKind,
  TemplateSummary,
  TemplateTaskWrite,
  TimelinePage,
  TravelDetail,
  TravelRequest,
  TravelSummary,
  TravelWrite,
  Verification,
  VerificationPolicy,
  ReportFormat,
} from "@/types/strength";
import type { TodayStatus } from "@/types/time";

type Q = Record<string, string | number | boolean | undefined | null>;

export const templatesApi = {
  list: (kind: TemplateKind, includeArchived = false) =>
    api.get<TemplateSummary[]>("/checklist-templates", { kind, include_archived: includeArchived }),
  get: (id: string) => api.get<TemplateDetail>(`/checklist-templates/${id}`),
  create: (body: { kind: TemplateKind; name: string; description?: string | null; tasks: TemplateTaskWrite[] } & Criteria) =>
    api.post<TemplateDetail>("/checklist-templates", body),
  update: (id: string, body: { name: string; description?: string | null; status: "active" | "archived" } & Criteria) =>
    api.put<TemplateDetail>(`/checklist-templates/${id}`, body),
  newVersion: (id: string, tasks: TemplateTaskWrite[], note?: string) =>
    api.post<TemplateDetail>(`/checklist-templates/${id}/versions`, { tasks, note: note || null }),
  match: (kind: ChecklistKind, employeeId: string) =>
    api.get<{ template: TemplateSummary | null }>("/checklist-templates/match", { kind, employee_id: employeeId }),
  generate: (kind: ChecklistKind, recordId: string, templateId?: string) =>
    api.post<GenerateResult>(`/${kind}/${recordId}/generate-tasks`, { template_id: templateId ?? null }),
  dashboard: (kind: ChecklistKind) => api.get<OnboardingDashboard>(`/${kind}/dashboard`),
  overdue: (kind: ChecklistKind, page = 1) => api.get<Page<OverdueTask>>(`/${kind}/overdue-tasks`, { page }),
  overdueCsv: (kind: ChecklistKind) => downloadFile(`/${kind}/overdue-tasks.csv`, `${kind}-overdue-tasks.csv`),
  activity: (kind: ChecklistKind, recordId: string) => api.get<ActivityItem[]>(`/${kind}/${recordId}/activity`),
};

export interface Criteria {
  department_id?: string | null;
  location_id?: string | null;
  designation_id?: string | null;
  employment_type?: string | null;
}

export const travelApi = {
  list: (query: Q = {}) => api.get<Page<TravelRequest>>("/travel-requests", query),
  get: (id: string) => api.get<TravelDetail>(`/travel-requests/${id}`),
  create: (body: TravelWrite & { submit: boolean }) => api.post<TravelDetail>("/travel-requests", body),
  update: (id: string, body: TravelWrite & { version: number }) => api.put<TravelDetail>(`/travel-requests/${id}`, body),
  submit: (id: string) => api.post<TravelDetail>(`/travel-requests/${id}/submit`),
  withdraw: (id: string, comment?: string) => api.post<TravelDetail>(`/travel-requests/${id}/withdraw`, { comment: comment || null }),
  review: (id: string) => api.post<TravelDetail>(`/travel-requests/${id}/review`),
  approve: (id: string, comment?: string) => api.post<TravelDetail>(`/travel-requests/${id}/approve`, { comment: comment || null }),
  reject: (id: string, comment: string) => api.post<TravelDetail>(`/travel-requests/${id}/reject`, { comment }),
  complete: (id: string) => api.post<TravelDetail>(`/travel-requests/${id}/complete`),
  attach: (id: string, file: File) => api.upload<TravelDetail>(`/travel-requests/${id}/attachments`, file),
  download: (id: string, attachmentId: string, name: string) =>
    downloadFile(`/travel-requests/${id}/attachments/${attachmentId}`, name),
  summary: (year: number) => api.get<TravelSummary>("/travel-requests/summary", { year }),
};

export const assetsApi = {
  list: (query: Q = {}) => api.get<Page<Asset>>("/assets", query),
  get: (id: string) => api.get<AssetDetail>(`/assets/${id}`),
  history: (id: string) => api.get<AssetEvent[]>(`/assets/${id}/history`),
  create: (body: AssetWrite) => api.post<AssetDetail>("/assets", body),
  update: (id: string, body: AssetWrite & { version: number }) => api.put<AssetDetail>(`/assets/${id}`, body),
  assign: (id: string, body: { employee_id: string; expected_return_date?: string | null; condition?: AssetCondition | null; notes?: string | null }) =>
    api.post<AssetDetail>(`/assets/${id}/assign`, body),
  transfer: (id: string, body: { employee_id: string; expected_return_date?: string | null; return_condition?: AssetCondition | null; notes?: string | null }) =>
    api.post<AssetDetail>(`/assets/${id}/transfer`, body),
  returnAsset: (id: string, body: { condition: AssetCondition; notes?: string | null; next_status: "available" | "in_maintenance" }) =>
    api.post<AssetDetail>(`/assets/${id}/return`, body),
  setStatus: (id: string, body: { status: "available" | "in_maintenance" | "lost" | "retired"; note?: string | null; version: number }) =>
    api.post<AssetDetail>(`/assets/${id}/status`, body),
  categories: () => api.get<AssetCategory[]>("/assets/categories"),
  createCategory: (name: string) => api.post<AssetCategory>("/assets/categories", { name, status: "active" }),
  summary: () => api.get<AssetSummary>("/assets/summary"),
  mine: (includeReturned = false) => api.get<MyAsset[]>("/assets/mine", { include_returned: includeReturned }),
  ofEmployee: (employeeId: string) => api.get<MyAsset[]>(`/assets/employees/${employeeId}`),
  offboardingTasks: (recordId: string) => api.post<{ created: number; open_assignments: number }>(`/assets/offboarding/${recordId}/tasks`),
  exportCsv: () => downloadFile("/assets/export.csv", "assets.csv"),
};

export const analyticsApi = {
  people: (query: Q) => api.get<PeopleAnalytics>("/people-analytics", query),
};

export const timelineApi = {
  employee: (employeeId: string, query: Q = {}) => api.get<TimelinePage>(`/employees/${employeeId}/timeline`, query),
  mine: (query: Q = {}) => api.get<TimelinePage>("/me/timeline", query),
};

export const surveysApi = {
  list: (query: Q = {}) => api.get<Page<Survey>>("/surveys", query),
  get: (id: string) => api.get<SurveyDetail>(`/surveys/${id}`),
  create: (body: SurveyWrite) => api.post<SurveyDetail>("/surveys", body),
  update: (id: string, body: SurveyWrite) => api.put<SurveyDetail>(`/surveys/${id}`, body),
  transition: (id: string, action: "open" | "close" | "archive") => api.post<SurveyDetail>(`/surveys/${id}/${action}`),
  invite: (id: string) => api.post<{ invited: number }>(`/surveys/${id}/invite`),
  assign: (id: string, offboardingRecordId: string) =>
    api.post<{ invited: number }>(`/surveys/${id}/assign`, { offboarding_record_id: offboardingRecordId }),
  mine: () => api.get<MySurvey[]>("/surveys/mine"),
  form: (id: string) => api.get<SurveyForm>(`/surveys/${id}/form`),
  respond: (id: string, answers: AnswerIn[]) => api.post<MySurvey>(`/surveys/${id}/responses`, { answers }),
  results: (id: string) => api.get<SurveyResults>(`/surveys/${id}/results`),
  resultsCsv: (id: string) => downloadFile(`/surveys/${id}/results.csv`, "survey-results.csv"),
  responses: (id: string, page = 1) => api.get<Page<IndividualResponse>>(`/surveys/${id}/responses`, { page }),
  responsesCsv: (id: string) => downloadFile(`/surveys/${id}/responses.csv`, "survey-responses.csv"),
};

export const reportLibraryApi = {
  definitions: () => api.get<ReportDefinition[]>("/reports/library/definitions"),
  preview: (report_key: string, filters: ReportFilters) => api.post<ReportPreview>("/reports/library/preview", { report_key, filters }),
  saved: () => api.get<SavedReport[]>("/reports/library/saved"),
  save: (body: { name: string; report_key: string; filters: ReportFilters; schedule: SavedReport["schedule"] }, id?: string) =>
    id ? api.put<SavedReport>(`/reports/library/saved/${id}`, body) : api.post<SavedReport>("/reports/library/saved", body),
  removeSaved: (id: string) => api.delete(`/reports/library/saved/${id}`),
  runSaved: (id: string) => api.post<ReportRun>(`/reports/library/saved/${id}/run`),
  run: (report_key: string, filters: ReportFilters, format: ReportFormat = "csv") =>
    api.post<ReportRun>("/reports/library/runs", { report_key, filters, format }),
  runs: (page = 1) => api.get<Page<ReportRun>>("/reports/library/runs", { page }),
  download: (run: ReportRun) => downloadFile(`/reports/library/runs/${run.id}/download`, `${run.report_key}.${run.format ?? "csv"}`),
};

export const remindersApi = {
  list: () => api.get<ReminderRule[]>("/reminder-rules"),
  save: (kind: string, body: { enabled: boolean; days_before: number; repeat_every_days: number | null; max_reminders: number }) =>
    api.put<ReminderRule>(`/reminder-rules/${kind}`, body),
};

export const verificationApi = {
  policy: () => api.get<VerificationPolicy>("/attendance/verification/policy"),
  savePolicy: (body: Omit<VerificationPolicy, "effective_selfie_mode" | "effective_location_mode" | "selfie_available" | "location_available" | "consent_version" | "active_geofences">) =>
    api.put<VerificationPolicy>("/attendance/verification/policy", body),
  mine: () => api.get<MyVerificationPolicy>("/attendance/verification/mine"),
  consent: (kind: "selfie" | "location", version: number) =>
    api.post<MyVerificationPolicy>("/attendance/verification/consent", { kind, version }),
  withdraw: (kind: "selfie" | "location") => api.delete<MyVerificationPolicy>(`/attendance/verification/consent/${kind}`),
  geofences: () => api.get<Geofence[]>("/attendance/geofences"),
  saveGeofence: (body: { name: string; location_id?: string | null; latitude: string; longitude: string; radius_m: number; status: "active" | "inactive" }, id?: string) =>
    id ? api.put<Geofence>(`/attendance/geofences/${id}`, body) : api.post<Geofence>("/attendance/geofences", body),
  check: (body: { latitude: number; longitude: number; accuracy_m?: number | null }) =>
    api.post<{ result: string; geofence: string | null; distance_m: number | null; max_accuracy_m: number; accepted: boolean }>(
      "/attendance/location-check",
      body,
    ),
  punch: (kind: "in" | "out", form: FormData) => apiRequest<TodayStatus>(`/attendance/verified-punch/${kind}`, { method: "POST", form }),
  verifications: (query: Q = {}) => api.get<Page<Verification>>("/attendance/verifications", query),
  selfieUrl: async (id: string) => URL.createObjectURL(await apiRequest<Blob>(`/attendance/verifications/${id}/selfie`, { raw: true })),
  review: (id: string, status: "accepted" | "rejected", note?: string) =>
    api.post<Verification>(`/attendance/verifications/${id}/review`, { status, note: note || null }),
  exemptions: () => api.get<Exemption[]>("/attendance/verification/exemptions"),
  grantExemption: (body: { employee_id: string; reason: string; valid_until?: string | null }) =>
    api.post<Exemption[]>("/attendance/verification/exemptions", body),
  revokeExemption: (id: string) => api.delete(`/attendance/verification/exemptions/${id}`),
};

export const securityApi = {
  loginMethods: () => api.get<LoginMethods>("/auth/login-methods"),
  ssoStart: () => api.post<{ authorization_url: string }>("/auth/sso/oidc/start", undefined, { noRetry: true }),
  otpRequest: (phone: string) => api.post<OtpChallenge>("/auth/otp/request", { phone }, { noRetry: true }),
  otpVerify: (challenge_id: string, code: string) =>
    api.post<TokenResponse | MfaRequired>("/auth/otp/verify", { challenge_id, code }, { noRetry: true }),
  sso: () => api.get<SsoConfig>("/company/security/sso"),
  saveSso: (body: SsoConfigWrite) => api.put<SsoConfig>("/company/security/sso", body),
  ssoStatus: (status: "active" | "disabled") => api.put<SsoConfig>("/company/security/sso/status", { status }),
  ssoTest: () => api.post<{ authorization_url: string }>("/company/security/sso/test"),
  otp: () => api.get<OtpSettings>("/company/security/otp"),
  saveOtp: (enabled: boolean) => api.put<OtpSettings>("/company/security/otp", { otp_login_enabled: enabled }),
  phone: () => api.get<PhoneStatus>("/me/sign-in/phone"),
  phoneCode: (phone: string) => api.post<OtpChallenge>("/me/sign-in/phone/code", { phone }),
  phoneVerify: (challenge_id: string, code: string) => api.post<PhoneStatus>("/me/sign-in/phone/verify", { challenge_id, code }),
  removePhone: () => api.delete<PhoneStatus>("/me/sign-in/phone"),
  mySso: () => api.get<{ available: boolean; name: string | null; linked: boolean }>("/me/sign-in/sso"),
  linkSso: () => api.post<{ authorization_url: string }>("/me/sign-in/sso/link"),
  unlinkSso: () => api.delete("/me/sign-in/sso"),
};

export const esignApi = {
  config: () => api.get<ESignConfig>("/esignature/config"),
  saveConfig: (body: { provider: string; account_id?: string | null; api_key?: string | null; webhook_secret?: string | null }) =>
    api.put<ESignConfig>("/esignature/config", body),
  test: () => api.post<ESignConfig>("/esignature/config/test"),
  list: (query: Q = {}) => api.get<Page<SignatureRequest>>("/esignature/requests", query),
  get: (id: string) => api.get<SignatureRequestDetail>(`/esignature/requests/${id}`),
  create: (body: { document_id: string; subject: string; message?: string | null; extra_recipients: { name: string; email: string }[]; expires_in_days: number }) =>
    api.post<SignatureRequestDetail>("/esignature/requests", body),
  cancel: (id: string) => api.post<SignatureRequestDetail>(`/esignature/requests/${id}/cancel`),
};

export const roleMembersApi = {
  list: (roleId: number, page = 1) =>
    api.get<Page<{ user_id: string; full_name: string; email: string; status: string; employee_code: string | null }>>(
      `/company/roles/${roleId}/members`,
      { page },
    ),
};
