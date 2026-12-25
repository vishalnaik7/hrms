/** Phase 20: asks a platform administrator for a fresh authenticator code before a sensitive action
 * (the API answers 403 ``mfa_step_up_required``). Mounted once in the console layout; the API
 * client retries the original request after a successful step-up. */
import { useCallback, useEffect, useRef, useState } from "react";

import { session } from "@/api/client";
import { platformMfaApi } from "@/api/platformSecurity";
import { Dialog } from "@/components/subscription";
import { Button, Field, Input } from "@/components/ui";
import { errorMessage } from "@/features/admin/components";
import { CODE_HINT } from "@/features/phase19/MfaSignIn";

export function StepUpPrompt() {
  const [open, setOpen] = useState(false);
  const [code, setCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // Requests waiting for the same prompt (several may fail at once) all resume together.
  const waiting = useRef<((ok: boolean) => void)[]>([]);

  const finish = useCallback((ok: boolean) => {
    const resolvers = waiting.current;
    waiting.current = [];
    setOpen(false);
    setCode("");
    setError(null);
    resolvers.forEach((resolve) => resolve(ok));
  }, []);

  useEffect(
    () =>
      session.onStepUp(
        () =>
          new Promise<boolean>((resolve) => {
            waiting.current.push(resolve);
            setOpen(true);
          }),
      ),
    [],
  );
  // Leaving the console (sign-out) must not leave requests hanging.
  useEffect(() => () => finish(false), [finish]);

  if (!open) return null;
  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      await platformMfaApi.stepUp(code.trim());
      finish(true);
    } catch (e) {
      setError(errorMessage(e, "The code is not valid"));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog
      title="Confirm with your authenticator"
      description="This action changes companies' access, money or platform security. Enter a current code to continue."
      onClose={() => finish(false)}
    >
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          void submit();
        }}
      >
        <Field label="Code" htmlFor="step-up-code" hint={CODE_HINT} error={error ?? undefined}>
          <Input
            id="step-up-code"
            autoFocus
            autoComplete="one-time-code"
            value={code}
            onChange={(e) => setCode(e.target.value)}
          />
        </Field>
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={() => finish(false)} disabled={busy}>
            Cancel
          </Button>
          <Button type="submit" loading={busy} disabled={code.trim().length < 6}>
            Confirm
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
