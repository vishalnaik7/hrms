import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { VALIDATION_KINDS, validationApi, type ValidationKind, type ValidationRuleStatus, type ValidationRun } from "@/api/phase18";
import { toast } from "@/components/feedback";
import { Dialog } from "@/components/subscription";
import { Alert, Badge, Button, Card, EmptyState, ErrorState, Field, Input, LoadingState, PageHeader, Select, Textarea } from "@/components/ui";
import { useAuth } from "@/features/auth/AuthProvider";
import { formatDate, formatDateTime } from "@/utils/format";
import { Perm } from "@/utils/permissions";

import { errorText, ExportButtons } from "./shared";

const STATE_TONE: Record<string, "green" | "red" | "amber" | "gray"> = { validated: "green", rejected: "red", stale: "amber", not_validated: "gray" };
const STATE_LABEL: Record<string, string> = { validated: "Expert validated", rejected: "Rejected by expert", stale: "Validation out of date", not_validated: "Not validated" };

function parseJson(text: string): { value: Record<string, unknown> | null; error?: string } {
  if (!text.trim()) return { value: null, error: "Required" };
  try {
    const v: unknown = JSON.parse(text);
    if (!v || typeof v !== "object" || Array.isArray(v)) return { value: null, error: "Enter a JSON object, e.g. {\"wages\": \"20000.00\"}" };
    return { value: v as Record<string, unknown> };
  } catch {
    return { value: null, error: "Not valid JSON" };
  }
}

function RunResult({ run }: { run: ValidationRun }) {
  return (
    <div className="mt-2 rounded-lg bg-slate-50 p-3 text-xs">
      <p className="font-medium">
        Run {formatDateTime(run.created_at)}: {run.passed}/{run.total} passed {run.failed > 0 && <Badge tone="red">{run.failed} failed</Badge>}
      </p>
      <ul className="mt-1 space-y-1">
        {run.results.map((r) => (
          <li key={r.case_id}>
            {r.passed ? "✓" : "✗"} {r.name}
            {r.error && <span className="text-red-700"> — engine error {r.error}</span>}
            {Object.entries(r.differences).map(([k, d]) => (
              <span key={k} className="block pl-4 text-red-700">
                {k}: expected {String(d.expected)}, got {String(d.actual)}
              </span>
            ))}
          </li>
        ))}
      </ul>
    </div>
  );
}

function RecordValidation({ rule, onClose }: { rule: ValidationRuleStatus; onClose: () => void }) {
  const qc = useQueryClient();
  const [outcome, setOutcome] = useState<"validated" | "rejected">("validated");
  const [name, setName] = useState("");
  const [qualification, setQualification] = useState("");
  const [organisation, setOrganisation] = useState("");
  const [scope, setScope] = useState("");
  const [evTitle, setEvTitle] = useState("");
  const [evUrl, setEvUrl] = useState("");
  const urlError = evUrl && !evUrl.startsWith("https://") ? "Use an https:// link" : undefined;
  const save = useMutation({
    mutationFn: () =>
      validationApi.record(rule.rule_id, {
        outcome,
        validation_run_id: rule.last_run?.id ?? null,
        validator_name: name.trim(),
        qualification: qualification.trim(),
        organisation: organisation.trim() || null,
        scope: scope.trim(),
        evidence: [{ title: evTitle.trim(), url: evUrl.trim() || null }],
      }),
    onSuccess: () => {
      toast("Expert validation recorded.");
      void qc.invalidateQueries({ queryKey: ["statutory-validation"] });
      onClose();
    },
    onError: (e) => toast(errorText(e, "Could not record the validation"), "error"),
  });
  const valid = name.trim().length >= 3 && qualification.trim().length >= 2 && scope.trim().length >= 10 && evTitle.trim().length >= 2 && !urlError;
  return (
    <Dialog title={`Expert validation: ${rule.name}`} onClose={onClose} wide>
      <p className="mb-3 text-sm text-slate-600">
        Record the statement of a qualified person who checked this rule version against authoritative sources. It must be someone other than
        whoever drafted, submitted or approved the rule. "Validated" needs a passing worked-example run on the current parameters.
      </p>
      <form
        className="grid gap-3 sm:grid-cols-2"
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate();
        }}
      >
        <Field label="Outcome" htmlFor="val-out" required>
          <Select id="val-out" value={outcome} onChange={(e) => setOutcome(e.target.value as "validated" | "rejected")}>
            <option value="validated">Validated</option>
            <option value="rejected">Rejected</option>
          </Select>
        </Field>
        <Field label="Validator name" htmlFor="val-name" required>
          <Input id="val-name" maxLength={150} value={name} onChange={(e) => setName(e.target.value)} />
        </Field>
        <Field label="Qualification" htmlFor="val-qual" required hint="E.g. Chartered Accountant, labour-law counsel">
          <Input id="val-qual" maxLength={200} value={qualification} onChange={(e) => setQualification(e.target.value)} />
        </Field>
        <Field label="Organisation" htmlFor="val-org">
          <Input id="val-org" maxLength={200} value={organisation} onChange={(e) => setOrganisation(e.target.value)} />
        </Field>
        <Field label="Scope of the review" htmlFor="val-scope" required className="sm:col-span-2" hint="At least 10 characters">
          <Textarea id="val-scope" rows={2} maxLength={1000} value={scope} onChange={(e) => setScope(e.target.value)} />
        </Field>
        <Field label="Evidence (source title)" htmlFor="val-ev" required>
          <Input id="val-ev" maxLength={300} value={evTitle} onChange={(e) => setEvTitle(e.target.value)} />
        </Field>
        <Field label="Evidence link" htmlFor="val-evurl" error={urlError}>
          <Input id="val-evurl" maxLength={500} value={evUrl} aria-invalid={!!urlError} onChange={(e) => setEvUrl(e.target.value)} />
        </Field>
        <div className="flex justify-end gap-3 sm:col-span-2">
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" loading={save.isPending} disabled={!valid}>
            Record
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

