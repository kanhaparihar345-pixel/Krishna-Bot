"""Firebase cleanup requires root-wide, complete fake indicators."""

import ast
import unittest
from pathlib import Path
from typing import Any, List, Optional


def load_rules():
    source = Path(__file__).resolve().parents[1] / "krishna.py"
    module = ast.parse(source.read_text(encoding="utf-8"))
    names = {"firebase_battery_signature", "firebase_root_fake_reasons"}
    functions = [
        node for node in module.body
        if isinstance(node, ast.FunctionDef) and node.name in names
    ]
    namespace = {"Any": Any, "List": List, "Optional": Optional}
    exec(compile(ast.Module(body=functions, type_ignores=[]), str(source), "exec"), namespace)
    return namespace["firebase_battery_signature"], namespace["firebase_root_fake_reasons"]


class FirebaseCleanupRulesTest(unittest.TestCase):
    def setUp(self):
        self.battery_signature, self.fake_reasons = load_rules()

    def test_all_devices_under_ten_messages_is_fake(self):
        self.assertEqual(
            self.fake_reasons(3, [0, 8, 9], ["number:40", "number:41", "number:42"], True),
            ["all_devices_under_10_messages"],
        )

    def test_threshold_is_strictly_under_ten_and_root_wide(self):
        self.assertEqual(self.fake_reasons(2, [9, 10], ["a", "b"], True), [])
        self.assertEqual(self.fake_reasons(3, [1, 2], ["a", "b", "c"], True), [])

    def test_same_known_battery_is_fake_but_unknown_is_not_evidence(self):
        signatures = [self.battery_signature(value) for value in (50, "50%", 50.0)]
        self.assertEqual(len(set(signatures)), 1)
        self.assertEqual(
            self.fake_reasons(3, [10, 11, 12], signatures, True),
            ["all_devices_same_battery"],
        )
        self.assertIsNone(self.battery_signature("unknown"))
        self.assertEqual(self.fake_reasons(2, [], ["number:0"], False), [])

    def test_zero_devices_never_satisfy_either_indicator(self):
        self.assertEqual(self.fake_reasons(0, [], [], True), [])


if __name__ == "__main__":
    unittest.main()
