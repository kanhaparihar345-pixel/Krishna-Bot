"""Standalone Razorpay webhook service for Krishna-Bot (default port 8090).

The service credits only server-created, fixed-amount, single-use UPI QR payments.
It writes the existing users/referral_data wallet and payment_ledger document.
"""
from __future__ import annotations

import hashlib
import hmac
import html
import logging
import os
import re
import time
from typing import Any

import aiohttp
from aiohttp import web

logging.basicConfig(
    level=os.getenv("DEPOSIT_LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s [deposit_server] %(message)s",
)
logger = logging.getLogger("deposit_server")
WEBHOOK_PATH = "/api/razorpay/webhook"
PORT = int(os.getenv("DEPOSIT_SERVER_PORT", "8090"))


def verify_webhook_signature(raw_body: bytes, signature: str, secret: str) -> bool:
    """Verify Razorpay's HMAC-SHA256 signature against the exact raw bytes."""
    if not raw_body or not signature or not secret:
        return False
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature.strip())


def payment_ledger_key(payment_id: str) -> str:
    # Match krishna.py's existing _payment_ledger_key() so both paths converge
    # on the same durable guard if the status API and webhook race.
    normalized = re.sub(r"\s+", "", payment_id).upper()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _int(value: Any, default: int = -1) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _get_path(document: dict[str, Any], path: str) -> Any:
    current: Any = document
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            return None
        current = current[part]
    return current


def _ledger_matches(entry: Any, request_id: str, user_id: int, amount: int,
                    payment_id: str, topup_type: str, time_minutes: int) -> bool:
    if not isinstance(entry, dict):
        return False
    return (
        entry.get("request_id") == request_id
        and _int(entry.get("user_id")) == user_id
        and _int(entry.get("amount")) == amount
        and str(entry.get("transaction_id", "")) == payment_id
        and entry.get("topup_type", "points") == topup_type
        and _int(entry.get("time_minutes", 0), 0) == time_minutes
        and entry.get("payment_provider") == "razorpay"
    )