function RuleRow({ rule, canRun, canValidate }: { rule: ValidationRuleStatus; canRun: boolean; canValidate: boolean }) {
  const qc = useQueryClient();
  const [recording, setRecording] = useState(false);
  const [revokeReason, setRevokeReason] = useState("");
  const run = useMutation({
    mutationFn: () => validationApi.run(rule.rule_id),
    onSuccess: (r) => {
      toast(`Worked examples: ${r.passed}/${r.total} passed.`, r.failed ? "error" : "success");
      void qc.invalidateQueries({ queryKey: ["statutory-validation"] });
    },
    onError: (e) => toast(errorText(e, "Could not run the cases"), "error"),
  });
  const revoke = useMutation({
    mutationFn: () => validationApi.revoke(rule.validation!.id, revokeReason.trim()),
    onSuccess: () => {
      toast("Validation revoked.");
      setRevokeReason("");
      void qc.invalidateQueries({ queryKey: ["statutory-validation"] });
    },
    onError: (e) => toast(errorText(e, "Could not revoke"), "error"),
  });
  return (
    <li className="space-y-2 py-3">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <span className="font-medium">{rule.name}</span>
        <span className="text-slate-500">
          {rule.kind.toUpperCase()} · {rule.jurisdiction} · from {formatDate(rule.effective_from)}
        </span>
        <Badge tone={STATE_TONE[rule.state] ?? "gray"}>{STATE_LABEL[rule.state] ?? rule.state}</Badge>
        {rule.unconfirmed && <Badge tone="amber">Unconfirmed parameters</Badge>}
        <span className="ml-auto flex gap-2">
          {canRun && rule.engine_cases !== null && (
            <Button variant="secondary" loading={run.isPending} disabled={!rule.engine_cases} onClick={() => run.mutate()}>
              Run {rule.engine_cases} case{rule.engine_cases === 1 ? "" : "s"}
            </Button>
          )}
          {canValidate && (
            <Button variant="secondary" onClick={() => setRecording(true)}>
              Record expert review
            </Button>
          )}
        </span>
      </div>
      {rule.engine_cases === 0 && <p className="text-xs text-slate-500">No worked examples for this kind and jurisdiction yet. Add cases below.</p>}
      {rule.validation && (
        <p className="text-xs text-slate-600">
          {rule.validation.outcome === "validated" ? "Validated" : "Rejected"} by {rule.validation.validator_name} ({rule.validation.qualification}) on{" "}
          {formatDateTime(rule.validation.created_at)} — {rule.validation.scope}
        </p>
      )}
      {rule.last_run && <RunResult run={rule.last_run} />}
      {canValidate && rule.validation && !rule.validation.revoked_at && (
        <div className="flex flex-wrap items-end gap-2">
          <Field label="Revoke reason" htmlFor={`rv-${rule.rule_id}`}>
            <Input id={`rv-${rule.rule_id}`} maxLength={500} value={revokeReason} onChange={(e) => setRevokeReason(e.target.value)} />
          </Field>
          <Button variant="ghost" loading={revoke.isPending} disabled={revokeReason.trim().length < 5} onClick={() => revoke.mutate()}>
            Revoke validation
          </Button>
        </div>
      )}
      {recording && <RecordValidation rule={rule} onClose={() => setRecording(false)} />}
    </li>
  );
}

