"""Razorpay webhook and shared-wallet idempotency tests without network/DB access."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import unittest
from copy import deepcopy
from unittest.mock import patch

from aiohttp.test_utils import TestClient, TestServer

from deposit_server import create_app, payment_ledger_key, _telegram_notification_request
from razorpay_integration import is_captured_upi_payment


class _Result:
    def __init__(self, matched_count=0):
        self.matched_count = matched_count
        self.acknowledged = True


class TelegramNotificationPayloadTests(unittest.TestCase):
    def test_keyboard_notification_uses_native_table_without_changing_buttons(self):
        keyboard = {"inline_keyboard": [[{
            "text": "Start Access", "callback_data": "paid_access_start_abc",
        }]]}
        method, payload = _telegram_notification_request(
            42, "Payment received: ₹50 & ready", keyboard)
        self.assertEqual(method, "sendRichMessage")
        self.assertEqual(payload["rich_message"]["html"],
                         "<table bordered compact><tr><td colspan=\"2\">Payment received: ₹50 &amp; ready</td></tr></table>")
        self.assertIs(payload["reply_markup"], keyboard)

    def test_notification_without_keyboard_still_uses_rich_table(self):
        method, payload = _telegram_notification_request(42, "Balance updated", None)
        self.assertEqual(method, "sendRichMessage")
        self.assertEqual(payload["chat_id"], 42)
        self.assertEqual(
            payload["rich_message"]["html"],
            '<table bordered compact><tr><td colspan="2">Balance updated</td></tr></table>')
        self.assertNotIn("reply_markup", payload)


class _DuplicateKey(Exception):
    pass


def _get_path(document, path):
    current = document
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            return None
        current = current[part]
    return current


def _set_path(document, path, value):
    parts = path.split(".")
    current = document
    for part in parts[:-1]:
        current = current.setdefault(part, {})
    current[parts[-1]] = value


class _Collection:
    def __init__(self):
        self.docs = {}

    async def find_one(self, query, projection=None):
        doc = self.docs.get(query.get("_id"))
        if doc is None:
            return None
        if "data.payment_ledger." in next(iter(query.keys()), ""):
            pass
        for key, condition in query.items():
            if key == "_id":
                continue
            value = _get_path(doc, key)
            if isinstance(condition, dict) and "$exists" in condition:
                if (value is not None) != bool(condition["$exists"]):
                    return None
            elif value != condition:
                return None
        return deepcopy(doc)

    async def insert_one(self, document):
        if document["_id"] in self.docs:
            raise _DuplicateKey("duplicate id")
        self.docs[document["_id"]] = deepcopy(document)
        return _Result(1)

    async def update_one(self, query, update, upsert=False):
        doc = self.docs.get(query.get("_id"))
        if doc is None:
            if not upsert:
                return _Result(0)
            doc = {"_id": query.get("_id")}
            self.docs[doc["_id"]] = doc
        for key, condition in query.items():
            if key == "_id":
                continue
            value = _get_path(doc, key)
            if isinstance(condition, dict) and "$exists" in condition:
                if (value is not None) != bool(condition["$exists"]):
                    return _Result(0)
            elif value != condition:
                return _Result(0)
        if isinstance(update, list):
            stage = update[0]["$set"]
            old_doc = deepcopy(doc)
            balance_path = next(k for k in stage if k.endswith(".balance"))
            balance_expr = stage[balance_path]
            user_path = balance_path.rsplit(".", 1)[0]
            old_balance = _get_path(old_doc, balance_path.replace("$data.", "data."))
            old_balance = int(old_balance or 0)
            is_points = balance_expr["$cond"][0]["$eq"][1] == "points"
            amount = int(balance_expr["$cond"][1]["$add"][1]) if is_points else old_balance
            computed_balance = old_balance + amount if is_points else old_balance
            for key, value in stage.items():
                key2 = key.replace("$data.", "data.")
                if key.endswith(".balance"):
                    _set_path(doc, key2, computed_balance)
                elif key.endswith(".referral_access_until"):
                    current = _get_path(old_doc, key2)
                    _set_path(doc, key2, 0 if current is None else current)
                elif ".payment_ledger." in key:
                    ledger = deepcopy(value)
                    ledger["new_balance"] = computed_balance
                    current = _get_path(old_doc, user_path.replace("$data.", "data.") + ".referral_access_until")
                    ledger["new_access_until"] = 0 if current is None else current
                    _set_path(doc, key2, ledger)
                else:
                    _set_path(doc, key2, value)
        else:
            for operator, fields in update.items():
                if operator == "$setOnInsert" and len(doc) > 1:
                    continue
                for path, value in fields.items():
                    _set_path(doc, path, deepcopy(value))
        return _Result(1)


class _Database:
    def __init__(self, initial_balance=0):
        self.collections = {}
        self["razorpay_deposits"].docs["A" * 32] = {
            "_id": "A" * 32, "qr_id": "qr_Example123", "user_id": 4242,
            "amount": 50, "topup_type": "points", "time_minutes": 0,
            "mode": "test", "status": "pending",
        }
        self["users"].docs["referral_data"] = {
            "_id": "referral_data", "data": {
                "users": {"4242": {"balance": initial_balance, "referral_access_until": 0}},
                "payment_ledger": {},
            },
        }

    def __getitem__(self, name):
        return self.collections.setdefault(name, _Collection())


def _event(*, event_id="evt_1", payment_id="pay_Example123", amount=5000,
           qr_amount=5000, user_note="4242", status="captured", captured=True,
           event_name="qr_code.credited"):
    return {
        "entity": "event", "event": event_name,
        "payload": {
            "payment": {"entity": {
                "id": payment_id, "entity": "payment", "amount": amount,
                "currency": "INR", "status": status, "captured": captured,
                "method": "upi", "amount_refunded": 0, "refund_status": None,
                "created_at": 1_800_000_000,
            }},
            "qr_code": {"entity": {
                "id": "qr_Example123", "entity": "qr_code", "type": "upi_qr",
                "usage": "single_use", "fixed_amount": True,
                "payment_amount": qr_amount,
                "notes": {"deposit_request_id": "A" * 32,
                          "telegram_user_id": user_note, "topup_type": "points",
                          "time_minutes": "0",
                          "razorpay_mode": "test"},
            }},
        },
    }


class RazorpayWebhookTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = _Database(initial_balance=77)
        self.client = TestClient(TestServer(create_app(self.db)))
        await self.client.start_server()
        self.secret = "test-webhook-secret-not-a-real-credential"
        self.env = patch.dict("os.environ", {"RAZORPAY_WEBHOOK_SECRET": self.secret,
                                              "RAZORPAY_MODE": "test"})
        self.env.start()
        self.addCleanup(self.env.stop)

    async def asyncTearDown(self):
        await self.client.close()

    async def _post(self, event, *, signature_secret=None, event_id="evt_1"):
        raw = json.dumps(event, separators=(",", ":")).encode()
        key = (self.secret if signature_secret is None else signature_secret).encode()
        signature = hmac.new(key, raw, hashlib.sha256).hexdigest()
        return await self.client.post(
            "/api/razorpay/webhook", data=raw,
            headers={"Content-Type": "application/json",
                     "X-Razorpay-Signature": signature,
                     "x-razorpay-event-id": event_id},
        )

    async def test_successful_payment_credits_existing_balance_and_saves_ids(self):
        response = await self._post(_event())
        self.assertEqual(response.status, 200)
        self.assertEqual((await response.json())["result"], "credited")
        wallet = self.db["users"].docs["referral_data"]["data"]
        self.assertEqual(wallet["users"]["4242"]["balance"], 127)
        self.assertEqual(len(wallet["payment_ledger"]), 1)
        entry = wallet["payment_ledger"][payment_ledger_key("pay_Example123")]
        self.assertEqual(entry["payment_provider"], "razorpay")
        self.assertEqual(self.db["razorpay_payments"].docs["pay_Example123"]["status"], "credited")
        self.assertIn("evt_1", self.db["razorpay_webhook_events"].docs)

    async def test_successful_payment_persists_provider_utr_when_available(self):
        event = _event()
        event["payload"]["payment"]["entity"]["acquirer_data"] = {
            "rrn": "123456789012",
        }
        response = await self._post(event)
        self.assertEqual((await response.json())["result"], "credited")
        record = self.db["razorpay_deposits"].docs["A" * 32]
        self.assertEqual(record["utr"], "123456789012")
        self.assertEqual(record["payment_reference"], "123456789012")

    async def test_invalid_signature_is_rejected_without_credit(self):
        response = await self._post(_event(), signature_secret="wrong-secret")
        self.assertEqual(response.status, 401)
        self.assertEqual(self.db["users"].docs["referral_data"]["data"]["users"]["4242"]["balance"], 77)

    async def test_duplicate_event_and_duplicate_payment_never_double_credit(self):
        first = await self._post(_event(), event_id="evt_1")
        second = await self._post(_event(), event_id="evt_1")
        third = await self._post(_event(event_id="evt_other"), event_id="evt_other")
        self.assertEqual((await first.json())["result"], "credited")
        self.assertEqual((await second.json())["result"], "duplicate_event")
        self.assertEqual((await third.json())["result"], "already_credited")
        wallet = self.db["users"].docs["referral_data"]["data"]
        self.assertEqual(wallet["users"]["4242"]["balance"], 127)
        self.assertEqual(len(wallet["payment_ledger"]), 1)

    async def test_failed_or_incomplete_payment_is_not_credited(self):
        response = await self._post(_event(status="failed", captured=False))
        self.assertEqual(response.status, 200)
        self.assertEqual((await response.json())["result"], "payment_not_eligible")
        self.assertEqual(self.db["users"].docs["referral_data"]["data"]["users"]["4242"]["balance"], 77)

    async def test_wrong_amount_is_not_credited(self):
        response = await self._post(_event(amount=4900, qr_amount=5000))
        self.assertEqual((await response.json())["result"], "payment_not_eligible")
        self.assertEqual(self.db["users"].docs["referral_data"]["data"]["users"]["4242"]["balance"], 77)
        mismatch = await self._post(_event(event_id="evt_2", amount=5000, qr_amount=5100), event_id="evt_2")
        self.assertEqual((await mismatch.json())["result"], "binding_mismatch")

    async def test_wrong_user_binding_is_not_credited(self):
        response = await self._post(_event(user_note="999999"))
        self.assertEqual((await response.json())["result"], "binding_mismatch")
        self.assertEqual(self.db["users"].docs["referral_data"]["data"]["users"]["4242"]["balance"], 77)

    async def test_status_api_payment_state_predicate_is_strict(self):
        good = _event()["payload"]["payment"]["entity"]
        self.assertTrue(is_captured_upi_payment(good, 5000))
        self.assertFalse(is_captured_upi_payment(dict(good, status="authorized", captured=False), 5000))
        self.assertFalse(is_captured_upi_payment(dict(good, amount=4000), 5000))
        self.assertFalse(is_captured_upi_payment(dict(good, currency="USD"), 5000))
        self.assertFalse(is_captured_upi_payment(dict(good, method="card"), 5000))
        self.assertFalse(is_captured_upi_payment(dict(good, amount_refunded=5000), 5000))


if __name__ == "__main__":
    unittest.main()
