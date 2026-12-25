import { useState, type FormEvent } from "react";
import { KeyRound, Smartphone } from "lucide-react";
import { useNavigate, useSearchParams } from "react-router";

import { ApiError } from "@/api/client";
import { isMfaRequired, type MfaRequired } from "@/api/mfa";
import { securityApi } from "@/api/strength";
import { Alert, Button, Field, Input } from "@/components/ui";
import { errorMessage } from "@/features/admin/components";
import { useAuth } from "@/features/auth/AuthProvider";
import { MfaSignInStep } from "@/features/phase19/MfaSignIn";
import { useOptionalHost } from "@/features/tenancy/HostProvider";
import type { OtpChallenge } from "@/types/strength";

const SSO_ERRORS: Record<string, string> = {
  invalid_state: "The sign-in link expired or was already used. Start again.",
  not_linked: "Your identity-provider account is not linked to a user here. Sign in with your password and link it under Account, or ask your administrator.",
  not_member: "You do not have an active account at this company.",
  provider_denied: "The identity provider did not complete the sign-in.",
  account_locked: "Your account is locked. Try again later or ask your administrator.",
  email_not_verified: "Verify your e-mail address before signing in.",
  identity_in_use: "That identity is already linked to another user.",
  not_configured: "Single sign-on is not available for this company.",
};
export const ssoError = (code: string) => SSO_ERRORS[code] ?? "Single sign-on failed. Try again or sign in with your password.";

// --- Login page additions ---------------------------------------------------------------

/** SSO and mobile-code sign-in, shown only when the company offers them. */
export function AlternativeSignIn() {
  const { adopt } = useAuth();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const host = useOptionalHost();
  const methods = { data: host ? { sso: !!host.sso, sso_name: host.sso_name ?? null, otp: !!host.otp } : null };
  const [error, setError] = useState<string | null>(params.get("sso_error") ? ssoError(params.get("sso_error")!) : null);
  const [phone, setPhone] = useState("");
  const [challenge, setChallenge] = useState<OtpChallenge | null>(null);
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [mfa, setMfa] = useState<MfaRequired | null>(null);
  if (!methods.data || (!methods.data.sso && !methods.data.otp)) return error ? <Alert>{error}</Alert> : null;
  const sso = async () => {
    setBusy(true);
    try {
      window.location.assign((await securityApi.ssoStart()).authorization_url);
    } catch (e) {
      setError(errorMessage(e, "Single sign-on could not start"));
      setBusy(false);
    }
  };
  const send = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      setChallenge(await securityApi.otpRequest(phone));
    } catch (err) {
      setError(errorMessage(err, "The code could not be sent"));
    } finally {
      setBusy(false);
    }
  };
  const verify = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      const result = await securityApi.otpVerify(challenge!.challenge_id, code);
      if (isMfaRequired(result)) {
        setMfa(result);
        setBusy(false);
        return;
      }
      adopt(result);
      navigate("/", { replace: true });
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Sign-in failed");
      setBusy(false);
    }
  };
  if (mfa) {
    return (
      <div className="mt-6 border-t border-slate-200 pt-6">
        <MfaSignInStep challenge={mfa} onDone={() => navigate("/", { replace: true })} onCancel={() => setMfa(null)} />
      </div>
    );
  }
  return (
    <div className="mt-6 space-y-4 border-t border-slate-200 pt-6">
      {error && <Alert>{error}</Alert>}
      {methods.data.sso && (
        <Button variant="secondary" className="w-full" loading={busy && !challenge && !phone} onClick={sso}>
          <KeyRound className="size-4" aria-hidden="true" /> Sign in with {methods.data.sso_name ?? "single sign-on"}
        </Button>
      )}
      {methods.data.otp &&
        (!challenge ? (
          <form onSubmit={send} className="space-y-3">
            <Field label="Mobile number" htmlFor="otp-phone" hint="Your verified number, e.g. +91 98765 43210">
              <Input id="otp-phone" type="tel" inputMode="tel" autoComplete="tel" value={phone} onChange={(e) => setPhone(e.target.value)} />
            </Field>
            <Button type="submit" variant="secondary" className="w-full" loading={busy} disabled={phone.trim().length < 6}>
              <Smartphone className="size-4" aria-hidden="true" /> Send me a code
            </Button>
          </form>
        ) : (
          <form onSubmit={verify} className="space-y-3">
            <p className="text-sm text-slate-600">{challenge.message} It expires in {Math.round(challenge.expires_in / 60)} minutes.</p>
            <Field label="6-digit code" htmlFor="otp-code">
              <Input id="otp-code" inputMode="numeric" autoComplete="one-time-code" maxLength={6} pattern="\d{6}" value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} />
            </Field>
            <Button type="submit" className="w-full" loading={busy} disabled={code.length !== 6}>Sign in</Button>
            <button type="button" className="text-xs font-medium text-brand-700 hover:underline" onClick={() => (setChallenge(null), setCode(""))}>Use another number</button>
          </form>
        ))}
    </div>
  );
}

