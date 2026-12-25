import { zodResolver } from "@hookform/resolvers/zod";
import { lazy, Suspense, useState } from "react";
import { useForm } from "react-hook-form";
import { useNavigate } from "react-router";

import { ApiError } from "@/api/client";
import { authApi } from "@/api/endpoints";
import { Alert, Badge, Button, Card, Field, Input, PageHeader } from "@/components/ui";
import { useAuth } from "@/features/auth/AuthProvider";
import { changePasswordSchema, type ChangePasswordValues } from "@/schemas/auth";
import { ROLE_LABELS } from "@/utils/format";

export function ChangePasswordForm() {
  const { logout } = useAuth();
  const navigate = useNavigate();
  const [error, setError] = useState<string | null>(null);
  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<ChangePasswordValues>({
    resolver: zodResolver(changePasswordSchema),
    defaultValues: { current_password: "", new_password: "", confirm: "" },
  });

  const submit = handleSubmit(async (v) => {
    setError(null);
    try {
      await authApi.changePassword(v.current_password, v.new_password);
      // Every session is revoked server-side; sign in again with the new password.
      await logout();
      navigate("/login", { replace: true });
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not change your password");
    }
  });

  return (
    <Card title="Change password">
      <form onSubmit={submit} noValidate className="space-y-4">
        {error && <Alert>{error}</Alert>}
        <Field label="Current password" htmlFor="current_password" error={errors.current_password?.message}>
          <Input id="current_password" type="password" autoComplete="current-password" {...register("current_password")} />
        </Field>
        <Field label="New password" htmlFor="new_password" error={errors.new_password?.message}>
          <Input id="new_password" type="password" autoComplete="new-password" {...register("new_password")} />
        </Field>
        <Field label="Confirm new password" htmlFor="confirm" error={errors.confirm?.message}>
          <Input id="confirm" type="password" autoComplete="new-password" {...register("confirm")} />
        </Field>
        <Button type="submit" loading={isSubmitting}>
          Change password
        </Button>
      </form>
    </Card>
  );
}


const MfaAccountCard = lazy(() => import("@/features/phase19/MfaPages").then((m) => ({ default: m.MfaAccountCard })));
const PlatformMfaAccountCard = lazy(() =>
  import("@/features/platform-owner/SecurityPages").then((m) => ({ default: m.PlatformMfaAccountCard })),
);
const AccountSignInCards = lazy(() => import("@/features/strength/SecurityPages").then((m) => ({ default: m.AccountSignInCards })));

/** Signed-in account details, shared by company users and platform owners. */
export function AccountPage() {
  const { user } = useAuth();
  const [resent, setResent] = useState(false);
  if (!user) return null;

  const rows: [string, React.ReactNode][] = [
    ["Name", user.full_name],
    ["E-mail", user.email],
    [
      "E-mail status",
      user.email_verified ? (
        <Badge tone="green">Verified</Badge>
      ) : (
        <span className="flex items-center justify-end gap-2">
          <Badge tone="amber">Not verified</Badge>
          {resent ? (
            <span className="text-xs text-slate-500">Link sent</span>
          ) : (
            <button
              type="button"
              className="text-xs font-medium text-brand-700 hover:text-brand-800"
              onClick={async () => {
                await authApi.resendVerification(user.email);
                setResent(true);
              }}
            >
              Resend link
            </button>
          )}
        </span>
      ),
    ],
    ["Role", ROLE_LABELS[user.role.code] ?? user.role.name],
  ];
  if (user.tenant) {
    rows.push(["Company", user.tenant.name], ["Company address", user.tenant.hostname ?? user.tenant.slug]);
  }

  return (
    <>
      <PageHeader title="Account" description="Your sign-in details." />
      <div className="grid gap-6 lg:grid-cols-2">
        <Card title="Details">
          <dl className="divide-y divide-slate-100 text-sm">
            {rows.map(([label, value]) => (
              <div key={label} className="flex justify-between gap-4 py-2.5">
                <dt className="text-slate-500">{label}</dt>
                <dd className="text-right font-medium break-all text-slate-900">{value}</dd>
              </div>
            ))}
          </dl>
        </Card>
        <ChangePasswordForm />
        <Suspense fallback={null}>
          {user.tenant ? <MfaAccountCard /> : user.scope === "platform" && <PlatformMfaAccountCard />}
          <AccountSignInCards />
        </Suspense>
      </div>
    </>
  );
}
