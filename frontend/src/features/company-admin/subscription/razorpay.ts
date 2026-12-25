/**
 * Razorpay Checkout (Phase 12). The browser receives only the public key id and an order id that
 * the backend created for a server-computed amount. Whatever Checkout reports back is sent to the
 * backend for verification; nothing here activates a plan.
 */
import type { CheckoutOptions } from "@/types/api";

export const CHECKOUT_SCRIPT = "https://checkout.razorpay.com/v1/checkout.js";

export interface RazorpaySuccess {
  razorpay_order_id: string;
  razorpay_payment_id: string;
  razorpay_signature: string;
}

export type CheckoutOutcome =
  | { kind: "success"; response: RazorpaySuccess }
  | { kind: "failed"; description: string }
  | { kind: "cancelled" };

interface RazorpayInstance {
  open: () => void;
  on: (event: "payment.failed", handler: (r: { error?: { description?: string } }) => void) => void;
}

declare global {
  interface Window {
    Razorpay?: new (options: Record<string, unknown>) => RazorpayInstance;
  }
}

let loading: Promise<void> | null = null;

export function loadCheckoutScript(): Promise<void> {
  if (window.Razorpay) return Promise.resolve();
  loading ??= new Promise<void>((resolve, reject) => {
    const script = Object.assign(document.createElement("script"), { src: CHECKOUT_SCRIPT, async: true });
    script.onload = () => resolve();
    script.onerror = () => {
      loading = null;
      reject(new Error("Razorpay Checkout could not be loaded. Check your connection and try again."));
    };
    document.head.appendChild(script);
  });
  return loading;
}

/** Open Checkout for a backend-created order and resolve with what the customer did. */
export async function openCheckout(o: CheckoutOptions): Promise<CheckoutOutcome> {
  await loadCheckoutScript();
  const Razorpay = window.Razorpay;
  if (!Razorpay) throw new Error("Razorpay Checkout is not available.");
  return new Promise<CheckoutOutcome>((resolve) => {
    let settled = false;
    // A failed attempt keeps the modal open so the customer can try another method; if they then
    // close it, the last failure is reported instead of a plain cancellation.
    let lastFailure: string | null = null;
    const done = (outcome: CheckoutOutcome) => {
      if (!settled) {
        settled = true;
        resolve(outcome);
      }
    };
    const rzp = new Razorpay({
      key: o.key_id,
      order_id: o.order_id,
      amount: o.amount_minor,
      currency: o.currency,
      name: o.name,
      description: o.description,
      prefill: o.prefill_email ? { email: o.prefill_email } : undefined,
      theme: { color: "#FF7900" },
      handler: (response: RazorpaySuccess) => done({ kind: "success", response }),
      modal: { ondismiss: () => done(lastFailure ? { kind: "failed", description: lastFailure } : { kind: "cancelled" }) },
    });
    rzp.on("payment.failed", (r) => {
      lastFailure = r.error?.description ?? "The payment failed";
    });
    rzp.open();
  });
}
