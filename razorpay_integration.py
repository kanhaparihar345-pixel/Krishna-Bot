"""Small, secret-safe Razorpay QR Codes API client used by the bot and webhook."""
from __future__ import annotations

import os
import re
from typing import Any

import aiohttp

RAZORPAY_API_BASE = "https://api.razorpay.com/v1"
RAZORPAY_QR_MIN_LIFETIME_SECONDS = 15 * 60


class RazorpayError(RuntimeError):
    """Provider/API failure whose string never contains credentials or bodies."""

    def __init__(self, code: str):
        self.code = re.sub(r"[^A-Z0-9_]+", "_", str(code).upper())[:64]
        super().__init__(self.code)


def razorpay_config() -> tuple[str, str, str]:
    """Return (key id, key secret, mode); validate explicit test/live separation."""
    key_id = os.getenv("RAZORPAY_KEY_ID", "").strip()
    key_secret = os.getenv("RAZORPAY_KEY_SECRET", "").strip()
    mode = os.getenv("RAZORPAY_MODE", "test").strip().lower()
    if mode not in {"test", "live"}:
        raise RazorpayError("INVALID_MODE")
    if not key_id or not key_secret:
        raise RazorpayError("NOT_CONFIGURED")
    if not key_id.startswith(f"rzp_{mode}_"):
        raise RazorpayError("KEY_MODE_MISMATCH")
    return key_id, key_secret, mode


def razorpay_is_configured() -> bool:
    try:
        razorpay_config()
        # Do not offer a QR that can be paid but cannot be automatically
        # confirmed by the webhook service.
        return bool(os.getenv("RAZORPAY_WEBHOOK_SECRET", "").strip())
    except RazorpayError:
        return False


async def _razorpay_request(method: str, path: str, *, payload: dict[str, Any] | None = None,
                            timeout_seconds: float = 12.0) -> dict[str, Any]:
    key_id, key_secret, _mode = razorpay_config()
    timeout = aiohttp.ClientTimeout(total=timeout_seconds, connect=3, sock_read=9)
    try:
        async with aiohttp.ClientSession(auth=aiohttp.BasicAuth(key_id, key_secret)) as session:
            async with session.request(
                method, f"{RAZORPAY_API_BASE}{path}", json=payload,
                headers={"Accept": "application/json"}, timeout=timeout,
            ) as response:
                try:
                    data = await response.json(content_type=None)
                except Exception as exc:
                    raise RazorpayError("INVALID_RESPONSE") from exc
                if response.status < 200 or response.status >= 300:
                    # Do not expose provider response details: they can contain PII.
                    raise RazorpayError(f"HTTP_{response.status}")
                if not isinstance(data, dict):
                    raise RazorpayError("INVALID_RESPONSE")
                return data
    except RazorpayError:
        raise
    except (aiohttp.ClientError, TimeoutError) as exc:
        raise RazorpayError("UPSTREAM_UNAVAILABLE") from exc


async def create_upi_qr(*, amount_rupees: int, user_id: int, request_id: str,
                        topup_type: str, time_minutes: int, close_by: int) -> dict[str, Any]:
    """Create a fixed-amount, one-time UPI QR with server-owned metadata."""
    try:
        amount_rupees = int(amount_rupees)
        user_id = int(user_id)
        time_minutes = int(time_minutes)
        close_by = int(close_by)
    except (TypeError, ValueError, OverflowError) as exc:
        raise RazorpayError("INVALID_REQUEST") from exc
    if amount_rupees < 1 or user_id <= 0 or topup_type not in {"points", "time"}:
        raise RazorpayError("INVALID_REQUEST")
    if topup_type == "time" and time_minutes <= 0:
        raise RazorpayError("INVALID_REQUEST")
    _key_id, _key_secret, mode = razorpay_config()
    now = int(__import__("time").time())
    if close_by < now + RAZORPAY_QR_MIN_LIFETIME_SECONDS:
        raise RazorpayError("CLOSE_BY_TOO_SOON")
    payload = {
        "type": "upi_qr",
        "name": "Krishna Bot Deposit",
        "usage": "single_use",
        "fixed_amount": True,
        "payment_amount": amount_rupees * 100,
        "description": f"Krishna deposit {request_id}"[:255],
        "close_by": close_by,
        "notes": {
            "deposit_request_id": str(request_id),
            "telegram_user_id": str(user_id),
            "topup_type": topup_type,
            "time_minutes": str(time_minutes if topup_type == "time" else 0),
            "razorpay_mode": mode,
        },
    }
    data = await _razorpay_request("POST", "/payments/qr_codes", payload=payload)
    qr_id = data.get("id")
    image_url = data.get("image_url")
    if (not isinstance(qr_id, str) or not re.fullmatch(r"qr_[A-Za-z0-9]+", qr_id)
            or data.get("type") != "upi_qr"
            or data.get("usage") != "single_use"
            or data.get("fixed_amount") is not True
            or data.get("payment_amount") != amount_rupees * 100
            or data.get("status") != "active"
            or not isinstance(image_url, str) or not image_url.startswith("https://")):
        raise RazorpayError("INVALID_QR_RESPONSE")
    return {"qr_id": qr_id, "image_url": image_url, "mode": mode,
            "close_by": close_by, "payment_amount": amount_rupees * 100}


async def fetch_qr_payments(qr_id: str) -> list[dict[str, Any]]:
    if not isinstance(qr_id, str) or not re.fullmatch(r"qr_[A-Za-z0-9]+", qr_id):
        raise RazorpayError("INVALID_QR_ID")
    data = await _razorpay_request(
        "GET", f"/payments/qr_codes/{qr_id}/payments?count=100")
    items = data.get("items")
    if data.get("entity") != "collection" or not isinstance(items, list):
        raise RazorpayError("INVALID_RESPONSE")
    return [item for item in items if isinstance(item, dict)]


async def close_qr(qr_id: str) -> bool:
    if not isinstance(qr_id, str) or not re.fullmatch(r"qr_[A-Za-z0-9]+", qr_id):
        return False
    try:
        data = await _razorpay_request("POST", f"/payments/qr_codes/{qr_id}/close")
    except RazorpayError as exc:
        # Closing a QR is best-effort; the provider-side close_by is the fallback.
        if exc.code == "HTTP_400":
            return False
        raise
    return data.get("status") in {"closed", "active"}


def is_captured_upi_payment(payment: Any, expected_amount_paise: int) -> bool:
    """Apply strict payment-state, method, currency and fixed amount checks."""
    if not isinstance(payment, dict):
        return False
    try:
        return (
            payment.get("entity") == "payment"
            and isinstance(payment.get("id"), str)
            and re.fullmatch(r"pay_[A-Za-z0-9]+", payment["id"]) is not None
            and payment.get("status") == "captured"
            and payment.get("captured") is True
            and payment.get("currency") == "INR"
            and payment.get("method") == "upi"
            and int(payment.get("amount")) == int(expected_amount_paise)
            and int(payment.get("amount_refunded", 0) or 0) == 0
            and payment.get("refund_status") in (None, "")
        )
    except (TypeError, ValueError, OverflowError):
        return False
