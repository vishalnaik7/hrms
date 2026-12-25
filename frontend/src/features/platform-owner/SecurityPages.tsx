/** Phase 20: platform-console security. Two-step verification is mandatory for every platform
 * administrator (enrolment happens at sign-in), so there is no "turn off" here. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import type { MfaSetup } from "@/api/mfa";
import { encryptionApi, platformMfaApi, type PlatformMfaMember, type RotationRun } from "@/api/platformSecurity";
import { toast } from "@/components/feedback";
import { Dialog } from "@/components/subscription";
import { Alert, Badge, Button, Card, ErrorState, Field, Input, LoadingState, PageHeader, Textarea } from "@/components/ui";
import { errorMessage, tableHeader } from "@/features/admin/components";
import { CODE_HINT, QrCode, RecoveryCodes } from "@/features/phase19/MfaSignIn";
import { formatDateTime } from "@/utils/format";

const RESET_REASON_MIN = 10;

/** Account page (platform console): the administrator's own second factor. */
export function PlatformMfaAccountCard() {
  const qc = useQueryClient();
  const status = useQuery({ queryKey: ["platform", "me", "mfa"], queryFn: platformMfaApi.status });
  const [reauth, setReauth] = useState<"regenerate" | "replace" | null>(null);
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [setup, setSetup] = useState<MfaSetup | null>(null);
  const [codes, setCodes] = useState<string[] | null>(null);
  const done = () => void qc.invalidateQueries({ queryKey: ["platform", "me", "mfa"] });
  const clear = () => (setReauth(null), setPassword(""), setCode(""));

  const confirmReauth = useMutation({
    mutationFn: async () => {
      if (reauth === "replace") return { setup: await platformMfaApi.replaceStart(password, code.trim()) };
      return { codes: (await platformMfaApi.regenerate(password, code.trim())).recovery_codes };
    },
    onSuccess: (out) => {
      if (out.setup) setSetup(out.setup);
      if (out.codes) setCodes(out.codes);
      clear();
      done();
    },
    onError: (e) => toast(errorMessage(e, "Check your password and code"), "error"),
  });
  const confirmReplace = useMutation({
    mutationFn: () => platformMfaApi.replaceConfirm(code.trim()),
    onSuccess: (out) => {
      setCodes(out.recovery_codes);
      setSetup(null);
      setCode("");
      toast("The new authenticator is active.");
      done();
    },
    onError: (e) => toast(errorMessage(e, "The code is not valid"), "error"),
  });

  if (!status.data) return null;
  const s = status.data;
  return (
    <Card title="Two-step verification" actions={<Badge tone={s.enabled ? "green" : "amber"}>{s.enabled ? "On" : "Required"}</Badge>}>
      <div className="space-y-4 text-sm">
        {codes && (
          <div className="space-y-2">
            <RecoveryCodes codes={codes} />
            <Button variant="secondary" onClick={() => setCodes(null)}>
              Done
            </Button>
          </div>
        )}
        {!codes && !setup && (
          <>
            <p className="text-slate-600">
              The platform console always asks for a code from your authenticator app. {s.recovery_codes_remaining} recovery code
              {s.recovery_codes_remaining === 1 ? "" : "s"} left.
            </p>
            {s.last_verified_at && <p className="text-xs text-slate-500">Last verified in this session: {formatDateTime(s.last_verified_at)}</p>}
            {s.recovery_codes_remaining <= 3 && <Alert>Few recovery codes left. Generate new ones.</Alert>}
            <div className="flex flex-wrap gap-2">
              <Button variant="secondary" onClick={() => setReauth("regenerate")}>
                New recovery codes
              </Button>
              <Button variant="secondary" onClick={() => setReauth("replace")}>
                Move to a new authenticator
              </Button>
            </div>
          </>
        )}
        {!codes && setup && (
          <form
            className="space-y-3"
            onSubmit={(e) => {
              e.preventDefault();
              confirmReplace.mutate();
            }}
          >
            <p className="text-slate-600">Scan this with the new app. Your current authenticator keeps working until you confirm.</p>
            <QrCode setup={setup} />
            <Field label="Code from the new app" htmlFor="pmfa-new-code">
              <Input id="pmfa-new-code" inputMode="numeric" autoComplete="one-time-code" value={code} onChange={(e) => setCode(e.target.value)} />
            </Field>
            <div className="flex gap-2">
              <Button type="submit" loading={confirmReplace.isPending} disabled={code.trim().length !== 6}>
                Confirm
              </Button>
              <Button variant="secondary" onClick={() => (setSetup(null), setCode(""))}>
                Cancel
              </Button>
            </div>
          </form>
        )}
      </div>
      {reauth && (
        <Dialog title={reauth === "replace" ? "Move to a new authenticator" : "New recovery codes"} onClose={clear}>
          <form
            className="space-y-4"
            onSubmit={(e) => {
              e.preventDefault();
              confirmReauth.mutate();
            }}
          >
            <p className="text-sm text-slate-600">
              {reauth === "replace"
                ? "Confirm with your password and a code from your current authenticator."
                : "Your old recovery codes will stop working."}
            </p>
            <Field label="Password" htmlFor="pmfa-password">
              <Input id="pmfa-password" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />
            </Field>
            <Field label="Code" htmlFor="pmfa-reauth-code" hint={CODE_HINT}>
              <Input id="pmfa-reauth-code" autoComplete="one-time-code" value={code} onChange={(e) => setCode(e.target.value)} />
            </Field>
            <div className="flex justify-end gap-2">
              <Button variant="secondary" onClick={clear}>
                Cancel
              </Button>
              <Button type="submit" loading={confirmReauth.isPending} disabled={!password || code.trim().length < 6}>
                Confirm
              </Button>
            </div>
          </form>
        </Dialog>
      )}
    </Card>
  );
}

