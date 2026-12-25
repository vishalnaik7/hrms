import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { platformApi } from "@/api/endpoints";
import type { TenantQuery, TenantStatus } from "@/types/api";

export const platformKeys = {
  overview: ["platform", "overview"] as const,
  tenants: (q: TenantQuery) => ["platform", "tenants", q] as const,
  tenant: (id: string) => ["platform", "tenant", id] as const,
  audit: (q: object) => ["platform", "audit", q] as const,
};

export function usePlatformOverview() {
  return useQuery({ queryKey: platformKeys.overview, queryFn: platformApi.overview });
}

export function useTenants(query: TenantQuery) {
  return useQuery({
    queryKey: platformKeys.tenants(query),
    queryFn: ({ signal }) => platformApi.tenants(query, signal),
    placeholderData: keepPreviousData,
  });
}

export function useTenant(id: string | undefined) {
  return useQuery({ queryKey: platformKeys.tenant(id ?? ""), queryFn: () => platformApi.tenant(id!), enabled: !!id });
}

export function useSetTenantStatus() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, status, reason }: { id: string; status: TenantStatus; reason: string }) =>
      platformApi.setStatus(id, status, reason),
    onSuccess: (data) => {
      qc.setQueryData(platformKeys.tenant(data.id), data);
      void qc.invalidateQueries({ queryKey: ["platform", "tenants"] });
      void qc.invalidateQueries({ queryKey: platformKeys.overview });
      void qc.invalidateQueries({ queryKey: ["platform", "audit"] });
    },
  });
}

export function usePlatformAudit(query: { action?: string; page: number; page_size: number }) {
  return useQuery({
    queryKey: platformKeys.audit(query),
    queryFn: ({ signal }) => platformApi.auditLogs(query, signal),
    placeholderData: keepPreviousData,
  });
}