function Production({ ready, enabled, canValidate }: { ready: boolean; enabled: boolean; canValidate: boolean }) {
  const qc = useQueryClient();
  const [note, setNote] = useState("");
  const toggle = useMutation({
    mutationFn: () => validationApi.production(!enabled, note.trim()),
    onSuccess: () => {
      toast(enabled ? "Production statutory calculation disabled." : "Production statutory calculation enabled.");
      setNote("");
      void qc.invalidateQueries({ queryKey: ["statutory-validation"] });
    },
    onError: (e) => toast(errorText(e, "Could not change the setting"), "error"),
  });
  if (!canValidate) return null;
  return (
    <div className="mt-4 flex flex-wrap items-end gap-2 border-t border-slate-100 pt-4">
      <Field label={enabled ? "Reason for disabling" : "Approval note"} htmlFor="prod-note" hint="At least 5 characters">
        <Input id="prod-note" maxLength={500} value={note} onChange={(e) => setNote(e.target.value)} />
      </Field>
      <Button variant={enabled ? "danger" : "primary"} loading={toggle.isPending} disabled={note.trim().length < 5 || (!enabled && !ready)} onClick={() => toggle.mutate()}>
        {enabled ? "Disable production use" : "Enable production use"}
      </Button>
      {!enabled && !ready && <span className="text-xs text-slate-500">Every rule version in force needs a current expert validation first.</span>}
    </div>
  );
}

