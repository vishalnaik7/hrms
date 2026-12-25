/** Phase 20: platform-console security (two-step verification for platform administrators). */
import { api, session } from "@/api/client";
import type { MfaSetup } from "@/api/mfa";
import type { TokenResponse } from "@/types/api";

export interface PlatformMfaStatus {
  enabled: boolean;
  enabled_at: string | null;
  recovery_codes_remaining: number;
  /** Always true: the console cannot be used without a second factor. */
  required: boolean;
  /** When this session last passed the second factor (sign-in or step-up). */
  last_verified_at: string | null;
  replacement_pending: boolean;
}

export interface PlatformMfaMember {
  membership_id: string;
  email: string;
  full_name: string;
  active: boolean;
  enabled: boolean;
  enabled_at: string | null;
  recovery_codes_remaining: number;
  is_you: boolean;
}

export const platformMfaApi = {
  status: () => api.get<PlatformMfaStatus>("/platform/me/mfa"),
  /** Confirm a sensitive action with a fresh code; the session continues with a new access token. */
  async stepUp(code: string): Promise<TokenResponse> {
    const out = await api.post<TokenResponse>("/platform/me/mfa/step-up", { code }, { noRetry: true });
    session.setToken(out.access_token);
    return out;
  },
  regenerate: (password: string, code: string) =>
    api.post<{ recovery_codes: string[] }>("/platform/me/mfa/recovery-codes", { password, code }, { noRetry: true }),
  replaceStart: (password: string, code: string) =>
    api.post<MfaSetup>("/platform/me/mfa/replace", { password, code }, { noRetry: true }),
  replaceConfirm: (code: string) =>
    api.post<{ recovery_codes: string[] }>("/platform/me/mfa/replace/confirm", { code }, { noRetry: true }),
  members: () => api.get<PlatformMfaMember[]>("/platform/security/mfa"),
  reset: (membershipId: string, reason: string) =>
    api.post<void>(`/platform/security/mfa/${membershipId}/reset`, { reason }),
};

// --- Encryption keys and rotation (Phase 20, batch 1, module 2) ------------------------------------

export interface EncryptionKeyInfo {
  key_id: string;
  /** A short prefix of an HMAC of the key: identifies it, never reveals it. */
  fingerprint: string;
  algorithm: string;
  status: "active" | "decrypt_only" | "retired";
  configured: boolean;
  values: number;
  first_seen_at: string | null;
  activated_at: string | null;
  retired_at: string | null;
}

export interface RotationRun {
  id: string;
  kind: "rotate" | "rollback";
  target_key_id: string;
  status: "running" | "completed" | "completed_with_failures" | "cancelled" | "failed";
  rollback_of: string | null;
  reason: string;
  current_location: string | null;
  locations_done: number;
  locations_total: number;
  scanned: number;
  reencrypted: number;
  already_current: number;
  conflicts: number;
  failed: number;
  error: string | null;
  created_at: string | null;
  heartbeat_at: string | null;
  finished_at: string | null;
}

export interface RotationFailure {
  location: string;
  row_ref: string;
  tenant_id: string | null;
  key_id: string | null;
  reason: string;
  created_at: string | null;
}

export interface EncryptionOverview {
  active_key_id: string;
  provider: string;
  problems: string[];
  keys: EncryptionKeyInfo[];
  unrecognised_values: number;
  missing_files: number;
  locations: { location: string; by_key: Record<string, number> }[];
  runs: RotationRun[];
}

export const encryptionApi = {
  overview: () => api.get<EncryptionOverview>("/platform/security/encryption"),
  verify: () => api.post<Record<string, Record<string, number>>>("/platform/security/encryption/verify"),
  start: (reason: string) => api.post<RotationRun>("/platform/security/encryption/rotations", { reason }),
  run: (id: string) => api.get<RotationRun & { failures: RotationFailure[] }>(`/platform/security/encryption/rotations/${id}`),
  cancel: (id: string) => api.post<RotationRun>(`/platform/security/encryption/rotations/${id}/cancel`),
  rollback: (id: string, reason: string) =>
    api.post<RotationRun>(`/platform/security/encryption/rotations/${id}/rollback`, { reason }),
  retire: (keyId: string, reason: string) =>
    api.post<void>(`/platform/security/encryption/keys/${encodeURIComponent(keyId)}/retire`, { reason }),
};
