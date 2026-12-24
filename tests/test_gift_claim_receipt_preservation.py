import ast
import asyncio
import copy
import logging
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict


class CaptureUsersCollection:
    def __init__(self):
        self.update = None

    async def update_one(self, _filter, update, upsert=False):
        self.update = update
        return SimpleNamespace(acknowledged=True, matched_count=1, upserted_id=None)


class GiftClaimReceiptPreservationTest(unittest.TestCase):
    def test_stale_profile_write_uses_receipt_from_current_mongo_record(self):
        source_path = Path(__file__).resolve().parents[1] / "krishna.py"
        module = ast.parse(source_path.read_text(encoding="utf-8"))
        function = next(
            node for node in module.body
            if isinstance(node, ast.AsyncFunctionDef)
            and node.name == "persist_referral_user_entry"
        )

        users = CaptureUsersCollection()
        namespace = {
            "Any": Any,
            "Dict": Dict,
            "copy": copy,
            "col_users": users,
            "logger": logging.getLogger("gift-claim-receipt-test"),
        }
        exec(compile(ast.Module(body=[function], type_ignores=[]), str(source_path), "exec"), namespace)

        stale_snapshot = {
            "balance": 100,
            "profile_name": "stale cache",
            # Receipt absent in this stale snapshot; it must not erase Mongo's receipt.
        }
        saved = asyncio.run(namespace["persist_referral_user_entry"]("987654321", stale_snapshot))

        self.assertTrue(saved)
        self.assertIsNotNone(users.update)
        merge = users.update[0]["$set"]["data.users.987654321"]["$mergeObjects"]
        protected = merge[2]
        receipt_path = "$data.users.987654321.gift_claims"
        total_path = "$data.users.987654321.gift_balance_total"

        # These expressions are evaluated by Mongo against the latest persisted
        # record (not against the stale `incoming` snapshot) and are merged last.
        self.assertEqual(protected["gift_claims"], {"$ifNull": [receipt_path, {}]})
        self.assertEqual(protected["gift_balance_total"], {
            "$convert": {
                "input": {"$ifNull": [total_path, 0]},
                "to": "long",
                "onError": 0,
                "onNull": 0,
            }
        })
        self.assertEqual(merge[1], {"$literal": stale_snapshot})

        persisted_receipt = {"amount": 25, "balance_after": 125, "claimed_at": 1}
        resolved_protected_receipt = persisted_receipt  # $ifNull(current Mongo value, {})
        final_record = {
            **{"gift_claims": persisted_receipt, "gift_balance_total": 25},
            **stale_snapshot,
            "gift_claims": resolved_protected_receipt,
        }
        self.assertEqual(final_record["gift_claims"], persisted_receipt)
        self.assertEqual(final_record["gift_balance_total"], 25)


if __name__ == "__main__":
    unittest.main()
