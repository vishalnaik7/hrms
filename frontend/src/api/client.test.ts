import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api, ApiError, session } from "@/api/client";
import { apiError, jsonResponse } from "@/test/utils";

const fetchMock = vi.fn<typeof fetch>();

beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
  session.setToken("old-token");
});

afterEach(() => {
  fetchMock.mockReset();
  vi.unstubAllGlobals();
});

const authHeader = (call: number) => (fetchMock.mock.calls[call]![1]!.headers as Record<string, string>).Authorization;

describe("api client", () => {
  it("sends the bearer token and parses JSON", async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse({ ok: true }));
    await expect(api.get("/thing", { q: "x", empty: "" })).resolves.toEqual({ ok: true });
    expect(fetchMock.mock.calls[0]![0]).toBe("/api/v1/thing?q=x");
    expect(authHeader(0)).toBe("Bearer old-token");
  });

  it("refreshes once on 401 and retries with the new token", async () => {
    fetchMock
      .mockResolvedValueOnce(apiError(401, "unauthenticated", "Invalid or expired token"))
      .mockResolvedValueOnce(jsonResponse({ access_token: "new-token", user: {} }))
      .mockResolvedValueOnce(jsonResponse({ ok: true }));

    await expect(api.get("/thing")).resolves.toEqual({ ok: true });
    expect(fetchMock.mock.calls[1]![0]).toBe("/api/v1/auth/refresh");
    expect(authHeader(2)).toBe("Bearer new-token");
  });

  it("shares a single refresh between concurrent 401s", async () => {
    fetchMock.mockImplementation(async (url) => {
      if (String(url).endsWith("/auth/refresh")) return jsonResponse({ access_token: "new-token", user: {} });
      return session.getToken() === "new-token" ? jsonResponse({ ok: true }) : apiError(401, "unauthenticated", "expired");
    });
    await Promise.all([api.get("/a"), api.get("/b"), api.get("/c")]);
    const refreshCalls = fetchMock.mock.calls.filter(([url]) => String(url).endsWith("/auth/refresh"));
    expect(refreshCalls).toHaveLength(1);
  });

  it("signals session expiry when the refresh fails", async () => {
    const expired = vi.fn();
    session.onExpired(expired);
    fetchMock
      .mockResolvedValueOnce(apiError(401, "unauthenticated", "expired"))
      .mockResolvedValueOnce(apiError(401, "unauthenticated", "Session expired"));
    await expect(api.get("/thing")).rejects.toBeInstanceOf(ApiError);
    expect(expired).toHaveBeenCalledOnce();
    expect(session.getToken()).toBeNull();
  });

  it("exposes field errors from the server", async () => {
    fetchMock.mockResolvedValueOnce(
      apiError(409, "conflict", "Employee already exists", [{ field: "work_email", message: "Work email already in use" }]),
    );
    const error = await api.post("/employees", {}).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).status).toBe(409);
    expect((error as ApiError).fieldErrors()).toEqual({ work_email: "Work email already in use" });
  });
});

describe("ApiError details", () => {
  it("keeps object-shaped details raw and field errors as a list", async () => {
    const { ApiError } = await import("@/api/client");
    const { errorMessage } = await import("@/features/admin/components");
    const e = new ApiError(409, "department_in_use", "Move them before deactivating it.", { employees: 4, teams: 0 });
    expect(e.details).toEqual([]);
    expect(e.rawDetails).toEqual({ employees: 4, teams: 0 });
    expect(errorMessage(e, "fallback")).toBe("Move them before deactivating it.");
  });
});
