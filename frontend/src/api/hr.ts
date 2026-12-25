import { api, apiRequest, downloadFile } from "@/api/client";
import type {
  ActivityEntry,
  Announcement,
  AnnouncementAudience,
  AppNotification,
  ChecklistDetail,
  ChecklistKind,
  ChecklistReport,
  ChecklistSummary,
  DocumentCategory,
  DocumentCompletionReport,
  Employee,
  EmployeeDocument,
  EmployeeQuery,
  ExitReason,
  GroupRow,
  HeadcountReport,
  MyTask,
  Page,
  ReviewStatus,
  TaskStatus,
} from "@/types/api";

type Query = Record<string, string | number | boolean | undefined | null>;

function queryString(query: Query): string {
  const params = new URLSearchParams();
  for (const [k, v] of Object.entries(query)) if (v !== undefined && v !== null && v !== "") params.set(k, String(v));
  const qs = params.toString();
  return qs ? `?${qs}` : "";
}

export const employeeExtrasApi = {
  activity: (id: string) => api.get<ActivityEntry[]>(`/employees/${id}/activity`),
  /** The photo as an object URL (images cannot send the bearer token themselves). */
  async photoUrl(id: string): Promise<string> {
    const blob = await apiRequest<Blob>(`/employees/${id}/photo`, { raw: true });
    return URL.createObjectURL(blob);
  },
  uploadPhoto: (id: string, file: File) => api.upload<Employee>(`/employees/${id}/photo`, file),
  removePhoto: (id: string) => api.delete<Employee>(`/employees/${id}/photo`),
  exportCsv: (query: EmployeeQuery) => {
    const { page: _page, page_size: _size, ...filters } = query;
    return downloadFile(`/employees/export.csv${queryString(filters as Query)}`, "employees.csv");
  },
};

export const documentsApi = {
  categories: () => api.get<DocumentCategory[]>("/documents/categories"),
  createCategory: (body: { name: string; code: string; description?: string; is_sensitive: boolean; is_required: boolean }) =>
    api.post<DocumentCategory>("/documents/categories", body),
  updateCategory: (id: string, body: Partial<Pick<DocumentCategory, "name" | "description" | "is_sensitive" | "is_required" | "status">>) =>
    api.patch<DocumentCategory>(`/documents/categories/${id}`, body),
  list: (employeeId: string, includeArchived = false) =>
    api.get<EmployeeDocument[]>(`/employees/${employeeId}/documents`, { include_archived: includeArchived }),
  upload: (employeeId: string, file: File, categoryId: string, title?: string) => {
    const form = new FormData();
    form.append("file", file);
    form.append("category_id", categoryId);
    if (title) form.append("title", title);
    return apiRequest<EmployeeDocument>(`/employees/${employeeId}/documents`, { method: "POST", form });
  },
  update: (
    id: string,
    body: { title?: string; category_id?: string; notes?: string | null; expires_on?: string | null; review_status?: ReviewStatus },
  ) => api.patch<EmployeeDocument>(`/documents/${id}`, body),
  archive: (id: string) => api.post<EmployeeDocument>(`/documents/${id}/archive`),
  /** Ask for a short-lived signed link and let the browser download it. */
  async download(id: string): Promise<void> {
    const link = await api.post<{ url: string; expires_at: string }>(`/documents/${id}/download`);
    const a = Object.assign(document.createElement("a"), { href: link.url, rel: "noopener" });
    a.click();
  },
};

export interface ChecklistQuery {
  status?: string;
  q?: string;
  overdue_only?: boolean;
  page?: number;
  page_size?: number;
}

export const checklistApi = {
  list: (kind: ChecklistKind, query: ChecklistQuery) => api.get<Page<ChecklistSummary>>(`/${kind}`, { ...query }),
  get: (kind: ChecklistKind, id: string) => api.get<ChecklistDetail>(`/${kind}/${id}`),
  create: (
    kind: ChecklistKind,
    body: {
      employee_id: string;
      use_default_tasks: boolean;
      notes?: string | null;
      start_date?: string | null;
      target_date?: string | null;
      exit_date?: string;
      reason_category?: ExitReason | null;
      reason_notes?: string | null;
      template_id?: string | null;
    },
  ) => api.post<ChecklistDetail>(`/${kind}`, body),
  update: (kind: ChecklistKind, id: string, body: Record<string, unknown>) => api.patch<ChecklistDetail>(`/${kind}/${id}`, body),
  addTask: (kind: ChecklistKind, id: string, body: { title: string; description?: string | null; assignee_user_id?: string | null; due_date?: string | null; employee_visible?: boolean }) =>
    api.post<ChecklistDetail>(`/${kind}/${id}/tasks`, body),
  updateTask: (kind: ChecklistKind, taskId: string, body: { status?: TaskStatus; title?: string; due_date?: string | null; assignee_user_id?: string | null }) =>
    api.patch<ChecklistDetail>(`/${kind}/tasks/${taskId}`, body),
  finalize: (id: string, deactivateAccount: boolean) =>
    api.post<ChecklistDetail>(`/offboarding/${id}/finalize`, { confirm: true, deactivate_account: deactivateAccount }),
  myTasks: () => api.get<MyTask[]>("/tasks/mine"),
};

export const notificationsApi = {
  list: (query: { unread_only?: boolean; module?: string; page?: number; page_size?: number }) => api.get<Page<AppNotification>>("/notifications", { ...query }),
  unreadCount: () => api.get<{ unread: number }>("/notifications/unread-count"),
  markRead: (id: number) => api.post<AppNotification>(`/notifications/${id}/read`),
  markAllRead: () => api.post<{ unread: number }>("/notifications/read-all"),
};

export const announcementsApi = {
  list: (query: { status?: string; page?: number; page_size?: number }) => api.get<Page<Announcement>>("/announcements", { ...query }),
  create: (body: { title: string; body: string; audience: AnnouncementAudience }) => api.post<Announcement>("/announcements", body),
  update: (id: string, body: { title?: string; body?: string; audience?: AnnouncementAudience }) =>
    api.patch<Announcement>(`/announcements/${id}`, body),
  publish: (id: string) => api.post<Announcement>(`/announcements/${id}/publish`),
  archive: (id: string) => api.post<Announcement>(`/announcements/${id}/archive`),
};

export const reportsApi = {
  headcount: (query: { date_from?: string; date_to?: string }) => api.get<HeadcountReport>("/reports/headcount", { ...query }),
  groups: (by: "departments" | "locations", page: number) => api.get<Page<GroupRow>>(`/reports/${by}`, { page }),
  checklist: (kind: ChecklistKind, query: { date_from?: string; date_to?: string; page?: number }) =>
    api.get<ChecklistReport>(`/reports/${kind}`, { ...query }),
  documents: (page: number) => api.get<DocumentCompletionReport>("/reports/documents", { page }),
  exportCsv: (name: string, query: Query = {}) => downloadFile(`/reports/${name}.csv${queryString(query)}`, `${name}-report.csv`),
};