async def _credit_wallet(db: Any, request_record: dict[str, Any],
                         payment: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
    """Atomically increment the existing wallet and insert the payment ledger key."""
    request_id = str(request_record["_id"])
    user_id = _int(request_record.get("user_id"))
    amount = _int(request_record.get("amount"))
    topup_type = request_record.get("topup_type")
    time_minutes = _int(request_record.get("time_minutes", 0), 0)
    payment_id = str(payment["id"])
    ledger_key = payment_ledger_key(payment_id)
    user_key = str(user_id)
    if user_id <= 0 or amount <= 0 or topup_type not in {"points", "time"}:
        return "invalid_record", None
    if topup_type == "time" and time_minutes <= 0:
        return "invalid_record", None
    if topup_type == "points":
        time_minutes = 0

    users = db["users"]
    # Set only on insert: never reset or replace an existing wallet or ledger.
    await users.update_one(
        {"_id": "referral_data"},
        {"$setOnInsert": {"data": {"users": {}, "payment_ledger": {}}}},
        upsert=True,
    )
    balance_path = f"$data.users.{user_key}.balance"
    current_balance = {"$convert": {
        "input": {"$ifNull": [balance_path, 0]},
        "to": "long", "onError": 0, "onNull": 0,
    }}
    new_balance_expr = {"$cond": [
        {"$eq": [topup_type, "points"]},
        {"$add": [current_balance, amount]},
        current_balance,
    ]}
    access_path = f"$data.users.{user_key}.referral_access_until"
    current_access = {"$ifNull": [access_path, 0]}
    ledger_entry = {
        "request_id": request_id,
        "user_id": user_id,
        "amount": amount,
        "transaction_id": payment_id,
        "payment_reference": payment_id,
        "provider_account": 1,
        "payment_provider": "razorpay",
        "paid_at": float(payment.get("created_at", time.time()) or time.time()),
        "leaderboard_at": float(payment.get("created_at", time.time()) or time.time()),
        "leaderboard_at_source": "razorpay",
        "topup_type": topup_type,
        "time_minutes": time_minutes,
        "time_hours": time_minutes / 60,
        "new_balance": new_balance_expr,
        "new_access_until": current_access,
        "pending_access_minutes": time_minutes if topup_type == "time" else 0,
        "access_started_at": None,
    }
    update = await users.update_one(
        {"_id": "referral_data", f"data.payment_ledger.{ledger_key}": {"$exists": False}},
        [{"$set": {
            f"data.users.{user_key}.balance": new_balance_expr,
            f"data.users.{user_key}.referral_access_until": current_access,
            f"data.payment_ledger.{ledger_key}": ledger_entry,
        }}],
    )
    wallet_doc = await users.find_one(
        {"_id": "referral_data"},
        {"data.payment_ledger": 1, f"data.users.{user_key}": 1},
    )
    if not isinstance(wallet_doc, dict):
        return "wallet_unavailable", None
    data = wallet_doc.get("data", {})
    entry = _get_path(data, f"payment_ledger.{ledger_key}")
    if _ledger_matches(entry, request_id, user_id, amount, payment_id,
                       topup_type, time_minutes):
        new_balance = _get_path(data, f"users.{user_key}.balance")
        result = dict(entry)
        result["new_balance"] = _int(new_balance, _int(entry.get("new_balance"), 0))
        return ("credited" if getattr(update, "matched_count", 0) else "already_credited"), result
    if entry is not None:
        return "payment_id_conflict", None
    return "wallet_write_unconfirmed", None


async def _record_event(events: Any, event_id: str, outcome: str,
                        payment_id: str = "", request_id: str = "") -> bool:
    try:
        await events.insert_one({
            "_id": event_id,
            "outcome": outcome,
            "payment_id": payment_id,
            "request_id": request_id,
            "processed_at": time.time(),
        })
        return True
    except Exception as exc:
        # PyMongo's DuplicateKeyError and network errors are intentionally not
        # logged verbatim: server errors may include connection strings.
        logger.warning("Event record was not inserted (%s)", type(exc).__name__)
        return False


def _telegram_notification_request(
    user_id: int, text: str, markup: dict[str, Any] | None,
) -> tuple[str, dict[str, Any]]:
    """Build a native rich-table payment notice with optional inline buttons."""
    payload: dict[str, Any] = {
        "chat_id": user_id,
        "rich_message": {
            "html": (
                "<table bordered compact><tr><td colspan=\"2\">"
                f"{html.escape(text, quote=False)}"
                "</td></tr></table>"
            )
        },
    }
    if markup:
        payload["reply_markup"] = markup
    return "sendRichMessage", payload


async def _notify_wallet_credit(db: Any, request_id: str) -> bool:
    """Send an optional user notice; wallet credit never depends on Telegram."""
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        return False
    deposits = db["razorpay_deposits"]
    record = await deposits.find_one({"_id": request_id})
    if (not isinstance(record, dict) or record.get("status") != "paid"
            or record.get("notification_sent")):
        return False
    user_id = _int(record.get("user_id"))
    amount = _int(record.get("amount"))
    topup_type = record.get("topup_type")
    time_minutes = _int(record.get("time_minutes", 0), 0)
    new_balance = _int(record.get("new_balance"), 0)
    payment_id = str(record.get("payment_id", ""))
    utr = str(record.get("utr") or record.get("payment_reference") or "").strip()
    reference_line = f" UTR: {utr}." if utr else f" Payment ID: {payment_id}."
    if user_id <= 0 or amount <= 0 or topup_type not in {"points", "time"}:
        return False
    if topup_type == "time":
        text = (f"Payment received: ₹{amount}. Your {time_minutes} minutes of access are ready. "
                f"The timer starts only when you tap Start Access.{reference_line}")
        buttons = [[{"text": "Start Access", "callback_data": f"paid_access_start_{request_id}"}]]
    else:
        text = (f"Payment received: ₹{amount}. Added {amount} points to your wallet. "
                f"Current balance: {new_balance}.{reference_line}")
        buttons = []
    markup = {"inline_keyboard": buttons} if buttons else None
    api_method, payload = _telegram_notification_request(user_id, text, markup)
    timeout = aiohttp.ClientTimeout(total=8, connect=3, sock_read=5)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(
                f"https://api.telegram.org/bot{token}/{api_method}", json=payload
            ) as response:
                result = await response.json(content_type=None)
                if response.status < 200 or response.status >= 300 or not result.get("ok"):
                    logger.warning("Wallet credit notification rejected (HTTP %s)", response.status)
                    return False
    except Exception as exc:
        # Never log the request URL or exception message: it could contain BOT_TOKEN.
        logger.warning("Wallet credit notification failed (%s)", type(exc).__name__)
        return False
    try:
        await deposits.update_one(
            {"_id": request_id, "status": "paid", "notification_sent": {"$ne": True}},
            {"$set": {"notification_sent": True, "notified_at": time.time()}},
        )
    except Exception as exc:
        logger.warning("Wallet notification marker save failed (%s)", type(exc).__name__)
    return True


async def process_qr_credited_event(db: Any, event_id: str,
                                   event: dict[str, Any],
                                   configured_mode: str) -> str:
    """Validate one signed event, credit once, then persist event/payment IDs."""
    events = db["razorpay_webhook_events"]
    existing_event = await events.find_one({"_id": event_id})
    if existing_event:
        if existing_event.get("outcome") in {"credited", "already_credited"}:
            await _notify_wallet_credit(db, str(existing_event.get("request_id", "")))
        return "duplicate_event"
    if event.get("event") != "qr_code.credited":
        await _record_event(events, event_id, "ignored")
        return "ignored_event"
    payload = event.get("payload")
    if not isinstance(payload, dict):
        await _record_event(events, event_id, "invalid_payload")
        return "invalid_payload"
    payment_wrap = payload.get("payment")
    qr_wrap = payload.get("qr_code")
    payment = payment_wrap.get("entity") if isinstance(payment_wrap, dict) else None
    qr = qr_wrap.get("entity") if isinstance(qr_wrap, dict) else None
    if not isinstance(payment, dict) or not isinstance(qr, dict):
        await _record_event(events, event_id, "incomplete_payload")
        return "incomplete_payload"
    qr_id, payment_id = qr.get("id"), payment.get("id")
    acquirer_data = payment.get("acquirer_data")
    acquirer_data = acquirer_data if isinstance(acquirer_data, dict) else {}
    utr = str(
        payment.get("utr") or payment.get("upi_transaction_id")
        or acquirer_data.get("upi_transaction_id") or acquirer_data.get("rrn") or ""
    ).strip()
    notes = qr.get("notes") if isinstance(qr.get("notes"), dict) else {}
    request_id = str(notes.get("deposit_request_id", ""))
    if (not isinstance(qr_id, str) or not re.fullmatch(r"qr_[A-Za-z0-9]+", qr_id)
            or not isinstance(payment_id, str)
            or not re.fullmatch(r"pay_[A-Za-z0-9]+", payment_id)
            or not re.fullmatch(r"[A-F0-9]{20,64}", request_id)):
        await _record_event(events, event_id, "invalid_identifiers", str(payment_id or ""), request_id)
        return "invalid_identifiers"

    deposits = db["razorpay_deposits"]
    record = await deposits.find_one({"_id": request_id, "qr_id": qr_id})
    if not isinstance(record, dict):
        await _record_event(events, event_id, "unmatched_qr", payment_id, request_id)
        return "unmatched_qr"
    user_id = _int(record.get("user_id"))
    amount = _int(record.get("amount"))
    topup_type = record.get("topup_type")
    time_minutes = _int(record.get("time_minutes", 0), 0)
    expected_notes = {
        "telegram_user_id": str(user_id),
        "topup_type": topup_type,
        "time_minutes": str(time_minutes if topup_type == "time" else 0),
        "razorpay_mode": configured_mode,
    }
    if (record.get("mode") != configured_mode
            or notes.get("telegram_user_id") != expected_notes["telegram_user_id"]
            or notes.get("topup_type") != expected_notes["topup_type"]
            or notes.get("time_minutes") != expected_notes["time_minutes"]
            or notes.get("razorpay_mode") != expected_notes["razorpay_mode"]
            or qr.get("type") != "upi_qr"
            or qr.get("usage") != "single_use"
            or qr.get("fixed_amount") is not True
            or _int(qr.get("payment_amount")) != amount * 100
            or user_id <= 0 or amount <= 0):
        await _record_event(events, event_id, "binding_mismatch", payment_id, request_id)
        return "binding_mismatch"

    from razorpay_integration import is_captured_upi_payment
    if not is_captured_upi_payment(payment, amount * 100):
        await _record_event(events, event_id, "payment_not_captured_or_amount_mismatch", payment_id, request_id)
        return "payment_not_eligible"

    # The provider's payment ID is globally unique. This durable registry makes
    # any accidental association with a second deposit request a hard reject.
    payments = db["razorpay_payments"]
    prior = await payments.find_one({"_id": payment_id})
    if prior and (prior.get("request_id") != request_id
                  or _int(prior.get("user_id")) != user_id
                  or _int(prior.get("amount")) != amount):
        await _record_event(events, event_id, "payment_id_conflict", payment_id, request_id)
        return "payment_id_conflict"
    if prior is None:
        try:
            await payments.insert_one({
                "_id": payment_id, "request_id": request_id,
                "user_id": user_id, "amount": amount, "status": "processing",
                "created_at": time.time(),
            })
        except Exception as exc:
            prior = await payments.find_one({"_id": payment_id})
            if not prior:
                logger.warning("Payment registry unavailable (%s)", type(exc).__name__)
                return "retryable_storage_error"
            if (prior.get("request_id") != request_id
                    or _int(prior.get("user_id")) != user_id
                    or _int(prior.get("amount")) != amount):
                await _record_event(events, event_id, "payment_id_conflict", payment_id, request_id)
                return "payment_id_conflict"

    outcome, ledger = await _credit_wallet(db, record, payment)
    if outcome not in {"credited", "already_credited"} or ledger is None:
        if outcome == "payment_id_conflict":
            await _record_event(events, event_id, outcome, payment_id, request_id)
            return outcome
        return "retryable_storage_error"

    await payments.update_one(
        {"_id": payment_id, "request_id": request_id},
        {"$set": {"status": "credited", "credited_at": time.time(),
                   "new_balance": ledger.get("new_balance", 0),
                   "ledger_key": payment_ledger_key(payment_id)}},
    )
    await deposits.update_one(
        {"_id": request_id, "qr_id": qr_id},
        {"$set": {
            "status": "paid", "payment_id": payment_id,
            "paid_at": time.time(), "new_balance": ledger.get("new_balance", 0),
            "payment_provider": "razorpay",
            **({"utr": utr, "payment_reference": utr} if utr else {}),
        }},
    )
    # Patch the legacy request map for existing bot reporting/recovery. This is
    # a dotted-field update; the bot's wallet credit guard remains authoritative.
    await db["deposit_requests"].update_one(
        {"_id": "deposit_requests"},
        {"$set": {
            f"data.{request_id}.status": "paid",
            f"data.{request_id}.transaction_id": payment_id,
            f"data.{request_id}.payment_reference": utr or payment_id,
            f"data.{request_id}.payment_provider": "razorpay",
            f"data.{request_id}.new_balance": ledger.get("new_balance", 0),
            f"data.{request_id}.paid_at": time.time(),
            **({f"data.{request_id}.utr": utr} if utr else {}),
        }},
        upsert=True,
    )
    if not await _record_event(events, event_id, outcome, payment_id, request_id):
        # Wallet and payment registry already commit atomically/idempotently;
        # let Razorpay retry to persist its event ID on a later delivery.
        return "retryable_storage_error"
    await _notify_wallet_credit(db, request_id)
    return outcome


async def webhook_handler(request: web.Request) -> web.Response:
    secret = os.getenv("RAZORPAY_WEBHOOK_SECRET", "").strip()
    if not secret:
        return web.json_response({"error": "webhook_not_configured"}, status=503)
    try:
        raw_body = await request.read()
    except Exception:
        return web.json_response({"error": "invalid_body"}, status=400)
    signature = request.headers.get("X-Razorpay-Signature", "")
    if not verify_webhook_signature(raw_body, signature, secret):
        logger.warning("Rejected webhook with invalid signature")
        return web.json_response({"error": "invalid_signature"}, status=401)
    event_id = request.headers.get("x-razorpay-event-id", "").strip()
    if not event_id or len(event_id) > 128:
        return web.json_response({"error": "missing_event_id"}, status=400)
    try:
        event = await request.json(loads=__import__("json").loads)
    except Exception:
        return web.json_response({"error": "invalid_json"}, status=400)
    if not isinstance(event, dict):
        return web.json_response({"error": "invalid_payload"}, status=400)
    mode = os.getenv("RAZORPAY_MODE", "test").strip().lower()
    if mode not in {"test", "live"}:
        return web.json_response({"error": "invalid_mode"}, status=503)
    try:
        outcome = await process_qr_credited_event(
            request.app["db"], event_id, event, mode)
    except Exception as exc:
        logger.error("Webhook processing deferred (%s)", type(exc).__name__)
        return web.json_response({"error": "processing_failed"}, status=500)
    if outcome == "retryable_storage_error":
        return web.json_response({"error": "processing_deferred"}, status=500)
    # Signed but failed/mismatched/incomplete payments are acknowledged, logged
    # with reason codes only, and never credited. This avoids unbounded retries.
    logger.info("Razorpay event processed: outcome=%s request=%s", outcome,
                str((event.get("payload") or {}).get("qr_code", {}).get("entity", {}).get("notes", {}).get("deposit_request_id", ""))[:64]
                if isinstance(event.get("payload"), dict) else "")
    return web.json_response({"status": "ok", "result": outcome})


async def health_handler(_request: web.Request) -> web.Response:
    return web.json_response({"status": "ok", "service": "razorpay-deposit-webhook"})


async def _startup(app: web.Application) -> None:
    mongo_uri = os.getenv("MONGO_URI", "").strip()
    if not mongo_uri:
        raise RuntimeError("MONGO_URI environment variable is required")
    mode = os.getenv("RAZORPAY_MODE", "test").strip().lower()
    if mode not in {"test", "live"}:
        raise RuntimeError("RAZORPAY_MODE must be test or live")
    secret = os.getenv("RAZORPAY_WEBHOOK_SECRET", "").strip()
    if not secret:
        raise RuntimeError("RAZORPAY_WEBHOOK_SECRET environment variable is required")
    from motor.motor_asyncio import AsyncIOMotorClient
    app["mongo_client"] = AsyncIOMotorClient(
        mongo_uri, maxPoolSize=16, minPoolSize=1,
        serverSelectionTimeoutMS=10_000, socketTimeoutMS=30_000,
        appName="krishna-razorpay-deposit-webhook",
    )
    app["db"] = app["mongo_client"]["krishna_otp_bot"]
    await app["db"].command("ping")


async def _cleanup(app: web.Application) -> None:
    client = app.get("mongo_client")
    if client is not None:
        client.close()


def create_app(db: Any | None = None) -> web.Application:
    app = web.Application(client_max_size=256 * 1024)
    app.router.add_post(WEBHOOK_PATH, webhook_handler)
    app.router.add_get("/healthz", health_handler)
    if db is None:
        app.on_startup.append(_startup)
        app.on_cleanup.append(_cleanup)
    else:
        app["db"] = db
    return app


if __name__ == "__main__":
    web.run_app(create_app(), host=os.getenv("DEPOSIT_SERVER_HOST", "0.0.0.0"), port=PORT)
