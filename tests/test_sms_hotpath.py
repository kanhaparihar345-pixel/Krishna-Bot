"""Regression checks for removed SIM filtering and adaptive scan concurrency."""

import ast
import unittest
from pathlib import Path


SOURCE = Path(__file__).resolve().parents[1] / "krishna.py"
SOURCE_TEXT = SOURCE.read_text(encoding="utf-8")
TREE = ast.parse(SOURCE_TEXT)


def module_constant(name):
    for node in TREE.body:
        if (isinstance(node, ast.Assign)
                and any(isinstance(target, ast.Name) and target.id == name
                        for target in node.targets)):
            return ast.literal_eval(node.value)
    raise AssertionError(f"Missing module constant: {name}")


class ScanHotPathTests(unittest.TestCase):
    def test_sim_replacement_feature_is_removed_from_bot_runtime(self):
        for marker in (
            "is_sim_replacement_request_message",
            "history_has_sim_replacement_request",
            "sim_replacement",
            "SIM/eSIM Replacement Filter",
        ):
            with self.subTest(marker=marker):
                self.assertNotIn(marker, SOURCE_TEXT)

    def test_idle_default_and_live_otp_scan_caps(self):
        self.assertEqual(module_constant("FIREBASE_STARTUP_SCAN_WORKER_LIMIT"), 10)
        self.assertEqual(module_constant("FIREBASE_SCAN_DURING_OTP_MAX_CONCURRENCY"), 3)

    def test_recent_pool_rebuild_interval_is_bounded(self):
        self.assertEqual(module_constant("RECENT_POOL_CACHE_SECONDS"), 15.0)

    def test_timestamp_pipe_normalization_avoids_regex_substitution(self):
        parser = next(
            node for node in TREE.body
            if isinstance(node, ast.FunctionDef)
            and node.name == "_parse_sms_timestamp_ms"
        )
        parser_source = ast.get_source_segment(SOURCE_TEXT, parser)
        self.assertNotIn("re.sub", parser_source)


if __name__ == "__main__":
    unittest.main()
