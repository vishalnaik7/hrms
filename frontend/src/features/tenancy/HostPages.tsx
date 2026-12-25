import { AuthLayout } from "@/components/layout/AuthLayout";
import { apexUrl } from "@/utils/hosts";

/** Shown when this hostname is not a registered company or platform address. */
export function UnknownHostPage() {
  return (
    <AuthLayout title="Company not found" subtitle="No company is registered at this address.">
      <div className="space-y-4 text-sm text-slate-600">
        <p>Check the address for typos, or ask your administrator for your company's sign-in link.</p>
        <a href={apexUrl("/")} className="font-medium text-brand-700 hover:text-brand-800">
          Go to ConnectHiveCRM
        </a>
      </div>
    </AuthLayout>
  );
}

export function TenantInactivePage({ companyName }: { companyName: string | null }) {
  return (
    <AuthLayout title="Account not active" subtitle={companyName ?? undefined}>
      <p className="text-sm text-slate-600">
        This company's ConnectHiveCRM account has been deactivated. Your data has not been deleted. Contact your
        company administrator or ConnectHiveCRM support to restore access.
      </p>
    </AuthLayout>
  );
}
