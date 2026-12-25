import { zodResolver } from "@hookform/resolvers/zod";
import { useEffect, useRef, useState } from "react";
import { useForm } from "react-hook-form";
import { Link, useSearchParams } from "react-router";
import { z } from "zod";

import { ApiError } from "@/api/client";
import { authApi } from "@/api/endpoints";
import { Alert, Button, Field, Input, LoadingState } from "@/components/ui";
import { AuthLayout } from "@/components/layout/AuthLayout";
import { strongPassword } from "@/schemas/auth";

const emailSchema = z.object({ email: z.string().trim().min(1, "Enter your email").email("Enter a valid email address") });
type EmailValues = z.infer<typeof emailSchema>;

const backToSignIn = (
  <Link to="/login" className="font-medium text-brand-700 hover:text-brand-800">
    Back to sign in
  </Link>
);

function apiMessage(e: unknown, fallback: string): string {
  return e instanceof ApiError ? e.message : fallback;
}

/** Shared "enter your e-mail" form for password reset and resending verification. */
function EmailRequestForm({ submitLabel, onSubmit }: { submitLabel: string; onSubmit: (email: string) => Promise<string> }) {
  const [done, setDone] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<EmailValues>({ resolver: zodResolver(emailSchema), defaultValues: { email: "" } });

  if (done) return <Alert tone="green">{done}</Alert>;

  return (
    <form
      noValidate
      className="space-y-5"
      onSubmit={handleSubmit(async ({ email }) => {
        setError(null);
        try {
          setDone(await onSubmit(email));
        } catch (e) {
          setError(apiMessage(e, "Could not reach the server. Try again."));
        }
      })}
    >
      {error && <Alert>{error}</Alert>}
      <Field label="Email" htmlFor="email" error={errors.email?.message}>
        <Input
          id="email"
          type="email"
          autoComplete="email"
          autoFocus
          aria-invalid={!!errors.email}
          aria-describedby={errors.email ? "email-error" : undefined}
          {...register("email")}
        />
      </Field>
      <Button type="submit" className="w-full" loading={isSubmitting}>
        {submitLabel}
      </Button>
    </form>
  );
}

export function ForgotPasswordPage() {
  return (
    <AuthLayout title="Reset your password" subtitle="We will e-mail you a link to choose a new password." footer={backToSignIn}>
      <EmailRequestForm
        submitLabel="Send reset link"
        onSubmit={async (email) => (await authApi.forgotPassword(email)).message}
      />
    </AuthLayout>
  );
}

const resetSchema = z
  .object({ password: strongPassword, confirm: z.string() })
  .refine((v) => v.password === v.confirm, { path: ["confirm"], message: "Passwords do not match" });
type ResetValues = z.infer<typeof resetSchema>;

export function ResetPasswordPage() {
  const [params] = useSearchParams();
  const token = params.get("token") ?? "";
  const [done, setDone] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<ResetValues>({ resolver: zodResolver(resetSchema), defaultValues: { password: "", confirm: "" } });

  if (!token) {
    return (
      <AuthLayout title="Reset your password" footer={backToSignIn}>
        <Alert>This reset link is incomplete. Request a new one from the sign-in page.</Alert>
      </AuthLayout>
    );
  }

  return (
    <AuthLayout title="Choose a new password" footer={backToSignIn}>
      {done ? (
        <div className="space-y-4">
          <Alert tone="green">{done}</Alert>
          <Link to="/login" className="block text-center text-sm font-medium text-brand-700 hover:text-brand-800">
            Sign in
          </Link>
        </div>
      ) : (
        <form
          noValidate
          className="space-y-5"
          onSubmit={handleSubmit(async ({ password }) => {
            setError(null);
            try {
              setDone((await authApi.resetPassword(token, password)).message);
            } catch (e) {
              setError(apiMessage(e, "Could not reset the password. Try again."));
            }
          })}
        >
          {error && (
            <Alert>
              {error}{" "}
              <Link to="/forgot-password" className="font-medium underline">
                Request a new link
              </Link>
            </Alert>
          )}
          <Field label="New password" htmlFor="password" error={errors.password?.message} hint="At least 10 characters, with upper-case, lower-case and a digit">
            <Input id="password" type="password" autoComplete="new-password" aria-invalid={!!errors.password} {...register("password")} />
          </Field>
          <Field label="Confirm new password" htmlFor="confirm" error={errors.confirm?.message}>
            <Input id="confirm" type="password" autoComplete="new-password" aria-invalid={!!errors.confirm} {...register("confirm")} />
          </Field>
          <Button type="submit" className="w-full" loading={isSubmitting}>
            Set new password
          </Button>
        </form>
      )}
    </AuthLayout>
  );
}

export function VerifyEmailPage() {
  const [params] = useSearchParams();
  const token = params.get("token") ?? "";
  const [state, setState] = useState<{ status: "working" | "done" | "failed"; message: string }>({
    status: token ? "working" : "failed",
    message: token ? "" : "This verification link is incomplete.",
  });
  // Tokens are single-use: never submit twice (React StrictMode runs effects twice in development).
  const submitted = useRef(false);

  useEffect(() => {
    if (!token || submitted.current) return;
    submitted.current = true;
    authApi
      .verifyEmail(token)
      .then((r) => setState({ status: "done", message: r.message }))
      .catch((e) => setState({ status: "failed", message: apiMessage(e, "Could not verify the address. Try again.") }));
  }, [token]);

  return (
    <AuthLayout title="Verify your e-mail" footer={backToSignIn}>
      {state.status === "working" && <LoadingState label="Verifying…" />}
      {state.status === "done" && (
        <div className="space-y-4">
          <Alert tone="green">{state.message}</Alert>
          <Link to="/login" className="block text-center text-sm font-medium text-brand-700 hover:text-brand-800">
            Sign in
          </Link>
        </div>
      )}
      {state.status === "failed" && (
        <div className="space-y-5">
          <Alert>{state.message}</Alert>
          <p className="text-sm text-slate-600">Enter your e-mail address to receive a new verification link.</p>
          <EmailRequestForm
            submitLabel="Send new link"
            onSubmit={async (email) => (await authApi.resendVerification(email)).message}
          />
        </div>
      )}
    </AuthLayout>
  );
}
