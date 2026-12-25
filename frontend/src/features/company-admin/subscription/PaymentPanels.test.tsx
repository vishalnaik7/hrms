import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { PayDialog } from "@/features/company-admin/subscription/PaymentPanels";
import { routeFetch } from "@/test/routes";
import { jsonResponse, renderWithProviders } from "@/test/utils";
import type { CheckoutOptions } from "@/types/api";

const fetchMock = vi.fn<typeof fetch>();
const opened: Record<string, unknown>[] = [];
let behaviour: "success" | "dismiss" = "success";

class FakeRazorpay {
  private handlers: Record<string, (r: unknown) => void> = {};
  constructor(private options: Record<string, unknown>) {
    opened.push(options);
  }
  on(event: string, handler: (r: unknown) => void) {
    this.handlers[event] = handler;
  }
  open() {
    if (behaviour === "success") {
      (this.options.handler as (r: unknown) => void)({ razorpay_order_id: "order_1", razorpay_payment_id: "pay_1", razorpay_signature: "s".repeat(64) });
    } else {
      this.handlers["payment.failed"]?.({ error: { description: "Card declined" } });
      (this.options.modal as { ondismiss: () => void }).ondismiss();
    }
  }
}

beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
  window.Razorpay = FakeRazorpay as unknown as Window["Razorpay"];
});
afterEach(() => {
  fetchMock.mockReset();
  vi.unstubAllGlobals();
  opened.length = 0;
  behaviour = "success";
  delete window.Razorpay;
});

const options: CheckoutOptions = {
  provider: "razorpay",
  key_id: "rzp_test_public",
  order_id: "order_1",
  amount_minor: 118000,
  currency: "INR",
  name: "ConnectHiveCRM",
  description: "Foundation",
  invoice_id: "i1",
  invoice_number: "INV-2026-000123",
  payment_id: "p1",
  prefill_email: "admin@example.com",
  plan_name: "Foundation (Acme)",
  period_start: "2026-11-01T00:00:00Z",
  period_end: "2026-12-01T00:00:00Z",
  subtotal_minor: 100000,
  tax_minor: 18000,
  total_minor: 118000,
};

describe("PayDialog", () => {
  it("shows the server-computed breakdown, opens Checkout with public values and verifies on the server", async () => {
    let verified: unknown = null;
    routeFetch(fetchMock, {
      "POST /api/v1/company/billing/checkout/verify": (init) => (
        (verified = JSON.parse(String(init?.body))),
        jsonResponse({ status: "succeeded", message: "Payment received. Your plan is active.", subscription: {} })
      ),
    });
    renderWithProviders(<PayDialog options={options} onClose={() => undefined} />);
    expect(screen.getByText("Foundation (Acme)")).toBeInTheDocument();
    expect(screen.getByText("Total payable")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /^Pay / }));
    expect(await screen.findByText("Payment received. Your plan is active.")).toBeInTheDocument();
    expect(opened[0]).toMatchObject({ key: "rzp_test_public", order_id: "order_1", amount: 118000, currency: "INR" });
    expect(JSON.stringify(opened[0])).not.toMatch(/secret/i);
    expect(verified).toEqual({ razorpay_order_id: "order_1", razorpay_payment_id: "pay_1", razorpay_signature: "s".repeat(64) });
  });

  it("reports a failed checkout without verifying anything and offers a retry", async () => {
    behaviour = "dismiss";
    let reported: unknown = null;
    let verifyCalled = false;
    routeFetch(fetchMock, {
      "POST /api/v1/company/billing/payments/p1/checkout-failure": (init) => ((reported = JSON.parse(String(init?.body))), new Response(null, { status: 204 })),
      "POST /api/v1/company/billing/checkout/verify": () => ((verifyCalled = true), jsonResponse({})),
    });
    renderWithProviders(<PayDialog options={options} onClose={() => undefined} />);
    await userEvent.click(screen.getByRole("button", { name: /^Pay / }));
    expect(await screen.findByText(/Card declined\. No money was taken/)).toBeInTheDocument();
    await waitFor(() => expect(reported).toEqual({ reason: "failed", description: "Card declined" }));
    expect(verifyCalled).toBe(false);
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });
});
