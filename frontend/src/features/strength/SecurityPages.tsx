import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { Navigate, useSearchParams } from "react-router";

import { refreshSession } from "@/api/client";
import { securityApi, verificationApi } from "@/api/strength";
import { toast } from "@/components/feedback";
import { Alert, Badge, Button, Card, ErrorState, Field, Input, LoadingState, PageHeader, Select, Textarea } from "@/components/ui";
import { AuthLayout } from "@/components/layout/AuthLayout";
import { errorMessage } from "@/features/admin/components";
import { MfaAdminCard } from "@/features/phase19/MfaPages";
import { useAuth } from "@/features/auth/AuthProvider";
import { useEntitlement } from "@/features/entitlements/EntitlementGate";
import type { OtpChallenge, SsoConfig } from "@/types/strength";
import { ssoError } from "@/features/strength/SignInExtras";
import { formatDateTime } from "@/utils/format";

/** The identity provider redirects here after a successful SSO sign-in; the server has set the
 *  session cookie, and the access token is obtained from the refresh endpoint. */
export function SsoCompletePage() {
  const { adopt, status } = useAuth();
  const [failed, setFailed] = useState(false);
  const started = useRef(false);
  useEffect(() => {
    if (started.current) return;
    started.current = true;
    refreshSession().then((data) => (data ? adopt(data) : setFailed(true)));
  }, [adopt]);
  if (status === "authenticated" && !failed) return <Navigate to="/" replace />;
  return (
    <AuthLayout title="Signing you in" subtitle={null}>
      {failed ? <Alert>Single sign-on could not be completed. Go back to the sign-in page and try again.</Alert> : <LoadingState label="Completing single sign-on…" />}
    </AuthLayout>
  );
}

// --- Company settings -------------------------------------------------------------------

const SSO_STATUS: Record<SsoConfig["status"], { label: string; tone: "gray" | "amber" | "green" | "red" }> = {
  unconfigured: { label: "Not configured", tone: "gray" },
  draft: { label: "Needs a test", tone: "amber" },
  tested: { label: "Tested, off", tone: "amber" },
  active: { label: "On", tone: "green" },
  disabled: { label: "Off", tone: "gray" },
};

