import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode, useMemo } from "react";
import { createRoot } from "react-dom/client";
import { RouterProvider } from "react-router";

import { ApiError } from "@/api/client";
import { AuthProvider } from "@/features/auth/AuthProvider";
import { HostProvider, useHost } from "@/features/tenancy/HostProvider";
import { createRouterForHost } from "@/routes/router";
import "./index.css";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 30_000,
      refetchOnWindowFocus: false,
      // Client errors (403/404/422) will not succeed on retry.
      retry: (count, error) => !(error instanceof ApiError && error.status < 500) && count < 2,
    },
  },
});

/** Mounts the route tree for what this host is: public apex, platform console or a company. */
function App() {
  const host = useHost();
  const router = useMemo(() => createRouterForHost(host), [host]);
  const hasSessions = host.kind !== "apex" && host.tenant_status !== "inactive";
  return (
    <AuthProvider restoreSession={hasSessions}>
      <RouterProvider router={router} />
    </AuthProvider>
  );
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <HostProvider>
        <App />
      </HostProvider>
    </QueryClientProvider>
  </StrictMode>,
);

// Installable web app: the service worker only provides an offline page (it never caches API
// responses). Registered in production builds only.
if (import.meta.env.PROD && "serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js").catch(() => undefined);
  });
}
