import { useQuery } from "@tanstack/react-query";
import { AlertTriangle } from "lucide-react";
import { useState } from "react";

import { incidentsApi } from "@/api/phase15";
import { Badge } from "@/components/ui";

// --- Incident banner (in every company page, so kept out of the lazy operations chunk) -----------------------------------------------------------------------------

const SEVERITY_TONE = { minor: "amber", major: "red", critical: "red" } as const;

/** Platform incidents shown to every signed-in company user (open, or resolved in the last day). */
export function IncidentBanner() {
  const data = useQuery({ queryKey: ["incidents", "active"], queryFn: incidentsApi.active, refetchInterval: 5 * 60_000, retry: false });
  const [hidden, setHidden] = useState<string[]>([]);
  const shown = (data.data ?? []).filter((i) => !hidden.includes(`${i.id}:${i.status}`));
  if (!shown.length) return null;
  return (
    <div className="space-y-2" aria-live="polite">
      {shown.map((i) => (
        <div
          key={i.id}
          role={i.status === "resolved" ? "status" : "alert"}
          className="flex items-start gap-3 rounded-lg bg-brand-50 px-4 py-3 text-sm text-slate-900 ring-1 ring-brand-300/60"
        >
          <AlertTriangle className="mt-0.5 size-4 shrink-0 text-brand-700" aria-hidden="true" />
          <div className="flex-1">
            <p className="font-medium">
              {i.status === "resolved" ? "Resolved: " : ""}
              {i.title} <Badge tone={i.status === "resolved" ? "green" : SEVERITY_TONE[i.severity]}>{i.status}</Badge>
            </p>
            <p className="mt-0.5 text-slate-700">{i.updates[0]?.message ?? i.public_message}</p>
          </div>
          <button type="button" className="text-xs text-brand-700 hover:underline" onClick={() => setHidden((h) => [...h, `${i.id}:${i.status}`])}>
            Dismiss
          </button>
        </div>
      ))}
    </div>
  );
}
