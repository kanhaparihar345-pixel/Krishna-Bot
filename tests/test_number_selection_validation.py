"""Live number-selection validation regression tests."""

import ast
import logging
import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict
from urllib.parse import quote


SOURCE = Path(__file__).resolve().parents[1] / "krishna.py"
SOURCE_TEXT = SOURCE.read_text(encoding="utf-8")
TREE = ast.parse(SOURCE_TEXT)


def load_validator(namespace):
    function = next(
        node for node in TREE.body
        if isinstance(node, ast.AsyncFunctionDef)
        and node.name == "validate_device_for_number_selection"
    )
    module = ast.fix_missing_locations(ast.Module(body=[function], type_ignores=[]))
    exec(compile(module, str(SOURCE), "exec"), namespace)
    return namespace["validate_device_for_number_selection"]


class NumberSelectionValidationTests(unittest.IsolatedAsyncioTestCase):
    async def validate_with_messages(self, messages, sim="9876543210"):
        requests = []

        async def fetch(_session, url, **kwargs):
            requests.append(url)
            data = {"client": True} if len(requests) == 1 else messages
            return {"success": True, "data": data}

        async def ping(*_args):
            return 1.0

        def clean_number(raw):
            digits = re.sub(r"\D", "", str(raw or ""))
            return digits if len(digits) == 10 and digits[0] in "6789" else None

        validate = load_validator({
            "Any": Any,
            "Dict": Dict,
            "re": re,
            "aiohttp": SimpleNamespace(ClientSession=object),
            "quote": quote,
            "check_device_ping": ping,
            "fetch_json_async": fetch,
            "logger": logging.getLogger(__name__),
            "exact_source_clean_number": clean_number,
            "firebase_message_text": lambda msg: msg.get("text", ""),
        })
        result = await validate(
            object(), {"url": "https://example.invalid", "key": "device-1", "sim": sim})
        self.assertEqual(len(requests), 2)
        self.assertTrue(requests[0].endswith("/clients/device-1.json"))
        self.assertTrue(requests[1].endswith("/messages/device-1.json"))
        return result

    async def test_empty_message_node_is_skipped(self):
        self.assertEqual(
            await self.validate_with_messages({}),
            (False, "messages_node_missing"),
        )

    async def test_exact_previously_extracted_number_must_still_be_present(self):
        self.assertEqual(
            await self.validate_with_messages({
                "message-1": {"text": "987-654-3210", "sender": "blocked sender"},
            }),
            (True, "ok"),
        )

    async def test_country_prefix_and_formatting_are_accepted(self):
        self.assertEqual(
            await self.validate_with_messages({
                "message-1": {"text": "Notice keyword: +91 (987) 654-3210"},
            }),
            (True, "ok"),
        )

    async def test_candidate_is_skipped_when_live_messages_only_have_another_number(self):
        self.assertEqual(
            await self.validate_with_messages({
                "message-1": {"text": "Registered number: 9123456789"},
            }),
            (False, "number_not_in_live_messages"),
        )

    async def test_message_without_eligible_phone_number_does_not_match(self):
        self.assertEqual(
            await self.validate_with_messages({
                "message-1": {"text": "Registered number was removed"},
            }),
            (False, "number_not_in_live_messages"),
        )


if __name__ == "__main__":
    unittest.main()