function SsoCard() {
  const qc = useQueryClient();
  const [params] = useSearchParams();
  const cfg = useQuery({ queryKey: ["security", "sso"], queryFn: securityApi.sso });
  const [form, setForm] = useState({ protocol: "oidc" as "oidc" | "saml", display_name: "", issuer: "", client_id: "", client_secret: "", scopes: "openid email profile", link_by_verified_email: false, saml_sso_url: "", saml_certificate: "" });
  useEffect(() => {
    if (cfg.data?.configured)
      setForm({
        protocol: cfg.data.protocol === "saml" ? "saml" : "oidc",
        display_name: cfg.data.display_name ?? "",
        issuer: cfg.data.issuer ?? "",
        client_id: cfg.data.client_id ?? "",
        client_secret: "",
        scopes: cfg.data.scopes ?? "openid email profile",
        link_by_verified_email: cfg.data.link_by_verified_email,
        saml_sso_url: cfg.data.saml_sso_url ?? "",
        saml_certificate: "",
      });
  }, [cfg.data]);
  const saml = form.protocol === "saml";
  const save = useMutation({
    mutationFn: () =>
      securityApi.saveSso(
        saml
          ? { protocol: "saml", display_name: form.display_name, issuer: form.issuer, saml_sso_url: form.saml_sso_url, saml_certificate: form.saml_certificate || null }
          : { protocol: "oidc", display_name: form.display_name, issuer: form.issuer, client_id: form.client_id, client_secret: form.client_secret || null, scopes: form.scopes, link_by_verified_email: form.link_by_verified_email },
      ),
    onSuccess: (c) => (qc.setQueryData(["security", "sso"], c), toast("Saved. Run a test sign-in before turning it on.")),
    onError: (e) => toast(errorMessage(e, "Could not save"), "error"),
  });
  const setStatus = useMutation({
    mutationFn: securityApi.ssoStatus,
    onSuccess: (c) => (qc.setQueryData(["security", "sso"], c), toast(c.status === "active" ? "Single sign-on is on." : "Single sign-on is off.")),
    onError: (e) => toast(errorMessage(e, "Could not change the status"), "error"),
  });
  const test = async () => {
    try {
      window.location.assign((await securityApi.ssoTest()).authorization_url);
    } catch (e) {
      toast(errorMessage(e, "The test could not start"), "error");
    }
  };
  if (cfg.isLoading) return <LoadingState />;
  if (cfg.error || !cfg.data) return <ErrorState error={cfg.error} />;
  const c = cfg.data;
  const testResult = params.get("sso_test");
  return (
    <Card title="Single sign-on" actions={<Badge tone={SSO_STATUS[c.status].tone}>{SSO_STATUS[c.status].label}</Badge>}>
      {!c.feature_available ? (
        <p className="text-sm text-slate-600">Single sign-on is not in your plan.</p>
      ) : (
        <form className="space-y-4" onSubmit={(e) => (e.preventDefault(), save.mutate())}>
          {testResult && (testResult === "ok" ? <Alert tone="green">The test sign-in succeeded. You can now turn single sign-on on.</Alert> : <Alert>Test failed: {testResult.replaceAll("_", " ")}.</Alert>)}
          <p className="text-sm text-slate-600">Members sign in with your identity provider. Accounts are never created by single sign-on, and an e-mail domain alone never grants access. Password sign-in keeps working.</p>
          <Field label="Protocol" htmlFor="sso-protocol">
            <Select id="sso-protocol" value={form.protocol} onChange={(e) => setForm({ ...form, protocol: e.target.value as "oidc" | "saml" })}>
              <option value="oidc">OpenID Connect</option>
              <option value="saml">SAML 2.0</option>
            </Select>
          </Field>
          {saml ? (
            <>
              <p className="text-sm text-slate-600">
                Give your identity provider these values (or the <a className="text-brand-700 underline" href="/api/v1/auth/sso/saml/metadata" target="_blank" rel="noreferrer">metadata file</a>). Assertions must be signed; sign-in started from the provider's own portal is not accepted.
              </p>
              <Field label="Our entity ID (audience)" htmlFor="saml-entity"><Input id="saml-entity" readOnly value={c.saml_sp_entity_id} /></Field>
              <Field label="Assertion consumer service URL" htmlFor="saml-acs"><Input id="saml-acs" readOnly value={c.saml_acs_url} /></Field>
              <div className="grid gap-4 sm:grid-cols-2">
                <Field label="Button label" htmlFor="sso-name"><Input id="sso-name" value={form.display_name} onChange={(e) => setForm({ ...form, display_name: e.target.value })} /></Field>
                <Field label="Identity provider entity ID" htmlFor="saml-idp-entity" hint="The issuer shown in your provider's SAML settings"><Input id="saml-idp-entity" value={form.issuer} onChange={(e) => setForm({ ...form, issuer: e.target.value })} /></Field>
              </div>
              <Field label="Identity provider sign-in URL" htmlFor="saml-sso-url" hint="HTTP-Redirect binding, https"><Input id="saml-sso-url" type="url" value={form.saml_sso_url} onChange={(e) => setForm({ ...form, saml_sso_url: e.target.value })} /></Field>
              <Field
                label="Signing certificate (PEM)"
                htmlFor="saml-cert"
                hint={c.saml_certificate_sha256 ? `Stored: SHA-256 ${c.saml_certificate_sha256.slice(0, 23)}…, expires ${c.saml_certificate_expires_at ? formatDateTime(c.saml_certificate_expires_at) : "?"}. Paste again to replace.` : "-----BEGIN CERTIFICATE----- …"}
              >
                <Textarea id="saml-cert" rows={4} className="font-mono text-xs" value={form.saml_certificate} onChange={(e) => setForm({ ...form, saml_certificate: e.target.value })} />
              </Field>
              <p className="text-xs text-slate-500">SAML does not say whether an e-mail address is verified, so members link their account themselves from their account page.</p>
            </>
          ) : (
            <>
              <Field label="Redirect URI (register this with your provider)" htmlFor="sso-redirect"><Input id="sso-redirect" readOnly value={c.redirect_uri} /></Field>
              <div className="grid gap-4 sm:grid-cols-2">
                <Field label="Button label" htmlFor="sso-name"><Input id="sso-name" value={form.display_name} onChange={(e) => setForm({ ...form, display_name: e.target.value })} /></Field>
                <Field label="Issuer URL" htmlFor="sso-issuer" hint="e.g. https://login.example.com"><Input id="sso-issuer" type="url" value={form.issuer} onChange={(e) => setForm({ ...form, issuer: e.target.value })} /></Field>
                <Field label="Client ID" htmlFor="sso-client"><Input id="sso-client" value={form.client_id} onChange={(e) => setForm({ ...form, client_id: e.target.value })} /></Field>
                <Field label="Client secret" htmlFor="sso-secret" hint={c.client_secret_hint ? `Stored (${c.client_secret_hint}); leave empty to keep` : "Stored encrypted, never shown again"}>
                  <Input id="sso-secret" type="password" autoComplete="new-password" value={form.client_secret} onChange={(e) => setForm({ ...form, client_secret: e.target.value })} />
                </Field>
                <Field label="Scopes" htmlFor="sso-scopes"><Input id="sso-scopes" value={form.scopes} onChange={(e) => setForm({ ...form, scopes: e.target.value })} /></Field>
              </div>
              <label className="flex items-start gap-2 text-sm text-slate-700">
                <input type="checkbox" className="mt-0.5 size-4 rounded border-slate-300" checked={form.link_by_verified_email} onChange={(e) => setForm({ ...form, link_by_verified_email: e.target.checked })} />
                On first sign-in, link an existing member whose e-mail the provider confirms as verified (otherwise members link their account themselves).
              </label>
            </>
          )}
          <div className="flex flex-wrap gap-2">
            <Button type="submit" loading={save.isPending}>Save</Button>
            {c.configured && <Button variant="secondary" onClick={test}>Test sign-in</Button>}
            {c.configured && c.status !== "active" && <Button variant="secondary" disabled={c.last_test_message !== "ok"} loading={setStatus.isPending} onClick={() => setStatus.mutate("active")}>Turn on</Button>}
            {c.status === "active" && <Button variant="secondary" loading={setStatus.isPending} onClick={() => setStatus.mutate("disabled")}>Turn off</Button>}
          </div>
          {c.last_test_at && <p className="text-xs text-slate-500">Last test {formatDateTime(c.last_test_at)}: {c.last_test_message === "ok" ? "succeeded" : c.last_test_message?.replaceAll("_", " ")}. {c.linked_users} linked users.</p>}
        </form>
      )}
    </Card>
  );
}

