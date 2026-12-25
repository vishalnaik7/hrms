import { useQuery } from "@tanstack/react-query";
import { useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";

import { ApiError } from "@/api/client";
import { authApi } from "@/api/endpoints";
import { AuthLayout } from "@/components/layout/AuthLayout";
import { Alert, Button, Field, Input, LoadingState } from "@/components/ui";
import { useAuth } from "@/features/auth/AuthProvider";
import { strongPassword } from "@/schemas/auth";
import { formatDateTime } from "@/utils/format";

/** Read the token once and remove it from the address bar (and so from history and referrers). */
function useInvitationToken(): string {
  const [token] = useState(() => new URLSearchParams(window.location.search).get("token") ?? "");
  useEffect(() => {
    if (token) window.history.replaceState(window.history.state, "", window.location.pathname);
  }, [token]);
  return token;
}

export function AcceptInvitationPage() {
  const token = useInvitationToken();
  const info = useQuery({
    queryKey: ["invitation", token],
    queryFn: () => authApi.invitationInfo(token),
    enabled: !!token,
    retry: false,
    staleTime: Infinity,
  });

  if (!token || info.error) {
    const message =
      info.error instanceof ApiError ? info.error.message : "This invitation link is incomplete. Ask your administrator for a new one.";
    return (
      <AuthLayout title="Invitation">
        <Alert>{message}</Alert>
        <Link to="/login" className="mt-4 block text-center text-sm font-medium text-brand-700 hover:text-brand-800">
          Go to sign in
        </Link>
      </AuthLayout>
    );
  }
  if (info.isLoading || !info.data) return <LoadingState />;
  return <AcceptForm token={token} info={info.data} />;
}

function AcceptForm({ token, info }: { token: string; info: Awaited<ReturnType<typeof authApi.invitationInfo>> }) {
  const { acceptInvitation } = useAuth();
  const navigate = useNavigate();
  const [fullName, setFullName] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    const next: Record<string, string> = {};
    if (!info.existing_account) {
      const check = strongPassword.safeParse(password);
      if (!check.success) next.password = check.error.issues[0]?.message ?? "Choose a stronger password";
      if (password !== confirm) next.confirm = "The passwords do not match";
    } else if (!password) {
      next.password = "Enter your current password";
    }
    setErrors(next);
    if (Object.keys(next).length) return;
    setBusy(true);
    try {
      await acceptInvitation({ token, password, ...(fullName.trim() && !info.existing_account ? { full_name: fullName.trim() } : {}) });
      navigate("/", { replace: true });
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not accept the invitation. Try again.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <AuthLayout
      title={`Join ${info.company}`}
      subtitle={
        <>
          {info.invited_by ? `${info.invited_by} invited you` : "You are invited"} as <strong>{info.role}</strong>. The invitation
          expires {formatDateTime(info.expires_at)}.
        </>
      }
    >
      <form noValidate onSubmit={submit} className="space-y-5">
        {error && <Alert>{error}</Alert>}
        <Field label="E-mail" htmlFor="invite-email">
          <Input id="invite-email" value={info.email} disabled readOnly />
        </Field>
        {info.existing_account ? (
          <>
            <p className="text-sm text-slate-600">
              You already have a ConnectHiveCRM account. Confirm with its password to add {info.company} to it.
            </p>
            <Field label="Your password" htmlFor="password" error={errors.password}>
              <Input id="password" type="password" autoComplete="current-password" aria-invalid={!!errors.password} value={password} onChange={(e) => setPassword(e.target.value)} />
            </Field>
            <Link to="/forgot-password" className="block text-sm text-brand-700 hover:text-brand-800">
              Forgot your password?
            </Link>
          </>
        ) : (
          <>
            <Field label="Your name" htmlFor="full_name" hint="Optional; you can change it later">
              <Input id="full_name" autoComplete="name" maxLength={200} value={fullName} onChange={(e) => setFullName(e.target.value)} />
            </Field>
            <Field label="Choose a password" htmlFor="password" error={errors.password} hint="At least 10 characters, with upper-case, lower-case and a digit">
              <Input id="password" type="password" autoComplete="new-password" aria-invalid={!!errors.password} value={password} onChange={(e) => setPassword(e.target.value)} />
            </Field>
            <Field label="Confirm password" htmlFor="confirm" error={errors.confirm}>
              <Input id="confirm" type="password" autoComplete="new-password" aria-invalid={!!errors.confirm} value={confirm} onChange={(e) => setConfirm(e.target.value)} />
            </Field>
          </>
        )}
        <Button type="submit" className="w-full" loading={busy}>
          Accept invitation
        </Button>
      </form>
    </AuthLayout>
  );
}
