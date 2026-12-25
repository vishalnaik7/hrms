import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { employeesApi, orgApi } from "@/api/endpoints";
import { Input, Select } from "@/components/ui";
import { documentsApi } from "@/api/hr";
import { assetsApi } from "@/api/strength";
import { leaveApi } from "@/api/time";
import { useOrgOptions } from "@/features/strength/shared";

/** Options for reference fields (departments, leave types…), loaded only when needed. */
export function useRefOptions(ref: string | null): [string, string][] {
  const { departments, locations } = useOrgOptions();
  const designations = useQuery({ queryKey: ["org", "designations"], queryFn: () => orgApi.designations(), enabled: ref === "designation" });
  const leaveTypes = useQuery({ queryKey: ["leave", "types"], queryFn: () => leaveApi.types(), enabled: ref === "leave_type" });
  const assetCats = useQuery({ queryKey: ["assets", "categories"], queryFn: assetsApi.categories, enabled: ref === "asset_category" });
  const docCats = useQuery({ queryKey: ["documents", "categories"], queryFn: documentsApi.categories, enabled: ref === "document_category" });
  switch (ref) {
    case "department": return departments.map((d) => [d.id, d.name]);
    case "location": return locations.map((l) => [l.id, l.name]);
    case "designation": return (designations.data ?? []).map((d) => [d.id, d.title]);
    case "leave_type": return (leaveTypes.data ?? []).map((t) => [t.id, t.name]);
    case "asset_category": return (assetCats.data ?? []).map((c) => [c.id, c.name]);
    case "document_category": return (docCats.data ?? []).map((c) => [c.id, c.name]);
    default: return [];
  }
}


/** Search an employee by name or code and pick one (results follow the caller's permissions). */
export function EmployeePicker({ id, value, onChange }: { id: string; value: string; onChange: (id: string) => void }) {
  const [q, setQ] = useState("");
  const results = useQuery({
    queryKey: ["employees", "picker", q],
    queryFn: ({ signal }) => employeesApi.list({ q, page_size: 20 }, signal),
    enabled: q.trim().length >= 2,
  });
  return (
    <div className="grid gap-2 sm:grid-cols-2">
      <Input id={id} placeholder="Search name or code…" value={q} onChange={(e) => setQ(e.target.value)} />
      <Select aria-label="Employee" value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">{q.trim().length < 2 ? "Type at least 2 characters" : results.isLoading ? "Searching…" : "Choose…"}</option>
        {results.data?.items.map((e) => <option key={e.id} value={e.id}>{e.full_name} ({e.employee_code})</option>)}
      </Select>
    </div>
  );
}
