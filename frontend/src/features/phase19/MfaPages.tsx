/** Phase 19 batch 4: two-step verification (authenticator app, TOTP). */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ShieldCheck } from "lucide-react";
import { useState } from "react";

import { mfaApi, type MfaPolicy, type MfaSetup } from "@/api/mfa";
import { Alert, Badge, Button, Card, Field, Input, Select } from "@/components/ui";
import { ConfirmDialog, toast } from "@/components/feedback";
import { Dialog } from "@/components/subscription";
import { errorMessage } from "@/features/admin/components";
import { CODE_HINT, QrCode, RecoveryCodes } from "@/features/phase19/MfaSignIn";

/** Account page: the user's own two-step verification. */
export function MfaAccountCard() {
  const qc = useQueryClient();
  const status = useQuery({ queryKey: ["me", "mfa"], queryFn: mfaApi.status });
  const [setup, setSetup] = useState<MfaSetup | null>(null);
  const [code, setCode] = useState("");
  const [codes, setCodes] = useState<string[] | null>(null);
  const [reauth, setReauth] = useState<"disable" | "regenerate" | null>(null);
  const [password, setPassword] = useState("");
  const done = () => void qc.invalidateQueries({ queryKey: ["me", "mfa"] });

  const start = useMutation({ mutationFn: mfaApi.setup, onSuccess: setSetup, onError: (e) => toast(errorMessage(e, "Set-up could not start"), "error") });
  const enable = useMutation({
    mutationFn: () => mfaApi.enable(code.trim()),
    onSuccess: (out) => (setCodes(out.recovery_codes), setSetup(null), setCode(""), done()),
    onError: (e) => toast(errorMessage(e, "The code is not valid"), "error"),
  });
  const confirmReauth = useMutation({
    mutationFn: async () => {
      if (reauth === "disable") {
        await mfaApi.disable(password, code.trim());
        return null;
      }
      return (await mfaApi.regenerate(password, code.trim())).recovery_codes;
    },
    onSuccess: (out) => {
      if (out) setCodes(out);
      else toast("Two-step verification is off.");
      setReauth(null);
      setPassword("");
      setCode("");
      done();
    },
    onError: (e) => toast(errorMessage(e, "Check your password and code"), "error"),
  });

  if (!status.data) return null;
  const s = status.data;
  return (
    <Card title="Two-step verification" actions={s.enabled ? <Badge tone="green">On</Badge> : <Badge tone={s.required ? "amber" : "gray"}>Off</Badge>}>
      <div className="space-y-4 text-sm">
        {codes && (
          <div className="space-y-2">
            <RecoveryCodes codes={codes} />
            <Button variant="secondary" onClick={() => setCodes(null)}>
              Done
            </Button>
          </div>
        )}
        {!codes && s.enabled && (
          <>
            <p className="text-slate-600">
              Sign-in asks for a code from your authenticator app. {s.recovery_codes_remaining} recovery code
              {s.recovery_codes_remaining === 1 ? "" : "s"} left.
            </p>
            {s.recovery_codes_remaining <= 3 && <Alert>Few recovery codes left. Generate new ones.</Alert>}
            <div className="flex flex-wrap gap-2">
              <Button variant="secondary" onClick={() => setReauth("regenerate")}>
                New recovery codes
              </Button>
              {!s.required && (
                <Button variant="danger" onClick={() => setReauth("disable")}>
                  Turn off
                </Button>
              )}
            </div>
            {s.required && <p className="text-xs text-slate-500">Your company requires two-step verification for your role.</p>}
          </>
        )}
        {!codes && !s.enabled && !setup && (
          <>
            <p className="text-slate-600">
              Protect your account with a code from an authenticator app in addition to your password.
              {s.required && " Your company requires it: you will be asked to set it up at your next sign-in."}
            </p>
            <Button onClick={() => start.mutate()} loading={start.isPending}>
              <ShieldCheck className="size-4" aria-hidden="true" /> Set up
            </Button>
          </>
        )}
        {!codes && setup && (
          <form
            className="space-y-3"
            onSubmit={(e) => {
              e.preventDefault();
              enable.mutate();
            }}
          >
            <QrCode setup={setup} />
            <Field label="Code from the app" htmlFor="mfa-enable-code">
              <Input id="mfa-enable-code" inputMode="numeric" autoComplete="one-time-code" value={code} onChange={(e) => setCode(e.target.value)} />
            </Field>
            <div className="flex gap-2">
              <Button type="submit" loading={enable.isPending} disabled={code.trim().length !== 6}>
                Turn on
              </Button>
              <Button variant="secondary" onClick={() => (setSetup(null), setCode(""))}>
                Cancel
              </Button>
            </div>
          </form>
        )}
      </div>
      {reauth && (
        <Dialog title={reauth === "disable" ? "Turn off two-step verification" : "New recovery codes"} onClose={() => setReauth(null)}>
          <form
            className="space-y-4"
            onSubmit={(e) => {
              e.preventDefault();
              confirmReauth.mutate();
            }}
          >
            <p className="text-sm text-slate-600">
              {reauth === "disable"
                ? "Confirm with your password and a current code. Your other sessions will be signed out."
                : "Your old recovery codes will stop working."}
            </p>
            <Field label="Password" htmlFor="mfa-password">
              <Input id="mfa-password" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />
            </Field>
            <Field label="Code" htmlFor="mfa-reauth-code" hint={CODE_HINT}>
              <Input id="mfa-reauth-code" autoComplete="one-time-code" value={code} onChange={(e) => setCode(e.target.value)} />
            </Field>
            <div className="flex justify-end gap-2">
              <Button variant="secondary" onClick={() => setReauth(null)}>
                Cancel
              </Button>
              <Button type="submit" variant={reauth === "disable" ? "danger" : "primary"} loading={confirmReauth.isPending} disabled={!password || code.trim().length < 6}>
                Confirm
              </Button>
            </div>
          </form>
        </Dialog>
      )}
    </Card>
  );
}

