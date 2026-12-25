import { useQueryClient } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { session } from "@/api/client";
import { authApi } from "@/api/endpoints";
import { isMfaRequired, type MfaRequired } from "@/api/mfa";
import type { Me, TokenResponse } from "@/types/api";
import type { Permission } from "@/utils/permissions";

type Status = "loading" | "authenticated" | "anonymous";

interface AuthContextValue {
  status: Status;
  user: Me | null;
  /** True after an explicit sign-out (as opposed to an expired session). */
  signedOut: boolean;
  /** Resolves to the user, or to a second-step challenge when two-step verification applies. */
  login: (email: string, password: string) => Promise<Me | MfaRequired>;
  /** Accept an invitation and start the session it returns. */
  acceptInvitation: (body: { token: string; password: string; full_name?: string }) => Promise<Me>;
  logout: () => Promise<void>;
  /** Start using a session obtained another way (mobile code, single sign-on). */
  adopt: (data: TokenResponse) => Me;
  /** Re-read the signed-in user, e.g. after company settings or the user's own role change. */
  refresh: () => Promise<void>;
  can: (...perms: Permission[]) => boolean;
  canAny: (...perms: Permission[]) => boolean;
}

const AuthContext = createContext<AuthContextValue | null>(null);

/**
 * ``restoreSession`` is false on the public apex, which has no sessions; there the user
 * is always anonymous.
 */
export function AuthProvider({ children, restoreSession = true }: { children: ReactNode; restoreSession?: boolean }) {
  const queryClient = useQueryClient();
  const [user, setUser] = useState<Me | null>(null);
  const [status, setStatus] = useState<Status>(restoreSession ? "loading" : "anonymous");
  const [signedOut, setSignedOut] = useState(false);
  // Bumped on every explicit sign-in/out so a slower session restore cannot overwrite it.
  const generation = useRef(0);

  useEffect(() => {
    if (!restoreSession) return;
    let cancelled = false;
    const started = generation.current;
    // Restore the session from the HttpOnly refresh cookie after a page load.
    authApi.restore().then((data) => {
      if (cancelled || generation.current !== started) return;
      setUser(data?.user ?? null);
      setStatus(data ? "authenticated" : "anonymous");
    });
    session.onExpired(() => {
      setUser(null);
      setStatus("anonymous");
      queryClient.clear();
    });
    return () => {
      cancelled = true;
    };
  }, [queryClient, restoreSession]);

  const login = useCallback(async (email: string, password: string) => {
    const data = await authApi.login(email, password);
    if (isMfaRequired(data)) return data;
    generation.current += 1;
    queryClient.clear();
    setSignedOut(false);
    setUser(data.user);
    setStatus("authenticated");
    return data.user;
  }, [queryClient]);

  const acceptInvitation = useCallback(async (body: { token: string; password: string; full_name?: string }) => {
    const data = await authApi.acceptInvitation(body);
    generation.current += 1;
    queryClient.clear();
    setSignedOut(false);
    setUser(data.user);
    setStatus("authenticated");
    return data.user;
  }, [queryClient]);

  const adopt = useCallback((data: TokenResponse) => {
    session.setToken(data.access_token);
    generation.current += 1;
    queryClient.clear();
    setSignedOut(false);
    setUser(data.user);
    setStatus("authenticated");
    return data.user;
  }, [queryClient]);

  const logout = useCallback(async () => {
    generation.current += 1;
    try {
      await authApi.logout();
    } finally {
      queryClient.clear();
      setSignedOut(true);
      setUser(null);
      setStatus("anonymous");
    }
  }, [queryClient]);

  const refresh = useCallback(async () => {
    setUser(await authApi.me());
  }, []);

  const value = useMemo<AuthContextValue>(() => {
    const perms = new Set(user?.permissions ?? []);
    return {
      status,
      user,
      signedOut,
      login,
      acceptInvitation,
      logout,
      adopt,
      refresh,
      can: (...p) => p.every((x) => perms.has(x)),
      canAny: (...p) => p.some((x) => perms.has(x)),
    };
  }, [status, user, signedOut, login, acceptInvitation, logout, adopt, refresh]);

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside <AuthProvider>");
  return ctx;
}
