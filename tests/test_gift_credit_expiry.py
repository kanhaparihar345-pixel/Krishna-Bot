"""Gift-credit lots must be spent before cash and expire only at their remaining value."""

import ast
import unittest
from pathlib import Path


def load_consumer():
    source = Path(__file__).resolve().parents[1] / "krishna.py"
    module = ast.parse(source.read_text(encoding="utf-8"))
    function = next(
        node for node in module.body
        if isinstance(node, ast.FunctionDef)
        and node.name == "consume_gift_credit_lots"
    )
    namespace = {"Any": object, "tuple": tuple, "list": list}
    exec(compile(ast.Module(body=[function], type_ignores=[]), str(source), "exec"), namespace)
    return namespace["consume_gift_credit_lots"]


class GiftCreditExpiryTest(unittest.TestCase):
    def setUp(self):
        self.consume = load_consumer()

    def test_spend_uses_gift_lots_before_regular_balance(self):
        lots = [
            {"gift_ref": "gift:a", "remaining": 4, "expires_at": 500},
            {"gift_ref": "gift:b", "remaining": 7, "expires_at": 900},
        ]
        updated, gift_spent, expired = self.consume(lots, 12, now=100)
        self.assertEqual(gift_spent, 11)
        self.assertEqual(expired, 0)
        self.assertEqual([lot["remaining"] for lot in updated], [0, 0])
        # One point of the 12-point debit falls through to ordinary balance.
        self.assertEqual(12 - gift_spent, 1)

    def test_expiry_deducts_only_unspent_amount(self):
        lots = [
            {"gift_ref": "gift:a", "remaining": 3, "expires_at": 90},
            {"gift_ref": "gift:b", "remaining": 0, "expires_at": 90},
            {"gift_ref": "gift:c", "remaining": 5, "expires_at": 200},
        ]
        updated, gift_spent, expired = self.consume(lots, 2, now=100)
        self.assertEqual(gift_spent, 2)
        self.assertEqual(expired, 3)
        self.assertEqual([lot["remaining"] for lot in updated], [0, 0, 3])

    def test_unknown_or_non_list_lot_state_does_not_break_wallet(self):
        updated, gift_spent, expired = self.consume(None, 10, now=100)
        self.assertEqual((updated, gift_spent, expired), ([], 0, 0))


if __name__ == "__main__":
    unittest.main()
