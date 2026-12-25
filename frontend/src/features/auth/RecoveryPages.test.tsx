import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ForgotPasswordPage, ResetPasswordPage, VerifyEmailPage } from "@/features/auth/RecoveryPages";
import { apiError, jsonResponse, renderWithProviders } from "@/test/utils";

const fetchMock = vi.fn<typeof fetch>();
beforeEach(() => vi.stubGlobal("fetch", fetchMock));
afterEach(() => {
  fetchMock.mockReset();
  vi.unstubAllGlobals();
});

const GENERIC = "If an account exists for that address, we have sent a link to reset the password.";

describe("ForgotPasswordPage", () => {
  it("validates and then shows the server's generic message", async () => {
    renderWithProviders(<ForgotPasswordPage />, { path: "/forgot-password" });
    await userEvent.click(screen.getByRole("button", { name: "Send reset link" }));
    expect(await screen.findByText("Enter your email")).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();

    fetchMock.mockResolvedValueOnce(jsonResponse({ message: GENERIC }, 202));
    await userEvent.type(screen.getByLabelText("Email"), "someone@example.com");
    await userEvent.click(screen.getByRole("button", { name: "Send reset link" }));
    expect(await screen.findByText(GENERIC)).toBeInTheDocument();
  });
});

describe("ResetPasswordPage", () => {
  it("explains a missing token", () => {
    renderWithProviders(<ResetPasswordPage />, { path: "/reset-password" });
    expect(screen.getByText(/link is incomplete/)).toBeInTheDocument();
  });

  it("requires a strong, matching password and submits the token", async () => {
    renderWithProviders(<ResetPasswordPage />, { path: "/reset-password", url: "/reset-password?token=abc123abc123abc123abc123" });
    await userEvent.type(screen.getByLabelText("New password"), "short");
    await userEvent.click(screen.getByRole("button", { name: "Set new password" }));
    expect(await screen.findByText("Use at least 10 characters")).toBeInTheDocument();

    await userEvent.clear(screen.getByLabelText("New password"));
    await userEvent.type(screen.getByLabelText("New password"), "Brand-new-Passw0rd");
    await userEvent.type(screen.getByLabelText("Confirm new password"), "Brand-new-Passw0rd");
    fetchMock.mockResolvedValueOnce(jsonResponse({ message: "Your password has been reset. You can now sign in." }));
    await userEvent.click(screen.getByRole("button", { name: "Set new password" }));
    expect(await screen.findByText(/password has been reset/)).toBeInTheDocument();
    expect(JSON.parse(String(fetchMock.mock.calls[0]![1]?.body))).toEqual({
      token: "abc123abc123abc123abc123",
      new_password: "Brand-new-Passw0rd",
    });
  });

  it("offers a new link when the token is expired", async () => {
    renderWithProviders(<ResetPasswordPage />, { path: "/reset-password", url: "/reset-password?token=abc123abc123abc123abc123" });
    await userEvent.type(screen.getByLabelText("New password"), "Brand-new-Passw0rd");
    await userEvent.type(screen.getByLabelText("Confirm new password"), "Brand-new-Passw0rd");
    fetchMock.mockResolvedValueOnce(apiError(422, "validation_failed", "This reset link is invalid or has expired. Request a new one."));
    await userEvent.click(screen.getByRole("button", { name: "Set new password" }));
    expect(await screen.findByRole("link", { name: "Request a new link" })).toHaveAttribute("href", "/forgot-password");
  });
});

describe("VerifyEmailPage", () => {
  it("verifies the token exactly once", async () => {
    fetchMock.mockResolvedValue(jsonResponse({ message: "Your e-mail address is verified. You can now sign in." }));
    renderWithProviders(<VerifyEmailPage />, { path: "/verify-email", url: "/verify-email?token=tok123tok123tok123tok123" });
    expect(await screen.findByText(/address is verified/)).toBeInTheDocument();
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
  });

  it("offers to resend when the link is invalid", async () => {
    fetchMock.mockResolvedValueOnce(apiError(422, "validation_failed", "This verification link is invalid or has expired."));
    renderWithProviders(<VerifyEmailPage />, { path: "/verify-email", url: "/verify-email?token=tok123tok123tok123tok123" });
    expect(await screen.findByText(/invalid or has expired/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send new link" })).toBeInTheDocument();
  });
});
