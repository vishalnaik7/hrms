import { zodResolver } from "@hookform/resolvers/zod";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { Link, Navigate, useLocation, useNavigate } from "react-router";

import { ApiError } from "@/api/client";
import { authApi } from "@/api/endpoints";
import { isMfaRequired, type MfaRequired } from "@/api/mfa";
import { Alert, Button, Field, Input } from "@/components/ui";
import { AuthLayout } from "@/components/layout/AuthLayout";
import { useAuth } from "@/features/auth/AuthProvider";
import { MfaSignInStep } from "@/features/phase19/MfaSignIn";
import { AlternativeSignIn } from "@/features/strength/SignInExtras";
import { loginSchema, type LoginValues } from "@/schemas/auth";

interface Props {
  /** The company name resolved from the host, or null on the platform console. */
  companyName: string | null;
  platform?: boolean;
}

export function LoginPage({ companyName, platform = false }: Props) {
  const { login, status } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [error, setError] = useState<string | null>(null);
  const [unverifiedEmail, setUnverifiedEmail] = useState<string | null>(null);
  const [resent, setResent] = useState(false);
  const [challenge, setChallenge] = useState<MfaRequired | null>(null);
  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<LoginValues>({ resolver: zodResolver(loginSchema), defaultValues: { email: "", password: "" } });

  const from = (location.state as { from?: string } | null)?.from ?? "/";
  if (status === "authenticated") return <Navigate to={from} replace />;

  const onSubmit = handleSubmit(async ({ email, password }) => {
    setError(null);
    setUnverifiedEmail(null);
    setResent(false);
    try {
      const result = await login(email, password);
      if (isMfaRequired(result)) {
        setChallenge(result);
        return;
      }
      navigate(from, { replace: true });
    } catch (e) {
      if (e instanceof ApiError && e.code === "email_not_verified") setUnverifiedEmail(email);
      setError(e instanceof ApiError ? e.message : "Could not reach the server. Try again.");
    }
  });

  if (challenge) {
    return (
      <AuthLayout title="Two-step verification" subtitle={companyName}>
        <MfaSignInStep challenge={challenge} platform={platform} onDone={() => navigate(from, { replace: true })} onCancel={() => setChallenge(null)} />
      </AuthLayout>
    );
  }

  const resend = async () => {
    if (!unverifiedEmail) return;
    try {
      await authApi.resendVerification(unverifiedEmail);
      setResent(true);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not send the e-mail. Try again.");
    }
  };

  return (
    <AuthLayout
      title={platform ? "Platform console" : "Sign in"}
      subtitle={platform ? "ConnectHiveCRM platform owners only" : companyName}
      footer={<Link to="/forgot-password" className="font-medium text-brand-700 hover:text-brand-800">Forgot your password?</Link>}
    >
      <form onSubmit={onSubmit} noValidate className="space-y-5">
        {error && <Alert>{error}</Alert>}
        {unverifiedEmail && (
          <div className="text-sm">
            {resent ? (
              <Alert tone="green">If that address needs verifying, a new link is on its way.</Alert>
            ) : (
              <Button variant="secondary" className="w-full" onClick={resend}>
                Send a new verification link
              </Button>
            )}
          </div>
        )}
        <Field label="Email" htmlFor="email" error={errors.email?.message}>
          <Input
            id="email"
            type="email"
            autoComplete="username"
            autoFocus
            aria-invalid={!!errors.email}
            aria-describedby={errors.email ? "email-error" : undefined}
            {...register("email")}
          />
        </Field>
        <Field label="Password" htmlFor="password" error={errors.password?.message}>
          <Input
            id="password"
            type="password"
            autoComplete="current-password"
            aria-invalid={!!errors.password}
            aria-describedby={errors.password ? "password-error" : undefined}
            {...register("password")}
          />
        </Field>
        <Button type="submit" className="w-full" loading={isSubmitting}>
          Sign in
        </Button>
      </form>
      {!platform && <AlternativeSignIn />}
    </AuthLayout>
  );
}
