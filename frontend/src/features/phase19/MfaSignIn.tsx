/** Phase 19 batch 4: the second sign-in step (kept small: it loads with the sign-in page). */
import { useEffect, useState, type FormEvent } from "react";

import { ApiError } from "@/api/client";
import { mfaApi, type MfaRequired, type MfaSetup } from "@/api/mfa";
import { Alert, Button, Field, Input } from "@/components/ui";
import { errorMessage } from "@/features/admin/components";
import { useAuth } from "@/features/auth/AuthProvider";

/** The QR code is an SVG produced by our server; shown as an image so it can never run script. */
export function QrCode({ setup }: { setup: MfaSetup }) {
  return (
    <div className="space-y-3">
      <img
        src={`data:image/svg+xml;utf8,${encodeURIComponent(setup.qr_svg)}`}
        alt="QR code for your authenticator app"
        className="mx-auto size-44 rounded border border-slate-200 bg-white p-1"
      />
      <p className="text-center text-xs text-slate-500">
        Can't scan it? Enter this key in the app: <code className="font-mono break-all text-slate-800">{setup.secret}</code>
      </p>
    </div>
  );
}

export function RecoveryCodes({ codes }: { codes: string[] }) {
  return (
    <div className="space-y-2">
      <Alert tone="green">
        Save these recovery codes somewhere safe. Each works once if you lose your phone. They will not be shown again.
      </Alert>
      <ul aria-label="Recovery codes" className="grid grid-cols-2 gap-2 rounded bg-slate-50 p-3 font-mono text-sm">
        {codes.map((c) => (
          <li key={c}>{c}</li>
        ))}
      </ul>
      <Button variant="secondary" onClick={() => void navigator.clipboard?.writeText(codes.join("\n"))}>
        Copy codes
      </Button>
    </div>
  );
}

export const CODE_HINT = "6-digit code from your authenticator app, or a recovery code";

/** The second sign-in step, after a correct password or mobile code. */
/** ``platform``: the platform console (Phase 20), where two-step verification is always required. */
export function MfaSignInStep({
  challenge,
  onDone,
  onCancel,
  platform = false,
}: {
  challenge: MfaRequired;
  onDone: () => void;
  onCancel: () => void;
  platform?: boolean;
}) {
  const { adopt } = useAuth();
  const [code, setCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [setup, setSetup] = useState<MfaSetup | null>(null);
  const [codes, setCodes] = useState<string[] | null>(null);
  const [finish, setFinish] = useState<(() => void) | null>(null);

  useEffect(() => {
    if (challenge.kind !== "setup") return;
    mfaApi.loginSetup(challenge.challenge_token).then(setSetup, (e) => setError(errorMessage(e, "Set-up could not start")));
  }, [challenge]);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      if (challenge.kind === "verify") {
        adopt(await mfaApi.verify(challenge.challenge_token, code.trim()));
        onDone();
      } else {
        const out = await mfaApi.loginSetupConfirm(challenge.challenge_token, code.trim());
        setCodes(out.recovery_codes);
        setFinish(() => () => {
          adopt(out.session);
          onDone();
        });
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Verification failed");
    } finally {
      setBusy(false);
    }
  };

  if (codes && finish) {
    return (
      <div className="space-y-4">
        <RecoveryCodes codes={codes} />
        <Button className="w-full" onClick={finish}>
          I have saved them — continue
        </Button>
      </div>
    );
  }

  return (
    <form onSubmit={submit} noValidate className="space-y-4">
      {error && <Alert>{error}</Alert>}
      {challenge.kind === "setup" ? (
        <>
          <p className="text-sm text-slate-600">
            {platform ? "The platform console requires two-step verification." : "Your company requires two-step verification."} Scan this code with an authenticator app (for example Google
            Authenticator, Microsoft Authenticator or 1Password), then enter the 6-digit code it shows.
          </p>
          {setup && <QrCode setup={setup} />}
        </>
      ) : (
        <p className="text-sm text-slate-600">Enter the code from your authenticator app. Lost your phone? Use a recovery code.</p>
      )}
      <Field label="Verification code" htmlFor="mfa-code" hint={challenge.kind === "verify" ? CODE_HINT : undefined}>
        <Input
          id="mfa-code"
          autoComplete="one-time-code"
          inputMode={challenge.kind === "setup" ? "numeric" : "text"}
          autoFocus
          value={code}
          onChange={(e) => setCode(e.target.value)}
        />
      </Field>
      <Button type="submit" className="w-full" loading={busy} disabled={code.trim().length < 6 || (challenge.kind === "setup" && !setup)}>
        {challenge.kind === "setup" ? "Turn on and sign in" : "Verify"}
      </Button>
      <button type="button" className="block w-full text-center text-sm font-medium text-brand-700 hover:text-brand-800" onClick={onCancel}>
        Back to sign in
      </button>
    </form>
  );
}
