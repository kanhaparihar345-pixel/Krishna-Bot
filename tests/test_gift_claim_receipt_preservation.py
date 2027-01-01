"""Profile writes must never move OTP keys / gift receipts back into `users`."""

import ast
import asyncio
import copy
import logging
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List


class CaptureUsersCollection:
    def __init__(self):
        self.update = None

    async def update_one(self, _filter, update, upsert=False):
        self.update = update
        return SimpleNamespace(acknowledged=True, matched_count=1, upserted_id=None)


LEGACY_OTP_USER_FIELDS = (
    "otp_charge_event_keys",
    "otp_manual_charge_keys",
    "otp_charged_number_count",
    "otp_historical_number_count",
    "otp_number_charge_v1",
    "watch_number_charged_count",
)
LEGACY_GIFT_USER_FIELDS = (
    "gift_claims",
    "gift_balance_total",
    "gift_balance_reset_total",
)
LEGACY_SPLIT_USER_FIELDS = LEGACY_OTP_USER_FIELDS + LEGACY_GIFT_USER_FIELDS


class SplitUserStoragePersistenceTest(unittest.TestCase):
    def _load_persist(self, users):
        source_path = Path(__file__).resolve().parents[1] / "krishna.py"
        module = ast.parse(source_path.read_text(encoding="utf-8"))
        functions = [
            node for node in module.body
            if isinstance(node, ast.FunctionDef) and node.name == "strip_split_user_fields"
        ] + [
            node for node in module.body
            if isinstance(node, ast.FunctionDef) and node.name == "_legacy_split_unset_stage"
        ] + [
            node for node in module.body
            if isinstance(node, ast.AsyncFunctionDef)
            and node.name == "persist_referral_user_entry"
        ]
        self.assertEqual(len(functions), 3)
        namespace = {
            "Any": Any,
            "Dict": Dict,
            "List": List,
            "copy": copy,
            "col_users": users,
            "logger": logging.getLogger("split-user-persist-test"),
            "LEGACY_SPLIT_USER_FIELDS": LEGACY_SPLIT_USER_FIELDS,
        }
        exec(compile(ast.Module(body=functions, type_ignores=[]),
                     str(source_path), "exec"), namespace)
        return namespace["persist_referral_user_entry"]

    def test_profile_writes_strip_split_fields_and_unset_legacy_copies(self):
        users = CaptureUsersCollection()
        persist = self._load_persist(users)
        stale_snapshot = {
            "balance": 100,
            "profile_name": "stale cache",
            # Fields that now live in `user_data` / `gift_claims` must never be
            # written back into the shared users document.
            "gift_claims": {"OLD": {"amount": 5}},
            "otp_charge_event_keys": ["abc"],
            "otp_charged_number_count": 3,
            "watch_number_charged_count": 2,
        }
        saved = asyncio.run(persist("987654321", stale_snapshot))

        self.assertTrue(saved)
        self.assertIsNotNone(users.update)
        stages = users.update
        merge = stages[0]["$set"]["data.users.987654321"]["$mergeObjects"]
        protected = merge[2]
        self.assertNotIn("gift_claims", protected)
        self.assertNotIn("gift_balance_total", protected)
        self.assertIn("balance", protected)
        self.assertEqual(merge[1]["$literal"],
                         {"balance": 100, "profile_name": "stale cache"})

        unset_paths = stages[-1]["$unset"]
        for field in LEGACY_SPLIT_USER_FIELDS:
            self.assertIn(f"data.users.987654321.{field}", unset_paths)
        # The caller's snapshot itself must not be mutated.
        self.assertIn("gift_claims", stale_snapshot)

    def test_wallet_protection_fields_remain(self):
        users = CaptureUsersCollection()
        persist = self._load_persist(users)
        asyncio.run(persist("42", {"balance": 1}))
        protected = users.update[0]["$set"]["data.users.42"]["$mergeObjects"][2]
        for field in ("balance", "refs", "referred", "referrer_id",
                      "referral_rewarded", "referral_access_until",
                      "balance_ledger", "gift_credit_lots"):
            self.assertIn(field, protected)


if __name__ == "__main__":
    unittest.main()
