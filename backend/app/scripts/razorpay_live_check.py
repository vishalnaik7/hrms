"""Razorpay TEST-mode connectivity check (Phase 13). Run by an authorized developer after putting
rotated test keys in the git-ignored .env:

    docker compose exec backend python -m app.scripts.razorpay_live_check

What it does, against Razorpay's real test API:
1. refuses to run unless BILLING_PROVIDER=razorpay, RAZORPAY_MODE=test and the key id is rzp_test_…;
2. creates a ₹1.00 test order through the same adapter the app uses;
3. reads the order back and checks amount, currency, receipt and status;
4. prints only non-secret facts (order id, amount, status, a hash of the key id).

It never prints, logs or stores the key secret or the webhook secret. A test-mode order moves no
money; unpaid orders simply stay "created".
"""

import hashlib
import sys
import uuid

from app.billing.providers.razorpay import RazorpayError, RazorpayProvider
from app.core.config import get_settings


def main() -> int:
    s = get_settings()
    if s.billing_provider != "razorpay" or s.razorpay_mode != "test" or not s.razorpay_key_id.startswith("rzp_test_"):
        print("Not configured for Razorpay TEST mode (BILLING_PROVIDER=razorpay, RAZORPAY_MODE=test, rzp_test_ key).")
        return 2
    print(f"key id fingerprint: sha256:{hashlib.sha256(s.razorpay_key_id.encode()).hexdigest()[:12]} (test mode)")
    provider = RazorpayProvider()
    receipt = f"livecheck-{uuid.uuid4().hex[:20]}"
    try:
        session = provider.create_checkout_session(
            payment_reference=receipt, amount_minor=100, currency="INR", description="Live check", return_host=""
        )
        order = provider._call("GET", f"/orders/{session.order_id}")
    except RazorpayError as exc:
        print(f"FAILED: {exc.message}")
        return 1
    checks = {
        "order id returned": bool(session.order_id and session.order_id.startswith("order_")),
        "amount 100 paise": order.get("amount") == 100,
        "currency INR": order.get("currency") == "INR",
        "receipt is ours": order.get("receipt") == receipt,
        "status created": order.get("status") == "created",
    }
    print(f"order: {session.order_id}  amount: {order.get('amount')}  currency: {order.get('currency')}")
    print(f"status: {order.get('status')}")
    for name, ok in checks.items():
        print(f"  [{'ok' if ok else 'FAIL'}] {name}")
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
