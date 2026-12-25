import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router";

import { Pagination } from "@/components/Pagination";
import { Button, Card, EmptyState, ErrorState, Input, LoadingState, PageHeader, Select, buttonClass } from "@/components/ui";
import { useAuth } from "@/features/auth/AuthProvider";
import { EmployeeTable } from "@/features/employees/EmployeeTable";
import { useEmployees, useOrgReference } from "@/features/employees/hooks";
import { useDebouncedValue } from "@/hooks/useDebouncedValue";
import type { EmployeeQuery, EmployeeSort, EmployeeStatus, EmploymentType } from "@/types/api";
import { employeeExtrasApi } from "@/api/hr";
import { toast } from "@/components/feedback";
import { errorMessage } from "@/features/admin/components";
import { EMPLOYMENT_TYPE_LABELS, formatNumber, STATUS_LABELS } from "@/utils/format";
import { Perm } from "@/utils/permissions";

const PAGE_SIZE = 25;
const FILTER_KEYS = ["department_id", "location_id", "status", "employment_type"] as const;

export function EmployeeDirectoryPage() {
  const { can } = useAuth();
  const [params, setParams] = useSearchParams();
  const [search, setSearch] = useState(params.get("q") ?? "");
  const debouncedSearch = useDebouncedValue(search.trim(), 300);
  const ref = useOrgReference();

  const sort = (params.get("sort") as EmployeeSort) || "name";
  const order = params.get("order") === "desc" ? "desc" : "asc";
  const page = Math.max(1, Number(params.get("page")) || 1);

  const update = (changes: Record<string, string | null>, resetPage = true) => {
    const next = new URLSearchParams(params);
    for (const [k, v] of Object.entries(changes)) {
      if (v) next.set(k, v);
      else next.delete(k);
    }
    if (resetPage) next.delete("page");
    setParams(next, { replace: true });
  };

  // Keep the URL in sync with the debounced search box so results are shareable.
  useEffect(() => {
    if ((params.get("q") ?? "") !== debouncedSearch) update({ q: debouncedSearch || null });
  }, [debouncedSearch]);

  const query: EmployeeQuery = {
    q: params.get("q") ?? undefined,
    department_id: params.get("department_id") ?? undefined,
    location_id: params.get("location_id") ?? undefined,
    status: (params.get("status") as EmployeeStatus) ?? undefined,
    employment_type: (params.get("employment_type") as EmploymentType) ?? undefined,
    sort,
    order,
    page,
    page_size: PAGE_SIZE,
  };
  const { data, isLoading, isFetching, error, refetch } = useEmployees(query);
  const hasFilters = !!query.q || FILTER_KEYS.some((k) => params.get(k));

  const onSort = (column: EmployeeSort) =>
    update({ sort: column, order: sort === column && order === "asc" ? "desc" : "asc" }, false);

  const [exporting, setExporting] = useState(false);
  // Server-side export of every matching employee you can see (directory fields only).
  const exportAll = async () => {
    setExporting(true);
    try {
      await employeeExtrasApi.exportCsv(query);
    } catch (e) {
      toast(errorMessage(e, "The export failed"), "error");
    } finally {
      setExporting(false);
    }
  };

  return (
    <>
      <PageHeader
        title="Employees"
        description={data ? `${formatNumber(data.total)} ${hasFilters ? "matching" : "visible to you"}` : undefined}
        actions={
          <>
            {can(Perm.EMPLOYEES_EXPORT) && (
              <Button variant="secondary" onClick={exportAll} loading={exporting} disabled={!data?.items.length}>
                Export CSV
              </Button>
            )}
            {can(Perm.EMPLOYEES_CREATE) && (
              <Link
                to="/employees/new"
                className={buttonClass()}
              >
                Add employee
              </Link>
            )}
          </>
        }
      />

      <Card className="mb-4">
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-6">
          <div className="lg:col-span-2">
            <label htmlFor="employee-search" className="sr-only">
              Search employees
            </label>
            <Input
              id="employee-search"
              type="search"
              placeholder="Search name, email or employee code"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </div>
          <Select aria-label="Department" value={params.get("department_id") ?? ""} onChange={(e) => update({ department_id: e.target.value })}>
            <option value="">All departments</option>
            {ref.departments.map((d) => (
              <option key={d.id} value={d.id}>
                {d.name}
              </option>
            ))}
          </Select>
          <Select aria-label="Location" value={params.get("location_id") ?? ""} onChange={(e) => update({ location_id: e.target.value })}>
            <option value="">All locations</option>
            {ref.locations.map((l) => (
              <option key={l.id} value={l.id}>
                {l.name}
              </option>
            ))}
          </Select>
          <Select aria-label="Status" value={params.get("status") ?? ""} onChange={(e) => update({ status: e.target.value })}>
              <option value="">Any status</option>
              {Object.entries(STATUS_LABELS).map(([v, l]) => (
                <option key={v} value={v}>
                  {l}
                </option>
              ))}
          </Select>
          <Select
              aria-label="Employment type"
              value={params.get("employment_type") ?? ""}
              onChange={(e) => update({ employment_type: e.target.value })}
            >
              <option value="">Any type</option>
              {Object.entries(EMPLOYMENT_TYPE_LABELS).map(([v, l]) => (
                <option key={v} value={v}>
                  {l}
                </option>
              ))}
          </Select>
        </div>
        {hasFilters && (
          <button
            type="button"
            className="mt-3 text-sm font-medium text-brand-700 hover:text-brand-800"
            onClick={() => {
              setSearch("");
              update({ q: null, department_id: null, location_id: null, status: null, employment_type: null });
            }}
          >
            Clear filters
          </button>
        )}
      </Card>

      <section className="overflow-hidden rounded-xl bg-white shadow-xs ring-1 ring-slate-200">
        {isLoading ? (
          <LoadingState label="Loading employees…" />
        ) : error ? (
          <div className="p-5">
            <ErrorState error={error} onRetry={() => refetch()} />
          </div>
        ) : !data?.items.length ? (
          <EmptyState
            title="No employees found"
            description={hasFilters ? "Try a different search term or clear the filters." : "No employee records are visible to you yet."}
          />
        ) : (
          <>
            <EmployeeTable rows={data.items} sort={sort} order={order} onSort={onSort} busy={isFetching} />
            <Pagination
              page={data.page}
              pages={data.pages}
              total={data.total}
              pageSize={data.page_size}
              onPageChange={(p) => update({ page: String(p) }, false)}
            />
          </>
        )}
      </section>
    </>
  );
}