function Cases({ canWrite }: { canWrite: boolean }) {
  const qc = useQueryClient();
  const cases = useQuery({ queryKey: ["statutory-validation", "cases"], queryFn: () => validationApi.cases({ status: "active" }) });
  const [kind, setKind] = useState<ValidationKind>("pf");
  const [jurisdiction, setJurisdiction] = useState("IN");
  const [name, setName] = useState("");
  const [inputs, setInputs] = useState("");
  const [expected, setExpected] = useState("");
  const [source, setSource] = useState("");
  const [touched, setTouched] = useState(false);
  const inp = parseJson(inputs);
  const exp = parseJson(expected);
  const create = useMutation({
    mutationFn: () => validationApi.createCase({ kind, jurisdiction: jurisdiction.toUpperCase(), name: name.trim(), inputs: inp.value!, expected: exp.value!, source: source.trim() }),
    onSuccess: () => {
      toast("Worked example saved.");
      setName("");
      setInputs("");
      setExpected("");
      setSource("");
      setTouched(false);
      void qc.invalidateQueries({ queryKey: ["statutory-validation"] });
    },
    onError: (e) => toast(errorText(e, "Could not save the case"), "error"),
  });
  const retire = useMutation({
    mutationFn: (id: string) => validationApi.retireCase(id),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["statutory-validation"] }),
    onError: (e) => toast(errorText(e, "Could not retire"), "error"),
  });
  return (
    <Card title="Worked examples">
      <p className="mb-3 text-sm text-slate-600">
        Each case gives engine inputs and the result an authoritative source states for them. Values come from the cited source; the product does
        not supply statutory rates.
      </p>
      {cases.isLoading ? (
        <LoadingState />
      ) : cases.isError ? (
        <ErrorState error={cases.error} />
      ) : !cases.data?.items.length ? (
        <EmptyState title="No worked examples yet" />
      ) : (
        <ul className="mb-4 divide-y divide-slate-100 text-sm">
          {cases.data.items.map((c) => (
            <li key={c.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
              <span>
                <span className="font-medium">{c.name}</span> · {c.kind.toUpperCase()} {c.jurisdiction}
                <span className="block text-xs text-slate-500">Source: {c.source}</span>
              </span>
              {canWrite && (
                <Button variant="ghost" onClick={() => retire.mutate(c.id)}>
                  Retire
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}
      {canWrite && (
        <form
          className="grid gap-3 sm:grid-cols-2"
          onSubmit={(e) => {
            e.preventDefault();
            setTouched(true);
            if (inp.value && exp.value) create.mutate();
          }}
        >
          <Field label="Kind" htmlFor="case-kind" required>
            <Select
              id="case-kind"
              value={kind}
              onChange={(e) => {
                const k = e.target.value as ValidationKind;
                setKind(k);
                if (k !== "pt" && k !== "lwf") setJurisdiction("IN");
              }}
            >
              {VALIDATION_KINDS.map((k) => (
                <option key={k} value={k}>
                  {k.toUpperCase()}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Jurisdiction" htmlFor="case-j" required hint="IN for national kinds; the state code for PT and LWF">
            <Input id="case-j" maxLength={2} value={jurisdiction} onChange={(e) => setJurisdiction(e.target.value.toUpperCase())} />
          </Field>
          <Field label="Name" htmlFor="case-name" required>
            <Input id="case-name" maxLength={150} value={name} onChange={(e) => setName(e.target.value)} />
          </Field>
          <Field label="Source" htmlFor="case-src" required hint="Where the expected values come from">
            <Input id="case-src" maxLength={500} value={source} onChange={(e) => setSource(e.target.value)} />
          </Field>
          <Field label="Inputs (JSON)" htmlFor="case-in" required error={touched ? inp.error : undefined}>
            <Textarea id="case-in" rows={4} className="font-mono" value={inputs} onChange={(e) => setInputs(e.target.value)} />
          </Field>
          <Field label="Expected results (JSON)" htmlFor="case-exp" required error={touched ? exp.error : undefined}>
            <Textarea id="case-exp" rows={4} className="font-mono" value={expected} onChange={(e) => setExpected(e.target.value)} />
          </Field>
          <div className="sm:col-span-2">
            <Button type="submit" loading={create.isPending} disabled={name.trim().length < 3 || source.trim().length < 5}>
              Add worked example
            </Button>
          </div>
        </form>
      )}
    </Card>
  );
}

/** Statutory rule validation (Phase 18): worked-example runs, expert validation and the gate for
 * production statutory calculation. It records evidence; it does not certify legal compliance. */
export function StatutoryValidationPage() {
  const { can, canAny } = useAuth();
  const status = useQuery({ queryKey: ["statutory-validation", "status"], queryFn: validationApi.status });
  const canValidate = can(Perm.COMPLIANCE_VALIDATE);
  const canRun = canAny(Perm.COMPLIANCE_MANAGE, Perm.COMPLIANCE_APPROVE, Perm.COMPLIANCE_VALIDATE);
  const canWrite = canAny(Perm.COMPLIANCE_MANAGE, Perm.COMPLIANCE_VALIDATE);
  return (
    <div className="space-y-6">
      <PageHeader
        title="Statutory validation"
        description="Worked examples and expert review of statutory rule versions before production payroll use."
        actions={<ExportButtons path={validationApi.exportPath} name="statutory-validation" />}
      />
      {status.isLoading ? (
        <LoadingState />
      ) : status.isError ? (
        <ErrorState error={status.error} onRetry={() => void status.refetch()} />
      ) : (
        <>
          <Alert tone="red">{status.data!.disclaimer}</Alert>
          <Card title={`Rule versions in force · ${status.data!.validated}/${status.data!.total} validated`}>
            <p className="text-sm">
              Production statutory calculation:{" "}
              {status.data!.production_enabled ? (
                <Badge tone="green">Enabled {formatDateTime(status.data!.production_enabled_at)}</Badge>
              ) : (
                <Badge tone="amber">Not enabled — payroll runs are labelled unvalidated</Badge>
              )}
            </p>
            {status.data!.rules.length === 0 ? (
              <EmptyState title="No approved rule versions in force" description="Approve statutory rule versions on the Statutory compliance page first." />
            ) : (
              <ul className="mt-2 divide-y divide-slate-100">
                {status.data!.rules.map((r) => (
                  <RuleRow key={r.rule_id} rule={r} canRun={canRun} canValidate={canValidate} />
                ))}
              </ul>
            )}
            <Production ready={status.data!.ready_for_production} enabled={status.data!.production_enabled} canValidate={canValidate} />
          </Card>
          <Cases canWrite={canWrite} />
        </>
      )}
    </div>
  );
}
