import { useQuery } from "@tanstack/react-query";
import { createContext, useContext, type ReactNode } from "react";

import { ApiError } from "@/api/client";
import { authApi } from "@/api/endpoints";
import { ErrorState, LoadingState } from "@/components/ui";
import { UnknownHostPage } from "@/features/tenancy/HostPages";
import type { HostInfo } from "@/types/api";

const HostContext = createContext<HostInfo | null>(null);

/**
 * Resolves the browser's hostname through the API before anything else renders.
 * The server decides which company (if any) this host belongs to; the client never
 * derives a tenant on its own.
 */
export function HostProvider({ children }: { children: ReactNode }) {
  const host = useQuery({ queryKey: ["host"], queryFn: authApi.host, staleTime: Infinity, retry: false });

  if (host.isLoading) return <LoadingState label="Loading…" />;
  if (host.error instanceof ApiError && host.error.status === 404) return <UnknownHostPage />;
  if (host.error || !host.data) {
    return (
      <div className="mx-auto max-w-lg px-4 py-16">
        <ErrorState error={host.error} onRetry={() => host.refetch()} />
      </div>
    );
  }
  return <HostContext.Provider value={host.data}>{children}</HostContext.Provider>;
}

export function useHost(): HostInfo {
  const ctx = useContext(HostContext);
  if (!ctx) throw new Error("useHost must be used inside <HostProvider>");
  return ctx;
}

/** The host when inside a HostProvider (null in isolated component tests). */
export function useOptionalHost(): HostInfo | null {
  return useContext(HostContext);
}

export function isTenantHost(host: HostInfo): boolean {
  return host.kind === "tenant_subdomain" || host.kind === "custom_domain";
}
