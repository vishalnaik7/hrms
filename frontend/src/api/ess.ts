import { api, downloadFile } from "@/api/client";
import type { Employee, Page } from "@/types/api";
import type {
  MyChecklist,
  MyDashboard,
  NotificationPreference,
  Poll,
  ProfileCorrection,
  ProfilePolicy,
  RecognitionCategory,
  RecognitionPost,
} from "@/types/ess";

export const meApi = {
  dashboard: () => api.get<MyDashboard>("/me/dashboard"),
  profile: () => api.get<Employee>("/me/profile"),
  policy: () => api.get<ProfilePolicy>("/me/profile/policy"),
  updateProfile: (body: { version: number; display_name?: string | null; preferred_language?: string | null; personal_email?: string | null; phone?: string | null; address?: string | null }) =>
    api.patch<Employee>("/me/profile", body),
  corrections: () => api.get<ProfileCorrection[]>("/me/profile/correction-requests"),
  requestCorrection: (body: { field: string; requested_value: string | null; reason: string }) =>
    api.post<ProfileCorrection>("/me/profile/correction-requests", body),
  cancelCorrection: (id: string) => api.post<ProfileCorrection>(`/me/profile/correction-requests/${id}/cancel`),
  checklists: () => api.get<MyChecklist[]>("/me/onboarding"),
  updateTask: (kind: "onboarding" | "offboarding", taskId: string, status: "pending" | "completed") =>
    api.patch<MyChecklist[]>(`/me/onboarding/${kind}/tasks/${taskId}`, { status }),
  preferences: () => api.get<NotificationPreference[]>("/me/notification-preferences"),
  updatePreferences: (items: NotificationPreference[]) => api.patch<NotificationPreference[]>("/me/notification-preferences", { items }),
  digest: () => api.get<{ frequency: "off" | "daily" | "weekly" }>("/me/notification-digest"),
  setDigest: (frequency: "off" | "daily" | "weekly") => api.put<{ frequency: "off" | "daily" | "weekly" }>("/me/notification-digest", { frequency }),
  push: () => api.get<PushConfig>("/me/push"),
  pushSubscribe: (body: { endpoint: string; keys: { p256dh: string; auth: string } }) => api.post<PushConfig>("/me/push/subscriptions", body),
  pushUnsubscribe: (endpoint: string) => api.post<PushConfig>("/me/push/unsubscribe", { endpoint }),
};

export const correctionsApi = {
  list: (status?: string) => api.get<ProfileCorrection[]>("/profile-corrections", { status }),
  decide: (id: string, approve: boolean, comment?: string) =>
    api.post<ProfileCorrection>(`/profile-corrections/${id}/decision`, { approve, comment: comment || null }),
};

export type PollBody = {
  question: string;
  description?: string | null;
  options: string[];
  anonymous: boolean;
  results_visibility: Poll["results_visibility"];
  audience: { all: boolean; department_ids?: string[]; location_ids?: string[] };
  starts_at?: string | null;
  ends_at?: string | null;
};

export const pollsApi = {
  list: (query: { status?: string; page?: number } = {}) => api.get<Page<Poll>>("/company/polls", query),
  get: (id: string) => api.get<Poll>(`/company/polls/${id}`),
  create: (body: PollBody) => api.post<Poll>("/company/polls", body),
  update: (id: string, body: PollBody) => api.put<Poll>(`/company/polls/${id}`, body),
  transition: (id: string, action: "publish" | "close" | "archive") => api.post<Poll>(`/company/polls/${id}/${action}`),
  remove: (id: string) => api.delete(`/company/polls/${id}`),
  vote: (id: string, optionId: string) => api.post<Poll>(`/company/polls/${id}/responses`, { option_id: optionId }),
};

export const recognitionApi = {
  feed: (query: { queue?: boolean; page?: number } = {}) => api.get<Page<RecognitionPost>>("/company/recognition", query),
  create: (body: { recipient_employee_id: string; category_id?: string | null; message: string }) =>
    api.post<RecognitionPost>("/company/recognition", body),
  categories: (includeInactive = false) => api.get<RecognitionCategory[]>("/company/recognition/categories", { include_inactive: includeInactive }),
  createCategory: (body: { name: string; description?: string | null }) => api.post<RecognitionCategory>("/company/recognition/categories", body),
  setCategoryStatus: (id: string, status: "active" | "inactive") => api.patch<RecognitionCategory>(`/company/recognition/categories/${id}`, { status }),
  report: (id: string, reason: string) => api.post<RecognitionPost>(`/company/recognition/${id}/report`, { reason }),
  moderate: (id: string, action: "hide" | "restore" | "remove" | "dismiss_reports", reason: string) =>
    api.post<RecognitionPost>(`/company/recognition/${id}/moderation`, { action, reason }),
};

export const essExtrasApi = {
  readAnnouncement: (id: string) => api.post(`/announcements/${id}/read`),
  downloadPayslip: (id: string, number: string) => downloadFile(`/payslips/${id}/download`, `payslip-${number}.html`),
  /** Server-generated PDF from the approved, locked run (Phase 9). */
  downloadPayslipPdf: (id: string, number: string) => downloadFile(`/payslips/${id}/pdf`, `payslip-${number}.pdf`),
  uploadLeaveAttachment: (requestId: string, file: File) => api.upload(`/leave/requests/${requestId}/attachment`, file),
  downloadLeaveAttachment: (requestId: string) => downloadFile(`/leave/requests/${requestId}/attachment`, "leave-attachment"),
};

export interface PushConfig {
  enabled: boolean;
  public_key: string | null;
  devices: number;
}
