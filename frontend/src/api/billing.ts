import { api, downloadFile } from "@/api/client";
import type {
  BillingOverview,
  ChangePreview,
  ChangeResult,
  CheckoutOptions,
  Entitlement,
  FeatureMatrixRow,
  Invoice,
  Page,
  PlanCreate,
  PlanDetail,
  PlanFeatureInput,
  PlanSummary,
  PlanUpdate,
  PublicPlan,
  Refund,
  Subscription,
  SubscriptionDetail,
  TaxProfile,
  TaxRate,
  TenantPayment,
  VerifyResult,
  TenantSubscriptionRow,
  UsageLine,
} from "@/types/api";

/** A fresh key per user action, so a retried request is not applied twice by the API. */
export function idempotencyKey(): string {
  return crypto.randomUUID();
}

const withKey = (key: string) => ({ headers: { "Idempotency-Key": key } });

export const plansApi = {
  /** Public catalogue (no sign-in needed). */
  catalog: () => api.get<PublicPlan[]>("/plans"),
};

export const subscriptionApi = {
  get: () => api.get<Subscription>("/company/subscription"),
  usage: () => api.get<UsageLine[]>("/company/subscription/usage"),
  invoicePdf: (inv: Invoice) => downloadFile(`/company/subscription/invoices/${inv.id}/pdf`, `${inv.number}.pdf`),
  taxProfile: () => api.get<TaxProfile | null>("/company/billing/tax-profile"),
  saveTaxProfile: (body: Omit<TaxProfile, "updated_at">) => api.put<TaxProfile>("/company/billing/tax-profile", body),
  invoices: (page: number, page_size = 10) =>
    api.get<Page<Invoice>>("/company/subscription/invoices", { page, page_size }),
  preview: (plan_code: string) => api.get<ChangePreview>("/company/subscription/preview", { plan_code }),
  changePlan: (plan_code: string, acknowledge_over_limit: boolean, key: string) =>
    api.post<ChangeResult>("/company/subscription/change-plan", { plan_code, acknowledge_over_limit }, withKey(key)),
  checkout: (plan_code: string, key: string) =>
    api.post<ChangeResult>("/company/subscription/checkout", { plan_code }, withKey(key)),
  // Razorpay Checkout (Phase 12): the backend verifies; the browser's report activates nothing.
  verify: (r: { razorpay_order_id: string; razorpay_payment_id: string; razorpay_signature: string }) =>
    api.post<VerifyResult>("/company/billing/checkout/verify", r),
  retryPayment: (paymentId: string) => api.post<CheckoutOptions>(`/company/billing/payments/${paymentId}/retry`),
  payInvoice: (invoiceId: string) => api.post<CheckoutOptions>(`/company/billing/invoices/${invoiceId}/pay`),
  checkoutFailure: (paymentId: string, reason: "cancelled" | "failed", description?: string) =>
    api.post<void>(`/company/billing/payments/${paymentId}/checkout-failure`, { reason, description }),
  payments: (page: number) => api.get<Page<TenantPayment>>("/company/billing/payments", { page, page_size: 10 }),
  cancel: (at_period_end: boolean, reason: string | null, key: string) =>
    api.post<ChangeResult>("/company/subscription/cancel", { at_period_end, reason }, withKey(key)),
  resume: (key: string) => api.post<ChangeResult>("/company/subscription/resume", undefined, withKey(key)),
  simulatedCheckout: (reference: string) =>
    api.get<{ reference: string; amount_minor: number; currency: string; status: string; simulated: boolean }>(
      `/company/subscription/simulated-checkout/${reference}`,
    ),
  completeSimulatedCheckout: (reference: string, outcome: "succeeded" | "failed") =>
    api.post<{ simulated: boolean; webhook_status: number; status?: string }>(
      `/company/subscription/simulated-checkout/${reference}`,
      { outcome },
    ),
};

export const entitlementsApi = {
  list: () => api.get<Entitlement[]>("/company/entitlements"),
};

export const platformBillingApi = {
  overview: () => api.get<BillingOverview>("/platform/billing/overview"),
  plans: (status?: string) => api.get<PlanSummary[]>("/platform/plans", { status }),
  plan: (id: string) => api.get<PlanDetail>(`/platform/plans/${id}`),
  createPlan: (body: PlanCreate) => api.post<PlanDetail>("/platform/plans", body),
  updatePlan: (id: string, body: PlanUpdate) => api.patch<PlanDetail>(`/platform/plans/${id}`, body),
  publishPlan: (id: string) => api.post<PlanDetail>(`/platform/plans/${id}/publish`),
  archivePlan: (id: string) => api.post<PlanDetail>(`/platform/plans/${id}/archive`),
  setVersionFeatures: (versionId: string, features: PlanFeatureInput[]) =>
    api.patch<PlanDetail>(`/platform/plan-versions/${versionId}/features`, { features }),
  features: () => api.get<FeatureMatrixRow[]>("/platform/features"),
  subscriptions: (query: { q?: string; status?: string; plan_code?: string; page?: number; page_size?: number }, signal?: AbortSignal) =>
    api.get<Page<TenantSubscriptionRow>>("/platform/subscriptions", { ...query }, signal),
  subscription: (id: string) => api.get<SubscriptionDetail>(`/platform/subscriptions/${id}`),
  subscriptionInvoices: (id: string, page = 1) =>
    api.get<Page<Invoice>>(`/platform/subscriptions/${id}/invoices`, { page, page_size: 10 }),
  changePlan: (
    id: string,
    body: { plan_version_id: string; effective: "now" | "period_end"; reason: string; billing_mode?: "manual" | "provider"; acknowledge_over_limit?: boolean },
    key: string,
  ) => api.post<Subscription>(`/platform/subscriptions/${id}/change-plan`, body, withKey(key)),
  action: (id: string, action: "cancel" | "reactivate" | "suspend" | "unsuspend", body: { reason: string; at_period_end?: boolean }, key: string) =>
    api.post<Subscription>(`/platform/subscriptions/${id}/${action}`, body, withKey(key)),
  extendTrial: (id: string, days: number, reason: string, key: string) =>
    api.post<Subscription>(`/platform/subscriptions/${id}/extend-trial`, { days, reason }, withKey(key)),
  note: (id: string, note: string) => api.post<SubscriptionDetail>(`/platform/subscriptions/${id}/notes`, { note }),
  addOverride: (
    id: string,
    body: { feature_key?: string; enabled?: boolean; limit_key?: string; limit_value?: number | null; reason: string; expires_at?: string | null },
  ) => api.post<SubscriptionDetail>(`/platform/subscriptions/${id}/overrides`, body),
  invoicePdf: (inv: Invoice) => downloadFile(`/platform/invoices/${inv.id}/pdf`, `${inv.number}.pdf`),
  refunds: (paymentId: string) => api.get<Refund[]>(`/platform/payments/${paymentId}/refunds`),
  refund: (paymentId: string, body: { amount_minor: number; reason: string; confirm: true }, key: string) =>
    api.post<Refund>(`/platform/payments/${paymentId}/refunds`, body, withKey(key)),
  taxRates: () => api.get<TaxRate[]>("/platform/tax-rates"),
  addTaxRate: (body: Omit<TaxRate, "id" | "created_at">) => api.post<TaxRate>("/platform/tax-rates", body),
  endTaxRate: (id: string, effective_to: string) => api.post<TaxRate>(`/platform/tax-rates/${id}/end`, { effective_to }),
  revokeOverride: (id: string, overrideId: string, reason: string) =>
    api.post<SubscriptionDetail>(`/platform/subscriptions/${id}/overrides/${overrideId}/revoke`, { reason }),
};