function OtpCard() {
  const qc = useQueryClient();
  const s = useQuery({ queryKey: ["security", "otp"], queryFn: securityApi.otp });
  const save = useMutation({
    mutationFn: securityApi.saveOtp,
    onSuccess: (d) => (qc.setQueryData(["security", "otp"], d), toast("Saved.")),
    onError: (e) => toast(errorMessage(e, "Could not save"), "error"),
  });
  if (s.isLoading) return <LoadingState />;
  if (s.error || !s.data) return <ErrorState error={s.error} />;
  return (
    <Card title="Sign-in with a mobile code" actions={<Badge tone={s.data.otp_login_enabled ? "green" : "gray"}>{s.data.otp_login_enabled ? "On" : "Off"}</Badge>}>
      {!s.data.feature_available ? (
        <p className="text-sm text-slate-600">Mobile codes are not in your plan.</p>
      ) : !s.data.sms_configured ? (
        <Alert>Setup required: no SMS provider is configured for this installation, so codes cannot be sent. Your platform administrator must connect an SMS provider first.</Alert>
      ) : (
        <div className="space-y-3 text-sm">
          <p className="text-slate-600">Members who verified their mobile number can sign in with a 6-digit code sent by SMS. {s.data.verified_users} members have a verified number.</p>
          <Button variant="secondary" loading={save.isPending} onClick={() => save.mutate(!s.data!.otp_login_enabled)}>{s.data.otp_login_enabled ? "Turn off" : "Turn on"}</Button>
        </div>
      )}
    </Card>
  );
}

export function SecuritySettingsPage() {
  return (
    <>
      <PageHeader title="Sign-in security" description="Single sign-on, mobile codes and two-step verification. Passwords and sessions work as before." />
      <div className="grid gap-6 lg:grid-cols-2">
        <SsoCard />
        <OtpCard />
        <MfaAdminCard />
      </div>
    </>
  );
}

// --- Account page additions -------------------------------------------------------------

