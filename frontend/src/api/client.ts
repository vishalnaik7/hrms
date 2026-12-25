import type { ApiErrorBody, ApiErrorDetail, TokenResponse } from "@/types/api";

const BASE_URL = import.meta.env.VITE_API_BASE_URL ?? "/api/v1";

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  /** Field-level problems (always a list; empty when the server sent none or another shape). */
  readonly details: ApiErrorDetail[];
  /** The server's ``details`` as sent (some errors carry an object, e.g. counts or limits). */
  readonly rawDetails: unknown;
  readonly requestId: string | null;

  constructor(status: number, code: string, message: string, details: unknown = [], requestId: string | null = null) {
    super(message);
    this.status = status;
    this.code = code;
    this.details = Array.isArray(details) ? (details as ApiErrorDetail[]) : [];
    this.rawDetails = details;
    this.requestId = requestId;
  }

  fieldErrors(): Record<string, string> {
    return Object.fromEntries(this.details.filter((d) => d.field).map((d) => [d.field!, d.message ?? "Invalid value"]));
  }
}

// The access token lives only in memory; the refresh token is an HttpOnly cookie.
let accessToken: string | null = null;
let onSessionExpired: (() => void) | null = null;
let refreshInFlight: Promise<TokenResponse | null> | null = null;
// Phase 20: the platform console asks for a fresh second factor before sensitive actions. The
// handler (a code dialog) resolves true once the session was stepped up, false if cancelled.
let stepUpHandler: (() => Promise<boolean>) | null = null;
export const STEP_UP_REQUIRED = "mfa_step_up_required";

export const session = {
  setToken(token: string | null) {
    accessToken = token;
  },
  getToken() {
    return accessToken;
  },
  onExpired(handler: () => void) {
    onSessionExpired = handler;
  },
  /** Register (or clear, with null) the step-up prompt. Returns a function that unregisters it. */
  onStepUp(handler: (() => Promise<boolean>) | null) {
    stepUpHandler = handler;
    return () => {
      if (stepUpHandler === handler) stepUpHandler = null;
    };
  },
};

type Query = Record<string, string | number | boolean | undefined | null>;

interface RequestOptions {
  method?: "GET" | "POST" | "PATCH" | "PUT" | "DELETE";
  body?: unknown;
  /** Multipart body (file uploads); sent as-is so the browser sets the boundary. */
  form?: FormData;
  query?: Query;
  signal?: AbortSignal;
  /** Skip the automatic refresh-and-retry on 401 (used by the auth endpoints themselves). */
  noRetry?: boolean;
  /** Extra request headers, e.g. Idempotency-Key. */
  headers?: Record<string, string>;
  /** Return the body as a Blob (file downloads). */
  raw?: boolean;
}

function buildUrl(path: string, query?: Query): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query ?? {})) {
    if (value !== undefined && value !== null && value !== "") params.set(key, String(value));
  }
  const qs = params.toString();
  return `${BASE_URL}${path}${qs ? `?${qs}` : ""}`;
}

async function toApiError(response: Response): Promise<ApiError> {
  try {
    const body = (await response.json()) as ApiErrorBody;
    const e = body.error;
    return new ApiError(response.status, e.code, e.message, e.details ?? [], e.request_id);
  } catch {
    return new ApiError(response.status, "http_error", response.statusText || "Request failed");
  }
}

/** Exchange the refresh cookie for a new access token. Concurrent callers share one request. */
export function refreshSession(): Promise<TokenResponse | null> {
  refreshInFlight ??= fetch(`${BASE_URL}/auth/refresh`, {
    method: "POST",
    credentials: "same-origin",
    headers: { "X-Requested-With": "XMLHttpRequest" },
  })
    .then(async (r) => {
      if (!r.ok) return null;
      const data = (await r.json()) as TokenResponse;
      accessToken = data.access_token;
      return data;
    })
    .catch(() => null)
    .finally(() => {
      refreshInFlight = null;
    });
  return refreshInFlight;
}

export async function apiRequest<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const send = () => {
    const headers: Record<string, string> = { "X-Requested-With": "XMLHttpRequest", ...options.headers };
    if (accessToken) headers.Authorization = `Bearer ${accessToken}`;
    if (options.body !== undefined) headers["Content-Type"] = "application/json";
    return fetch(buildUrl(path, options.query), {
      method: options.method ?? "GET",
      headers,
      body: options.form ?? (options.body !== undefined ? JSON.stringify(options.body) : undefined),
      credentials: "same-origin",
      signal: options.signal,
    });
  };

  let response = await send();
  if (response.status === 401 && !options.noRetry) {
    const refreshed = await refreshSession();
    if (refreshed) {
      response = await send();
    } else {
      accessToken = null;
      onSessionExpired?.();
    }
  }
  if (response.status === 403 && stepUpHandler && !options.noRetry) {
    const error = await toApiError(response.clone());
    if (error.code === STEP_UP_REQUIRED) {
      // One retry after a successful step-up; a cancelled prompt surfaces the original error.
      if (!(await stepUpHandler())) throw error;
      response = await send();
    }
  }
  if (!response.ok) throw await toApiError(response);
  if (response.status === 204) return undefined as T;
  if (options.raw) return (await response.blob()) as T;
  return (await response.json()) as T;
}

export const api = {
  get: <T>(path: string, query?: Query, signal?: AbortSignal) => apiRequest<T>(path, { query, signal }),
  post: <T>(path: string, body?: unknown, opts: Pick<RequestOptions, "noRetry" | "headers"> = {}) =>
    apiRequest<T>(path, { method: "POST", body, ...opts }),
  patch: <T>(path: string, body: unknown) => apiRequest<T>(path, { method: "PATCH", body }),
  put: <T>(path: string, body: unknown) => apiRequest<T>(path, { method: "PUT", body }),
  upload: <T>(path: string, file: File, field = "file") => {
    const form = new FormData();
    form.append(field, file);
    return apiRequest<T>(path, { method: "POST", form });
  },
  delete: <T = void>(path: string) => apiRequest<T>(path, { method: "DELETE" }),
};

/** Download a protected file (e.g. a CSV report) with the session token and save it. */
export async function downloadFile(path: string, filename: string): Promise<void> {
  const blob = await apiRequest<Blob>(path, { raw: true });
  const url = URL.createObjectURL(blob);
  const a = Object.assign(document.createElement("a"), { href: url, download: filename });
  a.click();
  URL.revokeObjectURL(url);
}
