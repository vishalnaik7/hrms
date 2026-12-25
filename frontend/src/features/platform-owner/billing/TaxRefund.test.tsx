import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { RefundDialog, TaxRatesPage } from "@/features/platform-owner/billing/TaxRefundPages";
import { routeFetch } from "@/test/routes";
import { jsonResponse, renderWithProviders } from "@/test/utils";
import type { Invoice } from "@/types/api";

const fetchMock = vi.fn<typeof fetch>();
beforeEach(() => vi.stubGlobal("fetch", fetchMock));
afterEach(() => {
  fetchMock.mockReset();
  vi.unstubAllGlobals();
});

const invoice: Invoice = {
  id: "inv1",
  number: "INV-2026-000010",
  status: "paid",
  purpose: "checkout",
  currency: "INR",
  subtotal_minor: 100000,
  tax_minor: 0,
  total_minor: 100000,
  amount_paid_minor: 100000,
  issued_at: "2026-10-28T08:00:00Z",
  due_at: null,
  paid_at: "2026-10-28T08:05:00Z",
  period_start: null,
  period_end: null,
  is_simulated: false,
  lines: [],
  payment_status: "succeeded",
  payment_id: "pay1",
  refunded_minor: 0,
};

describe("RefundDialog", () => {
  it("needs a reason, an amount within the balance and explicit confirmation, and reports pending", async () => {
    const user = userEvent.setup();
    let sent: { body: unknown; key: string | null } | null = null;
    routeFetch(fetchMock, {
      "GET /api/v1/platform/payments/pay1/refunds": () => jsonResponse([]),
      "POST /api/v1/platform/payments/pay1/refunds": (init) => {
        sent = { body: JSON.parse(String(init?.body)), key: new Headers(init?.headers).get("Idempotency-Key") };
        return jsonResponse({ id: "r1", payment_id: "pay1", amount_minor: 25000, currency: "INR", reason: "Duplicate charge", status: "pending", provider_refund_id: null, failure_reason: null, is_simulated: false, created_at: "2026-10-29T00:00:00Z", completed_at: null }, 201);
      },
    });
    renderWithProviders(<RefundDialog invoice={invoice} onClose={() => {}} />);
    const submit = await screen.findByRole("button", { name: "Request refund" });
    await user.type(screen.getByLabelText(/Amount/), "2000");
    await user.type(screen.getByLabelText(/Reason/), "Duplicate charge");
    await user.click(screen.getByRole("checkbox"));
    expect(submit).toBeDisabled(); // more than was paid
    await user.clear(screen.getByLabelText(/Amount/));
    await user.type(screen.getByLabelText(/Amount/), "250");
    expect(submit).toBeEnabled();
    await user.click(submit);
    expect(await screen.findByText(/waiting for the provider's confirmation/)).toBeInTheDocument();
    expect(sent).toMatchObject({ body: { amount_minor: 25000, reason: "Duplicate charge", confirm: true } });
    expect(sent!.key).toBeTruthy();
  });
});

describe("TaxRatesPage", () => {
  it("states that no rates ship and requires who validated a new rate", async () => {
    const user = userEvent.setup();
    const posted: unknown[] = [];
    routeFetch(fetchMock, {
      "GET /api/v1/platform/tax-rates": () => jsonResponse([]),
      "POST /api/v1/platform/tax-rates": (init) => (posted.push(JSON.parse(String(init?.body))), jsonResponse({}, 201)),
    });
    renderWithProviders(<TaxRatesPage />);
    expect(await screen.findByText(/No tax rates ship with ConnectHiveCRM/)).toBeInTheDocument();
    await user.type(screen.getByLabelText("Component name"), "IGST");
    await user.type(screen.getByLabelText("Rate (%)"), "12.5");
    await user.type(screen.getByLabelText("Effective from"), "2026-11-01");
    const add = screen.getByRole("button", { name: "Add component" });
    expect(add).toBeDisabled();
    await user.type(screen.getByLabelText(/Validated by/), "Fixture: validated by test CA");
    await user.click(add);
    await waitFor(() => expect(posted).toEqual([expect.objectContaining({ component: "IGST", rate_bp: 1250, country: "IN" })]));
  });
});
