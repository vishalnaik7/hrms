import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { employeesApi } from "@/api/endpoints";
import { Input, Select } from "@/components/ui";

export const errorText = (e: unknown, fallback: string) => (e instanceof Error ? e.message : fallback);

/** Picks an employee by name or code from the directory (administrators and HR). */
export function EmployeePicker({ id, value, onChange, label = "Employee" }: { id: string; value: string; onChange: (id: string) => void; label?: string }) {
  const [q, setQ] = useState("");
  const results = useQuery({
    queryKey: ["employee-picker", q],
    queryFn: () => employeesApi.list({ q: q.trim(), page_size: 20 }),
    enabled: q.trim().length >= 2,
  });
  return (
    <div className="grid gap-2 sm:grid-cols-2">
      <Input id={id} placeholder="Search by name or code…" value={q} onChange={(e) => setQ(e.target.value)} />
      <Select aria-label={label} value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">{q.trim().length < 2 ? "Type at least 2 characters" : results.isLoading ? "Searching…" : "Choose…"}</option>
        {results.data?.items.map((e) => (
          <option key={e.id} value={e.id}>
            {e.full_name} · {e.employee_code}
          </option>
        ))}
      </Select>
    </div>
  );
}

export const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

export function weekdayOf(iso: string): string {
  const [y, m, d] = iso.split("-").map(Number);
  return WEEKDAYS[(new Date(y!, m! - 1, d!).getDay() + 6) % 7]!;
}
