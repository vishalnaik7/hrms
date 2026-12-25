import type { AuditVerification } from "@/api/phase15";
import { Alert } from "@/components/ui";
import { formatNumber } from "@/utils/format";

/** The result of an audit-trail hash-chain verification (company or platform). */
export function VerifyResult({ r }: { r: AuditVerification }) {
  return (
    <div className="text-sm">
      {r.intact ? (
        <Alert tone="green">No changes found in {formatNumber(r.ranges_checked)} sealed range(s).</Alert>
      ) : (
        <Alert>
          {r.problems.length} problem(s) found: {r.problems.map((p) => `range ${p.seq}: ${p.problem.replaceAll("_", " ")}`).join("; ")}
        </Alert>
      )}
      <p className="mt-2 text-slate-600">
        {formatNumber(r.seals)} seal(s) · {formatNumber(r.unsealed_rows)} newer entries not sealed yet · {formatNumber(r.rows_purged)} removed by retention
      </p>
      <p className="mt-1 text-xs text-slate-500">{r.note}</p>
    </div>
  );
}