/** Platform administrators' two-step verification, with resets for a lost authenticator. */
export function PlatformMfaAdminCard() {
  const qc = useQueryClient();
  const members = useQuery({ queryKey: ["platform", "security", "mfa"], queryFn: platformMfaApi.members });
  const [resetting, setResetting] = useState<PlatformMfaMember | null>(null);
  const [reason, setReason] = useState("");
  const reset = useMutation({
    mutationFn: () => platformMfaApi.reset(resetting!.membership_id, reason.trim()),
    onSuccess: () => {
      toast(`Two-step verification reset for ${resetting!.email}. They must enrol again at their next sign-in.`);
      setResetting(null);
      setReason("");
      void qc.invalidateQueries({ queryKey: ["platform", "security", "mfa"] });
    },
    onError: (e) => toast(errorMessage(e, "The reset failed"), "error"),
  });

  return (
    <Card title="Two-step verification" className="overflow-hidden">
      {members.isLoading ? (
        <LoadingState />
      ) : members.error || !members.data ? (
        <ErrorState error={members.error} onRetry={() => members.refetch()} />
      ) : (
        <div className="-mx-6 -mb-6 overflow-x-auto">
          <table className="min-w-full text-sm">
            <thead className="bg-slate-50">
              <tr>
                <th className={tableHeader}>Administrator</th>
                <th className={tableHeader}>Status</th>
                <th className={tableHeader}>Recovery codes</th>
                <th className={tableHeader}>
                  <span className="sr-only">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {members.data.map((m) => (
                <tr key={m.membership_id}>
                  <td className="px-4 py-3">
                    <div className="font-medium text-slate-900">
                      {m.full_name} {m.is_you && <span className="text-xs text-slate-500">(you)</span>}
                    </div>
                    <div className="text-xs text-slate-500">{m.email}</div>
                  </td>
                  <td className="px-4 py-3">
                    {m.enabled ? (
                      <Badge tone="green">Enrolled</Badge>
                    ) : (
                      <Badge tone="amber">Enrols at next sign-in</Badge>
                    )}
                    {!m.active && <Badge tone="gray">Inactive</Badge>}
                  </td>
                  <td className="px-4 py-3 text-slate-600">{m.enabled ? m.recovery_codes_remaining : "—"}</td>
                  <td className="px-4 py-3 text-right">
                    {!m.is_you && m.enabled && (
                      <Button variant="secondary" onClick={() => setResetting(m)}>
                        Reset
                      </Button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {resetting && (
        <Dialog
          title={`Reset two-step verification for ${resetting.email}`}
          description="For a lost authenticator, after confirming who is asking. Their console sessions end now and they must enrol a new authenticator at their next sign-in. The reset and your reason are written to the audit log."
          onClose={() => (setResetting(null), setReason(""))}
        >
          <form
            className="space-y-4"
            onSubmit={(e) => {
              e.preventDefault();
              reset.mutate();
            }}
          >
            <Field label="Reason" htmlFor="pmfa-reset-reason" hint={`At least ${RESET_REASON_MIN} characters, e.g. how you confirmed their identity`}>
              <Textarea id="pmfa-reset-reason" rows={3} value={reason} onChange={(e) => setReason(e.target.value)} />
            </Field>
            <div className="flex justify-end gap-2">
              <Button variant="secondary" onClick={() => (setResetting(null), setReason(""))}>
                Cancel
              </Button>
              <Button type="submit" variant="danger" loading={reset.isPending} disabled={reason.trim().length < RESET_REASON_MIN}>
                Reset
              </Button>
            </div>
          </form>
        </Dialog>
      )}
    </Card>
  );
}

const RUN_LABEL: Record<RotationRun["status"], { label: string; tone: "green" | "amber" | "red" | "gray" | "indigo" }> = {
  running: { label: "Running", tone: "indigo" },
  completed: { label: "Completed", tone: "green" },
  completed_with_failures: { label: "Completed with failures", tone: "amber" },
  cancelled: { label: "Cancelled", tone: "gray" },
  failed: { label: "Stopped", tone: "red" },
};
const KEY_LABEL = { active: "Active", decrypt_only: "Decrypt only", retired: "Retired" } as const;

type ReasonAction = { kind: "start" } | { kind: "rollback"; run: RotationRun } | { kind: "retire"; keyId: string };

/** Encryption keys (ids and fingerprints only), stored-value counts, rotation runs. */
export function EncryptionCard() {
  const qc = useQueryClient();
  const data = useQuery({
    queryKey: ["platform", "security", "encryption"],
    queryFn: encryptionApi.overview,
    // Follow a running rotation.
    refetchInterval: (q) => (q.state.data?.runs.some((r) => r.status === "running") ? 3000 : false),
  });
  const [action, setAction] = useState<ReasonAction | null>(null);
  const [reason, setReason] = useState("");
  const [report, setReport] = useState<Record<string, Record<string, number>> | null>(null);
  const refresh = () => void qc.invalidateQueries({ queryKey: ["platform", "security", "encryption"] });
  const close = () => (setAction(null), setReason(""));

  const submit = useMutation({
    mutationFn: async () => {
      if (!action) return;
      if (action.kind === "start") await encryptionApi.start(reason.trim());
      else if (action.kind === "rollback") await encryptionApi.rollback(action.run.id, reason.trim());
      else await encryptionApi.retire(action.keyId, reason.trim());
    },
    onSuccess: () => {
      toast(action?.kind === "retire" ? "Key retired. Remove it from the configuration and restart." : "Rotation started. The worker processes it in batches.");
      close();
      refresh();
    },
    onError: (e) => toast(errorMessage(e, "The action failed"), "error"),
  });
  const cancel = useMutation({
    mutationFn: (id: string) => encryptionApi.cancel(id),
    onSuccess: () => (toast("Rotation cancelled. Every value stays readable."), refresh()),
    onError: (e) => toast(errorMessage(e, "The rotation could not be cancelled"), "error"),
  });
  const verify = useMutation({
    mutationFn: encryptionApi.verify,
    onSuccess: setReport,
    onError: (e) => toast(errorMessage(e, "The integrity check failed"), "error"),
  });

  if (data.isLoading) return <LoadingState />;
  if (data.error || !data.data) return <ErrorState error={data.error} onRetry={() => data.refetch()} />;
  const o = data.data;
  const running = o.runs.find((r) => r.status === "running");
  const problems = report ? Object.entries(report).filter(([, c]) => Object.keys(c).some((k) => k !== "ok")) : [];

  return (
    <Card
      title="Encryption keys"
      actions={
        <div className="flex gap-2">
          <Button variant="secondary" onClick={() => verify.mutate()} loading={verify.isPending}>
            Verify integrity
          </Button>
          <Button onClick={() => setAction({ kind: "start" })} disabled={!!running || o.problems.length > 0}>
            Rotate to {o.active_key_id}
          </Button>
        </div>
      }
    >
      <div className="space-y-4 text-sm">
        <p className="text-slate-600">
          Stored secrets and identifiers are encrypted with AES-256-GCM. Keys stay in the deployment&apos;s secret store; this page shows key ids and
          fingerprints only. New values use the active key <strong>{o.active_key_id}</strong>.
        </p>
        {o.problems.map((p) => (
          <Alert key={p}>{p}</Alert>
        ))}
        {o.unrecognised_values > 0 && <Alert>{o.unrecognised_values} stored value(s) are in an unrecognised format. Run the integrity check.</Alert>}
        {o.missing_files > 0 && <Alert>{o.missing_files} encrypted file(s) are missing from storage.</Alert>}
        <div className="-mx-6 overflow-x-auto">
          <table className="min-w-full text-sm">
            <thead className="bg-slate-50">
              <tr>
                <th className={tableHeader}>Key</th>
                <th className={tableHeader}>Status</th>
                <th className={tableHeader}>Stored values</th>
                <th className={tableHeader}>Fingerprint</th>
                <th className={tableHeader}>
                  <span className="sr-only">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {o.keys.map((k) => (
                <tr key={k.key_id}>
                  <td className="px-4 py-3 font-mono">
                    {k.key_id} <span className="font-sans text-xs text-slate-500">({k.algorithm})</span>
                  </td>
                  <td className="space-x-1 px-4 py-3">
                    <Badge tone={k.status === "active" ? "green" : k.status === "retired" ? "gray" : "amber"}>{KEY_LABEL[k.status]}</Badge>
                    {!k.configured && k.status !== "retired" && <Badge tone="red">Not configured</Badge>}
                    {k.configured && k.status === "retired" && <Badge tone="amber">Remove from configuration</Badge>}
                  </td>
                  <td className="px-4 py-3">{k.values}</td>
                  <td className="px-4 py-3 font-mono text-xs text-slate-500">{k.fingerprint}</td>
                  <td className="px-4 py-3 text-right">
                    {k.status === "decrypt_only" && (
                      <Button variant="secondary" onClick={() => setAction({ kind: "retire", keyId: k.key_id })} disabled={k.values > 0 || !!running}>
                        Retire
                      </Button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {report && (
          <div className="space-y-1">
            <h3 className="font-medium text-slate-900">Integrity check</h3>
            {problems.length === 0 ? (
              <p className="text-green-700">Every stored value decrypts and authenticates.</p>
            ) : (
              <ul className="list-disc pl-5 text-red-700">
                {problems.map(([loc, c]) => (
                  <li key={loc}>
                    {loc}:{" "}
                    {Object.entries(c)
                      .filter(([k]) => k !== "ok")
                      .map(([k, n]) => `${n} ${k.replace("_", " ")}`)
                      .join(", ")}
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
        {o.runs.length > 0 && (
          <div className="space-y-2">
            <h3 className="font-medium text-slate-900">Rotations</h3>
            <ul className="divide-y divide-slate-100 rounded border border-slate-200">
              {o.runs.map((r) => (
                <li key={r.id} className="flex flex-wrap items-center justify-between gap-2 p-3">
                  <div>
                    <div className="flex items-center gap-2">
                      <Badge tone={RUN_LABEL[r.status].tone}>{RUN_LABEL[r.status].label}</Badge>
                      <span className="font-medium">
                        {r.kind === "rollback" ? "Rollback" : "Rotation"} to <span className="font-mono">{r.target_key_id}</span>
                      </span>
                    </div>
                    <div className="mt-1 text-xs text-slate-500">
                      {r.reencrypted} re-encrypted · {r.already_current} already current · {r.failed} failed · {r.locations_done}/{r.locations_total} locations
                      {r.created_at && ` · ${formatDateTime(r.created_at)}`}
                    </div>
                    {r.error && <div className="mt-1 text-xs text-red-700">{r.error}</div>}
                  </div>
                  <div className="flex gap-2">
                    {r.status === "running" && (
                      <Button variant="secondary" onClick={() => cancel.mutate(r.id)} loading={cancel.isPending}>
                        Cancel
                      </Button>
                    )}
                    {r.status !== "running" && r.kind === "rotate" && r.target_key_id !== o.active_key_id && (
                      <Button variant="secondary" onClick={() => setAction({ kind: "rollback", run: r })} disabled={!!running}>
                        Roll back to {o.active_key_id}
                      </Button>
                    )}
                  </div>
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>
      {action && (
        <Dialog
          title={action.kind === "start" ? `Rotate every stored value to ${o.active_key_id}` : action.kind === "rollback" ? `Roll back to ${o.active_key_id}` : `Retire key ${action.keyId}`}
          description={
            action.kind === "retire"
              ? "Allowed only when no stored value uses this key. Afterwards remove it from SECRETS_ENCRYPTION_KEYS and restart. The key material is never touched here."
              : "The worker re-encrypts values in batches, verifies each one and skips values already under the key. It can be cancelled at any time; every value stays readable."
          }
          onClose={close}
        >
          <form
            className="space-y-4"
            onSubmit={(e) => {
              e.preventDefault();
              submit.mutate();
            }}
          >
            <Field label="Reason" htmlFor="enc-reason" hint="At least 10 characters; written to the audit log">
              <Textarea id="enc-reason" rows={3} value={reason} onChange={(e) => setReason(e.target.value)} />
            </Field>
            <div className="flex justify-end gap-2">
              <Button variant="secondary" onClick={close}>
                Cancel
              </Button>
              <Button type="submit" variant={action.kind === "retire" ? "danger" : "primary"} loading={submit.isPending} disabled={reason.trim().length < 10}>
                {action.kind === "retire" ? "Retire" : "Start"}
              </Button>
            </div>
          </form>
        </Dialog>
      )}
    </Card>
  );
}

export function PlatformSecurityPage() {
  return (
    <>
      <PageHeader title="Security" description="Platform administrators' two-step verification and encryption keys." />
      <div className="space-y-6">
        <PlatformMfaAdminCard />
        <EncryptionCard />
      </div>
    </>
  );
}