function PhoneCard() {
  const qc = useQueryClient();
  const status = useQuery({ queryKey: ["me", "phone"], queryFn: securityApi.phone });
  const [phone, setPhone] = useState("");
  const [challenge, setChallenge] = useState<OtpChallenge | null>(null);
  const [code, setCode] = useState("");
  const send = useMutation({ mutationFn: () => securityApi.phoneCode(phone), onSuccess: setChallenge, onError: (e) => toast(errorMessage(e, "The code could not be sent"), "error") });
  const verify = useMutation({
    mutationFn: () => securityApi.phoneVerify(challenge!.challenge_id, code),
    onSuccess: (d) => (qc.setQueryData(["me", "phone"], d), setChallenge(null), setCode(""), toast("Mobile number verified.")),
    onError: (e) => toast(errorMessage(e, "Verification failed"), "error"),
  });
  const remove = useMutation({ mutationFn: securityApi.removePhone, onSuccess: (d) => qc.setQueryData(["me", "phone"], d) });
  if (!status.data) return null;
  return (
    <Card title="Mobile number">
      {status.data.verified ? (
        <div className="flex items-center justify-between gap-2 text-sm">
          <span>{status.data.phone} <Badge tone="green">Verified</Badge></span>
          <Button variant="ghost" onClick={() => remove.mutate()}>Remove</Button>
        </div>
      ) : !status.data.otp_available ? (
        <p className="text-sm text-slate-600">Mobile verification is not available: SMS is not set up for your company.</p>
      ) : !challenge ? (
        <form className="flex flex-wrap items-end gap-2" onSubmit={(e) => (e.preventDefault(), send.mutate())}>
          <Field label="Number" htmlFor="ph-num" hint="International format, e.g. +91 98765 43210"><Input id="ph-num" type="tel" inputMode="tel" value={phone} onChange={(e) => setPhone(e.target.value)} /></Field>
          <Button type="submit" variant="secondary" loading={send.isPending}>Send code</Button>
        </form>
      ) : (
        <form className="flex flex-wrap items-end gap-2" onSubmit={(e) => (e.preventDefault(), verify.mutate())}>
          <Field label="6-digit code" htmlFor="ph-code" hint={challenge.message}><Input id="ph-code" inputMode="numeric" autoComplete="one-time-code" maxLength={6} value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} /></Field>
          <Button type="submit" loading={verify.isPending} disabled={code.length !== 6}>Verify</Button>
        </form>
      )}
    </Card>
  );
}

function SsoLinkCard() {
  const qc = useQueryClient();
  const [params] = useSearchParams();
  const s = useQuery({ queryKey: ["me", "sso"], queryFn: securityApi.mySso });
  const unlink = useMutation({ mutationFn: securityApi.unlinkSso, onSuccess: () => qc.invalidateQueries({ queryKey: ["me", "sso"] }) });
  if (!s.data?.available && !s.data?.linked) return null;
  const result = params.get("sso");
  return (
    <Card title="Single sign-on">
      {result && (result === "linked" ? <Alert tone="green">Your account is linked.</Alert> : <Alert>{ssoError(result)}</Alert>)}
      {s.data.linked ? (
        <div className="flex items-center justify-between gap-2 text-sm">
          <span>Linked to {s.data.name ?? "your identity provider"} <Badge tone="green">Linked</Badge></span>
          <Button variant="ghost" loading={unlink.isPending} onClick={() => unlink.mutate()}>Unlink</Button>
        </div>
      ) : (
        <Button variant="secondary" onClick={async () => {
          try {
            window.location.assign((await securityApi.linkSso()).authorization_url);
          } catch (e) {
            toast(errorMessage(e, "Linking could not start"), "error");
          }
        }}>Link my {s.data.name ?? "identity provider"} account</Button>
      )}
    </Card>
  );
}

function AttendanceConsentCard() {
  const qc = useQueryClient();
  const enabled = !!useEntitlement("attendance.time_tracking")?.allowed;
  const p = useQuery({ queryKey: ["attendance", "verification", "mine"], queryFn: verificationApi.mine, enabled, retry: false });
  const withdraw = useMutation({ mutationFn: verificationApi.withdraw, onSuccess: (d) => (qc.setQueryData(["attendance", "verification", "mine"], d), toast("Agreement withdrawn.")) });
  if (!p.data || (!p.data.selfie_consent && !p.data.location_consent)) return null;
  return (
    <Card title="Clock-in checks">
      <p className="text-sm text-slate-600">You agreed to: {[p.data.selfie_consent && "photo check", p.data.location_consent && "location check"].filter(Boolean).join(" and ")}. If you withdraw, ask HR for an exemption to keep clocking in.</p>
      <div className="mt-3 flex gap-2">
        {p.data.selfie_consent && <Button variant="ghost" onClick={() => withdraw.mutate("selfie")}>Withdraw photo agreement</Button>}
        {p.data.location_consent && <Button variant="ghost" onClick={() => withdraw.mutate("location")}>Withdraw location agreement</Button>}
      </div>
    </Card>
  );
}

/** Extra account cards for company users. */
export function AccountSignInCards() {
  const { user } = useAuth();
  if (user?.scope !== "tenant") return null;
  return (
    <>
      <PhoneCard />
      <SsoLinkCard />
      <AttendanceConsentCard />
    </>
  );
}
