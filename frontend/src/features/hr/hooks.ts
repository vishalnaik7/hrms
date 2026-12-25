import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { announcementsApi, checklistApi, documentsApi, employeeExtrasApi, notificationsApi, reportsApi, type ChecklistQuery } from "@/api/hr";
import type { ChecklistKind } from "@/types/api";

function useInvalidate(...keys: string[]) {
  const qc = useQueryClient();
  return () => Promise.all(keys.map((k) => qc.invalidateQueries({ queryKey: [k] })));
}

// --- Employees ---------------------------------------------------------------------------

export function useEmployeeActivity(id: string, enabled = true) {
  return useQuery({ queryKey: ["employees", "activity", id], queryFn: () => employeeExtrasApi.activity(id), enabled });
}

/** Object URL of an employee's photo (revoked when it changes or unmounts). */
export function usePhotoUrl(id: string, hasPhoto: boolean, version: string) {
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    if (!hasPhoto) {
      setUrl(null);
      return;
    }
    let created: string | null = null;
    let cancelled = false;
    employeeExtrasApi
      .photoUrl(id)
      .then((u) => {
        if (cancelled) URL.revokeObjectURL(u);
        else setUrl((created = u));
      })
      .catch(() => setUrl(null));
    return () => {
      cancelled = true;
      if (created) URL.revokeObjectURL(created);
    };
  }, [id, hasPhoto, version]);
  return url;
}

export function usePhotoActions() {
  const invalidate = useInvalidate("employees", "me");
  return {
    upload: useMutation({ mutationFn: ({ id, file }: { id: string; file: File }) => employeeExtrasApi.uploadPhoto(id, file), onSuccess: invalidate }),
    remove: useMutation({ mutationFn: (id: string) => employeeExtrasApi.removePhoto(id), onSuccess: invalidate }),
  };
}

// --- Documents ---------------------------------------------------------------------------

export function useDocumentCategories() {
  return useQuery({ queryKey: ["documents", "categories"], queryFn: documentsApi.categories, staleTime: 5 * 60_000 });
}

export function useDocuments(employeeId: string, includeArchived: boolean) {
  return useQuery({
    queryKey: ["documents", employeeId, includeArchived],
    queryFn: () => documentsApi.list(employeeId, includeArchived),
  });
}

export function useDocumentActions() {
  const invalidate = useInvalidate("documents", "employees");
  const opts = { onSuccess: invalidate };
  return {
    upload: useMutation({
      mutationFn: (v: { employeeId: string; file: File; categoryId: string; title?: string }) =>
        documentsApi.upload(v.employeeId, v.file, v.categoryId, v.title),
      ...opts,
    }),
    update: useMutation({ mutationFn: ({ id, ...body }: { id: string } & Parameters<typeof documentsApi.update>[1]) => documentsApi.update(id, body), ...opts }),
    archive: useMutation({ mutationFn: (id: string) => documentsApi.archive(id), ...opts }),
  };
}

// --- Checklists --------------------------------------------------------------------------

export function useChecklists(kind: ChecklistKind, query: ChecklistQuery, enabled = true) {
  return useQuery({
    queryKey: ["checklists", kind, "list", query],
    queryFn: () => checklistApi.list(kind, query),
    placeholderData: keepPreviousData,
    enabled,
  });
}

export function useChecklist(kind: ChecklistKind, id: string) {
  return useQuery({ queryKey: ["checklists", kind, "detail", id], queryFn: () => checklistApi.get(kind, id), enabled: !!id });
}

export function useChecklistActions(kind: ChecklistKind) {
  const qc = useQueryClient();
  const onSuccess = () =>
    Promise.all(["checklists", "tasks", "notifications", "reports"].map((k) => qc.invalidateQueries({ queryKey: [k] })));
  return {
    create: useMutation({ mutationFn: (body: Parameters<typeof checklistApi.create>[1]) => checklistApi.create(kind, body), onSuccess }),
    update: useMutation({ mutationFn: ({ id, ...body }: { id: string } & Record<string, unknown>) => checklistApi.update(kind, id, body), onSuccess }),
    addTask: useMutation({
      mutationFn: ({ id, ...body }: { id: string } & Parameters<typeof checklistApi.addTask>[2]) => checklistApi.addTask(kind, id, body),
      onSuccess,
    }),
    updateTask: useMutation({
      mutationFn: ({ taskId, ...body }: { taskId: string } & Parameters<typeof checklistApi.updateTask>[2]) =>
        checklistApi.updateTask(kind, taskId, body),
      onSuccess,
    }),
    finalize: useMutation({ mutationFn: ({ id, deactivate }: { id: string; deactivate: boolean }) => checklistApi.finalize(id, deactivate), onSuccess }),
  };
}

export function useMyTasks(enabled = true) {
  return useQuery({ queryKey: ["tasks", "mine"], queryFn: checklistApi.myTasks, enabled });
}

// --- Notifications and announcements -----------------------------------------------------

export function useUnreadCount(enabled: boolean) {
  return useQuery({
    queryKey: ["notifications", "unread"],
    queryFn: notificationsApi.unreadCount,
    enabled,
    refetchInterval: 60_000,
    retry: false,
  });
}

export function useNotifications(query: { unread_only?: boolean; module?: string; page?: number }) {
  return useQuery({ queryKey: ["notifications", "list", query], queryFn: () => notificationsApi.list({ ...query, page_size: 25 }), placeholderData: keepPreviousData });
}

export function useNotificationActions() {
  const invalidate = useInvalidate("notifications");
  return {
    markRead: useMutation({ mutationFn: (id: number) => notificationsApi.markRead(id), onSuccess: invalidate }),
    markAllRead: useMutation({ mutationFn: () => notificationsApi.markAllRead(), onSuccess: invalidate }),
  };
}

export function useAnnouncements(query: { status?: string; page?: number; page_size?: number }, enabled = true) {
  return useQuery({ queryKey: ["announcements", query], queryFn: () => announcementsApi.list(query), placeholderData: keepPreviousData, enabled });
}

export function useAnnouncementActions() {
  const invalidate = useInvalidate("announcements");
  const opts = { onSuccess: invalidate };
  return {
    create: useMutation({ mutationFn: announcementsApi.create, ...opts }),
    update: useMutation({ mutationFn: ({ id, ...body }: { id: string } & Parameters<typeof announcementsApi.update>[1]) => announcementsApi.update(id, body), ...opts }),
    publish: useMutation({ mutationFn: (id: string) => announcementsApi.publish(id), ...opts }),
    archive: useMutation({ mutationFn: (id: string) => announcementsApi.archive(id), ...opts }),
  };
}

// --- Reports -----------------------------------------------------------------------------

export function useHeadcount(query: { date_from?: string; date_to?: string }, enabled = true) {
  return useQuery({ queryKey: ["reports", "headcount", query], queryFn: () => reportsApi.headcount(query), enabled });
}

export function useGroupReport(by: "departments" | "locations", page: number) {
  return useQuery({ queryKey: ["reports", by, page], queryFn: () => reportsApi.groups(by, page), placeholderData: keepPreviousData });
}

export function useChecklistReport(kind: ChecklistKind, query: { date_from?: string; date_to?: string; page?: number }, enabled = true) {
  return useQuery({ queryKey: ["reports", kind, query], queryFn: () => reportsApi.checklist(kind, query), placeholderData: keepPreviousData, enabled });
}

export function useDocumentReport(page: number, enabled = true) {
  return useQuery({ queryKey: ["reports", "documents", page], queryFn: () => reportsApi.documents(page), placeholderData: keepPreviousData, enabled });
}
