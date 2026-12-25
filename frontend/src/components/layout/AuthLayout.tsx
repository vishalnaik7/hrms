import type { ReactNode } from "react";

import { useOptionalHost } from "@/features/tenancy/HostProvider";

/** The product mark: the existing app icon (also the favicon and PWA icon). The official logo has
 *  not been supplied; when it is, swap it here and in Logo.tsx. */
export function BrandMark({ className = "size-12" }: { className?: string }) {
  return <img src="/icons/icon.svg" alt="" aria-hidden="true" className={`shrink-0 ${className.replace(/\btext-\S+/g, "")}`} />;
}

/** On a company's address, its own uploaded logo (when it passed its scan); otherwise the product mark. */
function HeaderMark() {
  const host = useOptionalHost();
  if (host?.tenant_logo_url) {
    return <img src={host.tenant_logo_url} alt={`${host.tenant_name ?? "Company"} logo`} className="h-14 max-w-[12rem] object-contain" />;
  }
  return <BrandMark />;
}

/** Centred card used by sign-in, registration and account-recovery pages. */
export function AuthLayout({
  title,
  subtitle,
  children,
  wide = false,
  footer,
}: {
  title: string;
  subtitle?: ReactNode;
  children: ReactNode;
  wide?: boolean;
  footer?: ReactNode;
}) {
  return (
    <div className="flex min-h-full items-center justify-center bg-slate-100 px-4 py-12">
      <div className={wide ? "w-full max-w-xl" : "w-full max-w-sm"}>
        <div className="mb-8 flex flex-col items-center text-center">
          <HeaderMark />
          <h1 className="mt-4 text-2xl font-semibold tracking-tight text-slate-900">{title}</h1>
          {subtitle && <p className="mt-1 text-sm text-slate-500">{subtitle}</p>}
        </div>
        <div className="rounded-xl bg-white p-6 shadow-sm ring-1 ring-slate-200">{children}</div>
        {footer && <div className="mt-6 text-center text-sm text-slate-600">{footer}</div>}
      </div>
    </div>
  );
}
