"""Regression checks for the SMS classifier on the profiled pool hot path."""

import ast
import re
import unicodedata
import unittest
from pathlib import Path
from typing import Any


SOURCE = Path(__file__).resolve().parents[1] / "krishna.py"
TREE = ast.parse(SOURCE.read_text(encoding="utf-8"))
FUNCTION = next(
    node for node in TREE.body
    if isinstance(node, ast.FunctionDef)
    and node.name == "is_sim_replacement_request_message"
)
NAMESPACE = {"re": re, "unicodedata": unicodedata, "Any": Any}
exec(compile(ast.Module(body=[FUNCTION], type_ignores=[]), str(SOURCE), "exec"),
     NAMESPACE)
is_sim_replacement_request_message = NAMESPACE[
    "is_sim_replacement_request_message"
]


class SimReplacementClassifierTest(unittest.TestCase):
    def test_matches_supported_sim_and_replacement_phrasings(self):
        for message in (
            "SIM card replacement request received",
            "eSIM swap request",
            "e sim replacement request",
        ):
            with self.subTest(message=message):
                self.assertTrue(is_sim_replacement_request_message(message))

    def test_preserves_word_boundaries_and_requires_all_terms(self):
        for message in (
            "similar replacement request",
            "SIM replacement approved",
            "SIM replacement requested",
            "replacement request for a phone",
        ):
            with self.subTest(message=message):
                self.assertFalse(is_sim_replacement_request_message(message))

    def test_normalizes_unicode_and_repeated_whitespace(self):
        self.assertTrue(is_sim_replacement_request_message(
            "ＳＩＭ\u00a0card\nreplacement\trequest"))


if __name__ == "__main__":
    unittest.main()
