import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { downloadFile } from "@/api/client";
import { feedbackApi } from "@/api/phase18";
import { toast } from "@/components/feedback";
import { Button, Input, Select } from "@/components/ui";

export const errorText = (e: unknown, fallback: string) => (e instanceof Error ? e.message : fallback);

/** Picks a colleague (user + employee) by name, using the feedback colleagues lookup, which every
 * employee may call (unlike the employee directory). */
export function ColleaguePicker({
  id,
  value,
  onChange,
  by = "employee",
}: {
  id: string;
  value: string;
  onChange: (id: string) => void;
  by?: "employee" | "user";
}) {
  const [q, setQ] = useState("");
  const results = useQuery({
    queryKey: ["colleagues", q],
    queryFn: () => feedbackApi.colleagues(q.trim()),
    enabled: q.trim().length >= 2,
  });
  return (
    <div className="grid gap-2 sm:grid-cols-2">
      <Input id={id} placeholder="Search by name…" value={q} onChange={(e) => setQ(e.target.value)} />
      <Select aria-label="Colleague" value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">{q.trim().length < 2 ? "Type at least 2 characters" : results.isLoading ? "Searching…" : "Choose…"}</option>
        {results.data?.map((c) => (
          <option key={c.user_id} value={by === "employee" ? c.employee_id : c.user_id}>
            {c.name}
          </option>
        ))}
      </Select>
    </div>
  );
}

/** CSV / Excel / PDF download buttons for a report path builder. */
export function ExportButtons({ path, name }: { path: (f: "csv" | "xlsx" | "pdf") => string; name: string }) {
  const [busy, setBusy] = useState<string | null>(null);
  const run = async (f: "csv" | "xlsx" | "pdf") => {
    setBusy(f);
    try {
      await downloadFile(path(f), `${name}.${f}`);
    } catch (e) {
      toast(errorText(e, "Could not export"), "error");
    } finally {
      setBusy(null);
    }
  };
  return (
    <div className="flex gap-2">
      {(["csv", "xlsx", "pdf"] as const).map((f) => (
        <Button key={f} variant="secondary" loading={busy === f} onClick={() => void run(f)}>
          {f === "xlsx" ? "Excel" : f.toUpperCase()}
        </Button>
      ))}
    </div>
  );
}

export const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
