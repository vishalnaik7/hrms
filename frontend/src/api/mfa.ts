/** Phase 19 batch 4: two-step verification (TOTP). Kept apart from the other batch 4 clients
 * because sign-in loads it. */
import { api, session } from "@/api/client";
import type { TokenResponse } from "@/types/api";

// --- Two-step verification ------------------------------------------------------------------------

export interface MfaRequired {
  mfa_required: true;
  kind: "verify" | "setup";
  challenge_token: string;
  expires_in: number;
}

export function isMfaRequired(x: unknown): x is MfaRequired {
  return typeof x === "object" && x !== null && (x as { mfa_required?: unknown }).mfa_required === true;
}

export interface MfaSetup {
  secret: string;
  otpauth_uri: string;
  qr_svg: string;
}

export interface MfaEnabled {
  recovery_codes: string[];
  session: TokenResponse;
}

export interface MfaStatus {
  enabled: boolean;
  enabled_at: string | null;
  recovery_codes_remaining: number;
  policy: MfaPolicy;
  required: boolean;
  setup_pending: boolean;
}

export type MfaPolicy = "optional" | "privileged" | "all";

export interface MfaAdmin {
  policy: MfaPolicy;
  members: number;
  enrolled: number;
  required_not_enrolled: number;
  users: {
    user_id: string;
    full_name: string;
    email: string;
    role: string;
    privileged: boolean;
    required: boolean;
    enabled: boolean;
    enabled_at: string | null;
  }[];
}

export const mfaApi = {
  verify: (challenge_token: string, code: string) =>
    api.post<TokenResponse>("/auth/mfa/verify", { challenge_token, code }, { noRetry: true }),
  loginSetup: (challenge_token: string) => api.post<MfaSetup>("/auth/mfa/setup", { challenge_token }, { noRetry: true }),
  loginSetupConfirm: (challenge_token: string, code: string) =>
    api.post<MfaEnabled>("/auth/mfa/setup/confirm", { challenge_token, code }, { noRetry: true }),
  status: () => api.get<MfaStatus>("/me/mfa"),
  setup: () => api.post<MfaSetup>("/me/mfa/setup"),
  async enable(code: string): Promise<MfaEnabled> {
    const out = await api.post<MfaEnabled>("/me/mfa/enable", { code }, { noRetry: true });
    // Turning it on ends other sessions and returns a fresh one for this browser.
    session.setToken(out.session.access_token);
    return out;
  },
  async disable(password: string, code: string): Promise<TokenResponse> {
    const out = await api.post<TokenResponse>("/me/mfa/disable", { password, code }, { noRetry: true });
    session.setToken(out.access_token);
    return out;
  },
  regenerate: (password: string, code: string) =>
    api.post<{ recovery_codes: string[] }>("/me/mfa/recovery-codes", { password, code }, { noRetry: true }),
  admin: () => api.get<MfaAdmin>("/company/security/mfa"),
  setPolicy: (policy: MfaPolicy) => api.put<MfaAdmin>("/company/security/mfa/policy", { policy }),
  reset: (userId: string, reason: string) => api.post<void>(`/company/security/mfa/users/${userId}/reset`, { reason }),
};
