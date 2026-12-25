import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api, ApiError, session } from "@/api/client";
import { EncryptionCard, PlatformMfaAccountCard, PlatformMfaAdminCard } from "@/features/platform-owner/SecurityPages";
import { StepUpPrompt } from "@/features/platform-owner/StepUpPrompt";
import { routeFetch } from "@/test/routes";
import { apiError, jsonResponse, renderWithProviders } from "@/test/utils";

const fetchMock = vi.fn<typeof fetch>();
beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
  session.setToken("t1");
});
afterEach(() => {
  fetchMock.mockReset();
  vi.unstubAllGlobals();
  session.onStepUp(null);
});

const body = (init?: RequestInit) => JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
const bearer = (init?: RequestInit) => (init?.headers as Record<string, string>).Authorization;
const tokens = (access: string) => jsonResponse({ access_token: access, token_type: "bearer", expires_in: 900, user: {} });
const stepUpError = () => apiError(403, "mfa_step_up_required", "Enter a code from your authenticator app to confirm this action.");

describe("step-up in the API client", () => {
  it("asks the registered prompt and retries once with the new token", async () => {
    const seen: string[] = [];
    routeFetch(fetchMock, {
      "PUT /api/v1/platform/flags/x": (init) => {
        seen.push(bearer(init)!);
        return bearer(init) === "Bearer t2" ? jsonResponse([]) : stepUpError();
      },
    });
    const prompt = vi.fn(async () => {
      session.setToken("t2");
      return true;
    });
    session.onStepUp(prompt);
    await expect(api.put("/platform/flags/x", { enabled: true })).resolves.toEqual([]);
    expect(prompt).toHaveBeenCalledOnce();
    expect(seen).toEqual(["Bearer t1", "Bearer t2"]);
  });

  it("surfaces the original error when the prompt is cancelled", async () => {
    routeFetch(fetchMock, { "PUT /api/v1/platform/flags/x": () => stepUpError() });
    session.onStepUp(async () => false);
    const err = await api.put("/platform/flags/x", {}).catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect((err as ApiError).code).toBe("mfa_step_up_required");
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("leaves other 403 errors alone", async () => {
    routeFetch(fetchMock, { "GET /api/v1/x": () => apiError(403, "forbidden", "No") });
    const prompt = vi.fn(async () => true);
    session.onStepUp(prompt);
    await expect(api.get("/x")).rejects.toBeInstanceOf(ApiError);
    expect(prompt).not.toHaveBeenCalled();
  });

  it("retries only once if the retried request still needs a step-up", async () => {
    routeFetch(fetchMock, { "PUT /api/v1/platform/flags/x": () => stepUpError() });
    const prompt = vi.fn(async () => true);
    session.onStepUp(prompt);
    await expect(api.put("/platform/flags/x", {})).rejects.toBeInstanceOf(ApiError);
    expect(prompt).toHaveBeenCalledOnce();
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});

describe("StepUpPrompt", () => {
  it("collects a code, steps up, and lets the waiting request continue", async () => {
    const calls: string[] = [];
    routeFetch(fetchMock, {
      "POST /api/v1/platform/me/mfa/step-up": (init) => {
        calls.push(String(body(init).code));
        return body(init).code === "123456" ? tokens("t2") : apiError(422, "validation_error", "The code is not valid.");
      },
      "PATCH /api/v1/platform/tenants/c1/status": (init) => (bearer(init) === "Bearer t2" ? jsonResponse({ ok: true }) : stepUpError()),
    });
    renderWithProviders(<StepUpPrompt />);
    const pending = api.patch("/platform/tenants/c1/status", { status: "inactive", reason: "Test" });

    const input = await screen.findByLabelText("Code");
    const confirm = screen.getByRole("button", { name: "Confirm" });
    expect(confirm).toBeDisabled();
    await userEvent.type(input, "000000");
    await userEvent.click(confirm);
    expect(await screen.findByText(/The code is not valid/)).toBeInTheDocument();
    await userEvent.clear(input);
    await userEvent.type(input, "123456");
    await userEvent.click(confirm);

    await expect(pending).resolves.toEqual({ ok: true });
    expect(calls).toEqual(["000000", "123456"]);
    expect(session.getToken()).toBe("t2");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("cancelling rejects the waiting request", async () => {
    routeFetch(fetchMock, { "POST /api/v1/platform/security/mfa/m2/reset": () => stepUpError() });
    renderWithProviders(<StepUpPrompt />);
    const pending = api.post("/platform/security/mfa/m2/reset", { reason: "Lost phone, verified" }).catch((e: unknown) => e);
    await userEvent.click(await screen.findByRole("button", { name: "Cancel" }));
    expect(((await pending) as ApiError).code).toBe("mfa_step_up_required");
  });
});

const status = {
  enabled: true,
  enabled_at: "2026-12-14T10:00:00Z",
  recovery_codes_remaining: 2,
  required: true,
  last_verified_at: "2026-12-14T10:00:00Z",
  replacement_pending: false,
};

describe("PlatformMfaAccountCard", () => {
  it("is mandatory (no turn-off) and regenerates recovery codes with password and code", async () => {
    let sent: Record<string, unknown> = {};
    routeFetch(fetchMock, {
      "GET /api/v1/platform/me/mfa": () => jsonResponse(status),
      "POST /api/v1/platform/me/mfa/recovery-codes": (init) => ((sent = body(init)), jsonResponse({ recovery_codes: ["aaaaa-bbbbb", "ccccc-ddddd"] })),
    });
    renderWithProviders(<PlatformMfaAccountCard />);
    expect(await screen.findByText(/Few recovery codes left/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Turn off/ })).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "New recovery codes" }));
    await userEvent.type(screen.getByLabelText("Password"), "my-password");
    await userEvent.type(screen.getByLabelText("Code"), "123456");
    await userEvent.click(screen.getByRole("button", { name: "Confirm" }));
    expect(await screen.findByRole("list", { name: "Recovery codes" })).toHaveTextContent("aaaaa-bbbbb");
    expect(sent).toEqual({ password: "my-password", code: "123456" });
  });

  it("moves to a new authenticator after confirming a code from it", async () => {
    routeFetch(fetchMock, {
      "GET /api/v1/platform/me/mfa": () => jsonResponse(status),
      "POST /api/v1/platform/me/mfa/replace": () => jsonResponse({ secret: "NEWSECRETBASE32", otpauth_uri: "otpauth://totp/x", qr_svg: "<svg/>" }),
      "POST /api/v1/platform/me/mfa/replace/confirm": (init) =>
        body(init).code === "654321" ? jsonResponse({ recovery_codes: ["eeeee-fffff"] }) : apiError(422, "validation_error", "bad"),
    });
    renderWithProviders(<PlatformMfaAccountCard />);
    await userEvent.click(await screen.findByRole("button", { name: "Move to a new authenticator" }));
    await userEvent.type(screen.getByLabelText("Password"), "my-password");
    await userEvent.type(screen.getByLabelText("Code"), "123456");
    await userEvent.click(screen.getByRole("button", { name: "Confirm" }));
    expect(await screen.findByText("NEWSECRETBASE32")).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Code from the new app"), "654321");
    await userEvent.click(screen.getByRole("button", { name: "Confirm" }));
    expect(await screen.findByRole("list", { name: "Recovery codes" })).toHaveTextContent("eeeee-fffff");
  });
});

describe("PlatformMfaAdminCard", () => {
  it("resets another administrator with a reason; never yourself", async () => {
    let reset: Record<string, unknown> | null = null;
    routeFetch(fetchMock, {
      "GET /api/v1/platform/security/mfa": () =>
        jsonResponse([
          { membership_id: "m1", email: "me@platform.test", full_name: "Me", active: true, enabled: true, enabled_at: null, recovery_codes_remaining: 10, is_you: true },
          { membership_id: "m2", email: "ops@platform.test", full_name: "Ops", active: true, enabled: true, enabled_at: null, recovery_codes_remaining: 4, is_you: false },
        ]),
      "POST /api/v1/platform/security/mfa/m2/reset": (init) => ((reset = body(init)), new Response(null, { status: 204 })),
    });
    renderWithProviders(<PlatformMfaAdminCard />);
    expect(await screen.findByText("ops@platform.test")).toBeInTheDocument();
    const resetButtons = screen.getAllByRole("button", { name: "Reset" });
    expect(resetButtons).toHaveLength(1);
    await userEvent.click(resetButtons[0]!);

    const dialog = await screen.findByRole("dialog");
    const submit = screen.getAllByRole("button", { name: "Reset" }).find((b) => dialog.contains(b))!;
    await userEvent.type(screen.getByLabelText("Reason"), "short");
    expect(submit).toBeDisabled();
    await userEvent.type(screen.getByLabelText("Reason"), " phone lost, ID checked");
    await userEvent.click(submit);
    await waitFor(() => expect(reset).toEqual({ reason: "short phone lost, ID checked" }));
  });
});

const key = (key_id: string, status: string, values: number, configured = true) => ({
  key_id,
  fingerprint: "a1b2c3d4e5f6",
  algorithm: key_id === "legacy" ? "fernet" : "aes-256-gcm",
  status,
  configured,
  values,
  first_seen_at: null,
  activated_at: null,
  retired_at: null,
});
const run = (over: Record<string, unknown> = {}) => ({
  id: "r1",
  kind: "rotate",
  target_key_id: "k2",
  status: "completed",
  rollback_of: null,
  reason: "Quarterly rotation",
  current_location: null,
  locations_done: 18,
  locations_total: 18,
  scanned: 12,
  reencrypted: 9,
  already_current: 3,
  conflicts: 0,
  failed: 0,
  error: null,
  created_at: "2026-12-14T10:00:00Z",
  heartbeat_at: null,
  finished_at: "2026-12-14T10:01:00Z",
  ...over,
});
const overview = (over: Record<string, unknown> = {}) => ({
  active_key_id: "k2",
  provider: "env",
  problems: [],
  keys: [key("legacy", "decrypt_only", 4), key("k1", "decrypt_only", 0), key("k2", "active", 9)],
  unrecognised_values: 0,
  missing_files: 0,
  locations: [],
  runs: [],
  ...over,
});

describe("EncryptionCard", () => {
  it("shows keys without material, blocks retiring a key in use and starts a rotation with a reason", async () => {
    let started: Record<string, unknown> | null = null;
    routeFetch(fetchMock, {
      "GET /api/v1/platform/security/encryption": () => jsonResponse(overview()),
      "POST /api/v1/platform/security/encryption/rotations": (init) => ((started = body(init)), jsonResponse(run({ status: "running" }), 201)),
    });
    renderWithProviders(<EncryptionCard />);
    expect(await screen.findByText("k1")).toBeInTheDocument();
    const retire = screen.getAllByRole("button", { name: "Retire" });
    // legacy still protects 4 values: its Retire is disabled; k1 protects none.
    expect(retire[0]).toBeDisabled();
    expect(retire[1]).toBeEnabled();

    await userEvent.click(screen.getByRole("button", { name: "Rotate to k2" }));
    const dialog = await screen.findByRole("dialog");
    const startButton = screen.getAllByRole("button", { name: "Start" }).find((b) => dialog.contains(b))!;
    expect(startButton).toBeDisabled();
    await userEvent.type(screen.getByLabelText("Reason"), "Quarterly key rotation");
    await userEvent.click(startButton);
    await waitFor(() => expect(started).toEqual({ reason: "Quarterly key rotation" }));
  });

  it("refuses to rotate while the key registry reports a problem", async () => {
    routeFetch(fetchMock, {
      "GET /api/v1/platform/security/encryption": () =>
        jsonResponse(overview({ problems: ["Key 'k1' is configured with different key material than when it was first used."] })),
    });
    renderWithProviders(<EncryptionCard />);
    expect(await screen.findByText(/different key material/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Rotate to k2" })).toBeDisabled();
  });

  it("follows a running rotation, cancels it and offers rollback for a finished one", async () => {
    let cancelled = false;
    routeFetch(fetchMock, {
      "GET /api/v1/platform/security/encryption": () =>
        jsonResponse(overview({ active_key_id: "k1", runs: [run({ id: "r2", status: "running", kind: "rollback", target_key_id: "k1" }), run()] })),
      "POST /api/v1/platform/security/encryption/rotations/r2/cancel": () => ((cancelled = true), jsonResponse(run({ id: "r2", status: "cancelled" }))),
    });
    renderWithProviders(<EncryptionCard />);
    expect(await screen.findByText("Running")).toBeInTheDocument();
    // A rollback is offered for the finished rotation to k2 (active is k1 again), but not while another run is open.
    expect(screen.getByRole("button", { name: "Roll back to k1" })).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(cancelled).toBe(true));
  });

  it("reports integrity problems by location, never values", async () => {
    routeFetch(fetchMock, {
      "GET /api/v1/platform/security/encryption": () => jsonResponse(overview()),
      "POST /api/v1/platform/security/encryption/verify": () =>
        jsonResponse({ "bank_accounts.account_number_encrypted": { ok: 5, tampered: 1 }, "users.mfa_secret_encrypted": { ok: 2 } }),
    });
    renderWithProviders(<EncryptionCard />);
    await userEvent.click(await screen.findByRole("button", { name: "Verify integrity" }));
    expect(await screen.findByText(/bank_accounts.account_number_encrypted: 1 tampered/)).toBeInTheDocument();
    expect(screen.queryByText(/users.mfa_secret_encrypted/)).not.toBeInTheDocument();
  });
});
