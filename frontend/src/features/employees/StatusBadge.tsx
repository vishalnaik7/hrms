import { Badge } from "@/components/ui";
import type { EmployeeStatus } from "@/types/api";
import { STATUS_LABELS } from "@/utils/format";

const TONES = { probation: "amber", active: "green", on_notice: "red", exited: "gray" } as const;

export function StatusBadge({ status }: { status: EmployeeStatus }) {
  return <Badge tone={TONES[status]}>{STATUS_LABELS[status]}</Badge>;
}
