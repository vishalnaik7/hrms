import { useQuery } from "@tanstack/react-query";

import { orgApi } from "@/api/endpoints";
import { Badge } from "@/components/ui";

/** Active departments and locations for filters and pickers. */
export function useOrgOptions() {
  const departments = useQuery({ queryKey: ["org", "departments", "active"], queryFn: () => orgApi.departments({ status: "active" }), staleTime: 60_000 });
  const locations = useQuery({ queryKey: ["org", "locations", "active"], queryFn: () => orgApi.locations({ status: "active" }), staleTime: 60_000 });
  return { departments: departments.data ?? [], locations: locations.data ?? [] };
}

type Tone = "gray" | "indigo" | "green" | "red" | "amber";

/** A status badge with a text label (never colour alone). */
export function StatusPill({ status, map }: { status: string; map: Record<string, { label: string; tone: Tone }> }) {
  const m = map[status] ?? { label: status.replaceAll("_", " "), tone: "gray" as Tone };
  return <Badge tone={m.tone}>{m.label}</Badge>;
}

export const SIMULATED_NOTE = "Simulated provider: for development and testing only. Nothing is signed and it has no legal effect.";