const POLICY_LABELS: Record<MfaPolicy, string> = {
  optional: "Optional — each person decides",
  privileged: "Required for administrators, security and payroll roles",
  all: "Required for everyone",
};

/** Company security settings: the policy, who has enrolled, and resets. */
export function MfaAdminCard() {
  const qc = useQueryClient();
  const data = useQuery({ queryKey: ["company", "mfa"], queryFn: mfaApi.admin });
  const [policy, setPolicy] = useState<MfaPolicy | null>(null);
  const [resetting, setResetting] = useState<{ id: string; name: string } | null>(null);
  const [reason, setReason] = useState("");
  const save = useMutation({
    mutationFn: (p: MfaPolicy) => mfaApi.setPolicy(p),
    onSuccess: (d) => (qc.setQueryData(["company", "mfa"], d), setPolicy(null), toast("Policy saved.")),
    onError: (e) => toast(errorMessage(e, "The policy could not be saved"), "error"),
  });
  const reset = useMutation({
    mutationFn: () => mfaApi.reset(resetting!.id, reason),
    onSuccess: () => (setResetting(null), setReason(""), qc.invalidateQueries({ queryKey: ["company", "mfa"] }), toast("Two-step verification was reset.")),
    onError: (e) => toast(errorMessage(e, "The reset failed"), "error"),
  });
  if (!data.data) return null;
  const d = data.data;
  const chosen = policy ?? d.policy;
  return (
    <Card title="Two-step verification">
      <div className="space-y-4 text-sm">
        <p className="text-slate-600">
          {d.enrolled} of {d.members} people use an authenticator app.
          {d.required_not_enrolled > 0 && ` ${d.required_not_enrolled} must set it up at their next sign-in.`} Single sign-on users follow
          their identity provider's rules.
        </p>
        <Field label="Policy" htmlFor="mfa-policy">
          <Select id="mfa-policy" value={chosen} onChange={(e) => setPolicy(e.target.value as MfaPolicy)}>
            {(Object.keys(POLICY_LABELS) as MfaPolicy[]).map((p) => (
              <option key={p} value={p}>
                {POLICY_LABELS[p]}
              </option>
            ))}
          </Select>
        </Field>
        <Button onClick={() => save.mutate(chosen)} loading={save.isPending} disabled={chosen === d.policy}>
          Save policy
        </Button>
        <ul className="divide-y divide-slate-100" aria-label="People and two-step verification">
          {d.users.map((u) => (
            <li key={u.user_id} className="flex items-center justify-between gap-3 py-2">
              <span>
                <span className="font-medium text-slate-900">{u.full_name}</span>{" "}
                <span className="text-xs text-slate-500">
                  {u.role}
                  {u.required ? " · required" : ""}
                </span>
              </span>
              <span className="flex items-center gap-2">
                {u.enabled ? <Badge tone="green">On</Badge> : <Badge tone={u.required ? "amber" : "gray"}>Off</Badge>}
                {u.enabled && (
                  <Button variant="secondary" onClick={() => setResetting({ id: u.user_id, name: u.full_name })}>
                    Reset
                  </Button>
                )}
              </span>
            </li>
          ))}
        </ul>
      </div>
      {resetting && (
        <ConfirmDialog
          title={`Reset two-step verification for ${resetting.name}?`}
          confirmLabel="Reset"
          busy={reset.isPending}
          onCancel={() => setResetting(null)}
          onConfirm={() => reason.trim().length >= 5 && reset.mutate()}
        >
          <p className="mb-3">Only do this after confirming the person's identity. Their sessions end and they set it up again.</p>
          <Field label="Reason" htmlFor="mfa-reset-reason" hint="At least 5 characters; recorded in the audit log">
            <Input id="mfa-reset-reason" value={reason} onChange={(e) => setReason(e.target.value)} />
          </Field>
        </ConfirmDialog>
      )}
    </Card>
  );
}
