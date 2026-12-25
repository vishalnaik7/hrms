import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { employeesApi, orgApi } from "@/api/endpoints";
import type { EmployeeQuery, EmployeeWrite } from "@/types/api";

export const employeeKeys = {
  all: ["employees"] as const,
  list: (q: EmployeeQuery) => ["employees", "list", q] as const,
  detail: (id: string) => ["employees", "detail", id] as const,
  me: ["employees", "me"] as const,
};

export function useEmployees(query: EmployeeQuery) {
  return useQuery({
    queryKey: employeeKeys.list(query),
    queryFn: ({ signal }) => employeesApi.list(query, signal),
    placeholderData: keepPreviousData,
  });
}

export function useEmployee(id: string | undefined) {
  return useQuery({ queryKey: employeeKeys.detail(id ?? ""), queryFn: () => employeesApi.get(id!), enabled: !!id });
}

export function useMyEmployee(enabled = true) {
  return useQuery({ queryKey: employeeKeys.me, queryFn: employeesApi.me, enabled });
}

/** Reference data for selects; it rarely changes, so cache it for a while. */
export function useOrgReference(enabled = true) {
  const opts = { staleTime: 5 * 60_000, enabled };
  const departments = useQuery({ queryKey: ["org", "departments", "all"], queryFn: () => orgApi.departments(), ...opts });
  const designations = useQuery({ queryKey: ["org", "designations"], queryFn: orgApi.designations, ...opts });
  const locations = useQuery({ queryKey: ["org", "locations", "all"], queryFn: () => orgApi.locations(), ...opts });
  return {
    departments: departments.data ?? [],
    designations: designations.data ?? [],
    locations: locations.data ?? [],
    /** Only active departments and locations can receive new assignments. */
    activeDepartments: (departments.data ?? []).filter((d) => d.status === "active"),
    activeLocations: (locations.data ?? []).filter((l) => l.status === "active"),
    isLoading: departments.isLoading || designations.isLoading || locations.isLoading,
  };
}

function useInvalidateEmployees() {
  const qc = useQueryClient();
  return () => {
    qc.invalidateQueries({ queryKey: employeeKeys.all });
    qc.invalidateQueries({ queryKey: ["dashboard"] });
  };
}

export function useCreateEmployee() {
  const invalidate = useInvalidateEmployees();
  return useMutation({ mutationFn: (body: EmployeeWrite) => employeesApi.create(body), onSuccess: invalidate });
}

export function useUpdateEmployee(id: string) {
  const invalidate = useInvalidateEmployees();
  return useMutation({
    mutationFn: (body: Partial<EmployeeWrite> & { version: number }) => employeesApi.update(id, body),
    onSuccess: invalidate,
  });
}

export function useUpdateMyContact() {
  const invalidate = useInvalidateEmployees();
  return useMutation({ mutationFn: employeesApi.updateMe, onSuccess: invalidate });
}

export function useArchiveEmployee() {
  const invalidate = useInvalidateEmployees();
  return useMutation({ mutationFn: (id: string) => employeesApi.archive(id), onSuccess: invalidate });
}

