"""Regression checks for removed SIM filtering and adaptive scan concurrency."""

import ast
import asyncio
import json
import math
import re
import time
import unittest
import warnings
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, Optional

from dateutil import parser as date_parser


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


def load_isolated(names, namespace=None, assignment_names=()):
    """Compile selected source definitions without importing bot services."""
    namespace = dict(namespace or {})
    wanted = set(names)
    assignments = set(assignment_names)
    if wanted & {"extract_otp_from_message", "is_valid_otp_span"}:
        wanted.add("is_order_reference_span")
        assignments.add("ORDER_REFERENCE_PREFIX_PATTERN")
    selected = []
    for node in TREE.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in wanted:
            selected.append(node)
        elif isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id in assignments
                for target in node.targets):
            selected.append(node)
    module = ast.fix_missing_locations(ast.Module(body=selected, type_ignores=[]))
    exec(compile(module, str(SOURCE), "exec"), namespace)
    return namespace


class ScanHotPathTests(unittest.TestCase):
    def test_otp_dm_and_group_alert_use_rich_table_and_deduction_line_is_removed(self):
        calls = []

        async def fake_send(bot, chat_id, text, reply_markup=None, semaphore=None,
                            as_rich_message=False):
            calls.append((chat_id, as_rich_message))
            return 100 + len(calls)

        namespace = load_isolated(
            ("deliver_otp_notifications",),
            {"asyncio": asyncio, "Any": Any, "Dict": Dict, "Optional": Optional,
             "otp_notification_delivery_state": {},
             "user_sent_msg_ids": {},
             "otp_alert_send_semaphore": object(),
             "_send_otp_destination": fake_send,
             "logger": SimpleNamespace(info=lambda *args: None,
                                        warning=lambda *args: None),
             "log_error_metric": lambda *args: None},
        )
        delivered = asyncio.run(namespace["deliver_otp_notifications"](
            None, object(), 17, "alerts", "private OTP", "group OTP", None,
            "delivery-1"))

        self.assertTrue(delivered)
        self.assertEqual(calls, [(17, True), ("alerts", True)])
        self.assertNotIn("Deducted after Unmask OTP", SOURCE_TEXT)

        sender = next(
            node for node in TREE.body
            if isinstance(node, ast.AsyncFunctionDef)
            and node.name == "_send_otp_destination"
        )
        sender_source = ast.get_source_segment(SOURCE_TEXT, sender)
        self.assertIn("telegram_rich_grid_html", sender_source)
        self.assertIn("send_rich_message", sender_source)

    def test_welcome_stats_has_separate_balance_and_otp_price_rows(self):
        menu = next(
            node for node in TREE.body
            if isinstance(node, ast.AsyncFunctionDef)
            and node.name == "show_main_menu"
        )
        menu_source = ast.get_source_segment(SOURCE_TEXT, menu)
        self.assertIn('fancy("Bot Stats:")', menu_source)
        self.assertIn('fancy("Active")', menu_source)
        self.assertNotIn('fancy("Stats: Active")', menu_source)
        self.assertNotIn("fancy('Welcome:')", menu_source)
        self.assertNotIn("welcome_name", menu_source)
        self.assertIn("fancy('Your Access Time -')", menu_source)
        self.assertIn("fancy('Your Balance:')", menu_source)
        self.assertIn("fancy('Your Referrals:')", menu_source)
        self.assertIn("{current_bal}", menu_source)
        self.assertIn("fancy('Per OTP Price:')", menu_source)
        self.assertIn("{get_otp_cost()}", menu_source)
        self.assertNotIn("₹{get_otp_cost()}", menu_source)
        self.assertNotIn("{current_bal} |", menu_source)

    def test_detailed_stats_metrics_are_each_on_their_own_line(self):
        branch_start = SOURCE_TEXT.index('elif data == "show_stats":')
        stats_start = SOURCE_TEXT.index("stats_msg = (", branch_start)
        stats_end = SOURCE_TEXT.index("keyboard =", stats_start)
        stats_source = SOURCE_TEXT[stats_start:stats_end]
        labels = (
            "Total Users:", "Your OTPs:", "Uptime:", "Live Numbers:",
        )
        positions = [stats_source.index(label) for label in labels]
        self.assertEqual(positions, sorted(positions))
        self.assertNotIn(" | ", stats_source)

    def test_firebase_json_loader_prefers_fast_parser_and_falls_back_safely(self):
        fast_calls = []

        class FakeFastJson:
            @staticmethod
            def loads(payload):
                fast_calls.append(payload)
                if b"NaN" in payload:
                    raise ValueError("strict fast-parser input")
                return json.loads(payload)

        loader = load_isolated(
            ("_firebase_json_loads",),
            {"Any": Any, "json": json, "orjson": FakeFastJson},
        )["_firebase_json_loads"]
        payload = b'{"items":[1,true,null],"name":"Krishna \\u2713"}'
        self.assertEqual(loader(payload), json.loads(payload))
        legacy_payload = b'{"value":NaN}'
        legacy_result = loader(legacy_payload)
        self.assertTrue(math.isnan(legacy_result["value"]))
        self.assertEqual(fast_calls, [payload, legacy_payload])

        stdlib_loader = load_isolated(
            ("_firebase_json_loads",),
            {"Any": Any, "json": json, "orjson": None},
        )["_firebase_json_loads"]
        self.assertEqual(stdlib_loader(payload), json.loads(payload))

        decoder = next(
            node for node in TREE.body
            if isinstance(node, ast.AsyncFunctionDef)
            and node.name == "decode_firebase_json_response"
        )
        decoder_source = ast.get_source_segment(SOURCE_TEXT, decoder)
        self.assertIn("asyncio.to_thread(_firebase_json_loads, payload)", decoder_source)
        self.assertIn("data = _firebase_json_loads(payload)", decoder_source)

    def test_order_ids_are_not_extracted_as_otps_but_later_real_code_is(self):
        namespace = load_isolated(
            ("extract_otp_from_message", "is_valid_otp_span"),
            {"Any": Any, "Optional": Optional, "re": re},
            ("OTP_TOKEN_PATTERN", "OTP_LABEL_PATTERN"),
        )
        extract = namespace["extract_otp_from_message"]
        self.assertIsNone(extract(
            "Hey Himmatjeev! Your AJIO order FN6118801004 has been placed."))
        self.assertIsNone(extract("Your AJIO order 6118 has been placed."))
        self.assertIsNone(extract("AJIO order ID: 4896 has been placed."))
        self.assertEqual(
            extract("Order #4896 confirmed; your verification code is 123456."),
            "123456",
        )

    def test_whatsapp_business_hyphenated_otp_extracts_after_local_code_label(self):
        namespace = load_isolated(
            ("extract_otp_from_message", "is_valid_otp_span"),
            {"Any": Any, "Optional": Optional, "re": re},
            ("OTP_TOKEN_PATTERN", "OTP_LABEL_PATTERN"),
        )
        body = (
            "<#> Your WhatsApp Business account is being registered on a new device\n\n"
            "Do not share this code with anyone\n"
            "Your WhatsApp Business code: 766-396\nrJbA/XP1K+V"
        )
        self.assertEqual(namespace["extract_otp_from_message"](body), "766396")

    def test_whatsapp_hindi_code_label_extracts_hyphenated_otp(self):
        namespace = load_isolated(
            ("extract_otp_from_message", "is_valid_otp_span"),
            {"Any": Any, "Optional": Optional, "re": re},
            ("OTP_TOKEN_PATTERN", "OTP_LABEL_PATTERN"),
        )
        body = (
            "<#> WhatsApp Business कोड किसी से शेयर न करें:\n"
            "814-275\nrJbA/XP1K+V"
        )
        self.assertEqual(namespace["extract_otp_from_message"](body), "814275")

    def test_four_four_hyphenated_otp_uses_normal_otp_parser(self):
        namespace = load_isolated(
            ("extract_otp_from_message", "is_valid_otp_span"),
            {"Any": Any, "Optional": Optional, "re": re},
            ("OTP_TOKEN_PATTERN", "OTP_LABEL_PATTERN"),
        )
        whatsapp_body = "WhatsApp Business code: 2737-2772"
        other_service_body = "Your verification code is 2737-2772"
        self.assertEqual(namespace["extract_otp_from_message"](whatsapp_body), "27372772")
        self.assertEqual(namespace["extract_otp_from_message"](other_service_body), "27372772")

    def test_explicit_reward_code_is_extracted_and_masked_as_a_voucher(self):
        namespace = load_isolated(
            ("extract_reward_code_from_message", "mask_otp_in_text", "mask_otp_value"),
            {"Any": Any, "Optional": Optional, "re": re},
        )
        body = (
            "Success! Your Reward Code is JMT6DRFJ4NH8. Please visit "
            "https://www.golddropwins.com/ to redeem your reward. Team BigCity"
        )
        code = namespace["extract_reward_code_from_message"](body)
        self.assertEqual(code, "JMT6DRFJ4NH8")
        self.assertEqual(
            namespace["mask_otp_in_text"](body.lower(), code),
            body.lower().replace("jmt6drfj4nh8", "•" * len(code)),
        )
        self.assertIsNone(namespace["extract_reward_code_from_message"](
            "Your tracking code is TRACKING12345"))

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

    def test_live_otp_poll_workers_are_increased_but_bounded(self):
        assignments = {
            target.id: node.value
            for node in TREE.body if isinstance(node, ast.Assign)
            for target in node.targets if isinstance(target, ast.Name)
        }
        poll_config = assignments["SMS_POLL_MAX_CONCURRENCY"]
        self.assertEqual(ast.literal_eval(poll_config.args[1]), 96)
        self.assertEqual(ast.literal_eval(poll_config.args[2]), 8)
        self.assertEqual(ast.literal_eval(poll_config.args[3]), 192)

        edit_config = assignments["OTP_UNMASK_EDIT_MAX_CONCURRENCY"]
        self.assertEqual(ast.literal_eval(edit_config.args[1]), 8)
        self.assertEqual(ast.literal_eval(edit_config.args[2]), 2)
        self.assertEqual(ast.literal_eval(edit_config.args[3]), 16)

    def test_unmask_edits_visible_otp_before_waiting_for_session_reconciliation(self):
        handler = next(
            node for node in TREE.body
            if isinstance(node, ast.AsyncFunctionDef)
            and node.name == "button_handler"
        )
        unmask_branch = next(
            node for node in ast.walk(handler)
            if isinstance(node, ast.If)
            and isinstance(node.test, ast.Call)
            and isinstance(node.test.func, ast.Attribute)
            and node.test.func.attr == "startswith"
            and isinstance(node.test.args[0], ast.Constant)
            and node.test.args[0].value == "unmask_otp:"
        )
        source = ast.get_source_segment(SOURCE_TEXT, unmask_branch)
        background_fn = source.index("async def finish_session_unmask")
        schedule = source.index("create_background_task(", background_fn)
        visible_edit = source.index("await query.edit_message_text(", schedule)
        self.assertLess(background_fn, schedule)
        self.assertLess(schedule, visible_edit)
        self.assertIn(
            "session_rows = await col_pending_otp_reveals.find(",
            source[background_fn:schedule],
        )
        self.assertIn("otp_unmask_edit_semaphore", source)

    def test_normal_and_replacement_scan_worker_counts_are_honored(self):
        self.assertEqual(module_constant("FIREBASE_SCAN_MAX_CONCURRENCY"), 10)
        self.assertEqual(module_constant("ZERO_POOL_RESCAN_WORKERS"), 25)
        self.assertEqual(module_constant("FIREBASE_PING_SCAN_WORKER_LIMIT"), 25)
        self.assertEqual(module_constant("FIREBASE_SCAN_HTTP_LIMIT"), 25)
        self.assertEqual(module_constant("FIREBASE_SCAN_HTTP_PER_HOST_LIMIT"), 25)
        self.assertEqual(module_constant("FIREBASE_STARTUP_SCAN_WORKER_LIMIT"), 10)
        self.assertEqual(module_constant("FIREBASE_AUTO_SCAN_WORKER_PATTERN"),
                         (3, 5, 10, 5))

        namespace = load_isolated(
            ("effective_firebase_scan_worker_count",
             "automatic_scan_workers_for_cycle"),
            {"Optional": Optional,
             "FIREBASE_SCAN_MAX_CONCURRENCY": 10,
             "FIREBASE_SCAN_DURING_OTP_MAX_CONCURRENCY": 3,
             "FIREBASE_AUTO_SCAN_MAX_CONCURRENCY": 10,
             "FIREBASE_AUTO_SCAN_WORKER_PATTERN": (3, 5, 10, 5)},
        )
        workers = namespace["effective_firebase_scan_worker_count"]
        self.assertEqual(workers(None, 4), 10)
        self.assertEqual(workers(10, 4), 10)
        self.assertEqual(workers(25, 4), 25)
        self.assertEqual(workers(25, 4, cap_workers_during_otp=True), 3)
        automatic_workers = namespace["automatic_scan_workers_for_cycle"]
        self.assertEqual(
            [automatic_workers(cycle) for cycle in range(1, 9)],
            [3, 5, 10, 5, 3, 5, 10, 5],
        )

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

    def test_explicit_year_timestamp_parse_is_cached_without_caching_yearless_values(self):
        namespace = load_isolated(
            ("_parse_sms_timestamp_ms", "_parse_sms_timestamp_ms_cached",
             "_parse_sms_timestamp_ms_uncached"),
            {"Any": Any, "Optional": Optional, "datetime": datetime,
             "timedelta": timedelta, "timezone": timezone, "time": time,
             "warnings": warnings, "date_parser": date_parser, "re": re,
             "lru_cache": lru_cache,
             "_parse_firebase_ping_ms": lambda value: value},
            ("_EXPLICIT_TIMESTAMP_YEAR_PATTERN", "_TIMESTAMP_YEAR_TOKEN_PATTERN",
             "_SMS_TIMESTAMP_FORMATS", "_SMS_TIMESTAMP_YEARLESS_FORMATS"),
        )
        parse_timestamp = namespace["_parse_sms_timestamp_ms"]
        cached_parser = namespace["_parse_sms_timestamp_ms_cached"]
        cached_parser.cache_clear()
        raw = "2025-01-02 | 03:04:05"
        expected = datetime(
            2025, 1, 2, 3, 4, 5,
            tzinfo=timezone(timedelta(hours=5, minutes=30)),
        ).timestamp() * 1000
        first = parse_timestamp(raw)
        second = parse_timestamp(raw)
        self.assertAlmostEqual(first, expected)
        self.assertEqual(second, first)
        self.assertEqual(cached_parser.cache_info().misses, 1)
        self.assertEqual(cached_parser.cache_info().hits, 1)

        self.assertIsNotNone(parse_timestamp("Jan 2 03:04 PM"))
        self.assertEqual(cached_parser.cache_info().currsize, 1)

    def test_yearless_timestamp_skips_year_formats_but_explicit_year_keeps_full_path(self):
        calls = []

        class CountingDateTime(datetime):
            @classmethod
            def strptime(cls, value, fmt):
                calls.append(fmt)
                return datetime.strptime(value, fmt)

        namespace = load_isolated(
            ("_parse_sms_timestamp_ms", "_parse_sms_timestamp_ms_cached",
             "_parse_sms_timestamp_ms_uncached"),
            {"Any": Any, "Optional": Optional, "datetime": CountingDateTime,
             "timedelta": timedelta, "timezone": timezone, "time": time,
             "warnings": warnings, "date_parser": date_parser, "re": re,
             "lru_cache": lru_cache,
             "_parse_firebase_ping_ms": lambda value: value},
            ("_EXPLICIT_TIMESTAMP_YEAR_PATTERN", "_TIMESTAMP_YEAR_TOKEN_PATTERN",
             "_SMS_TIMESTAMP_FORMATS", "_SMS_TIMESTAMP_YEARLESS_FORMATS"),
        )
        parse_timestamp = namespace["_parse_sms_timestamp_ms"]

        self.assertIsNotNone(parse_timestamp("Jan 2 03:04 PM"))
        yearless_attempts = len(calls)
        self.assertEqual(yearless_attempts, 2)
        self.assertEqual(calls, ["%b %d, %I:%M %p %Y", "%b %d %I:%M %p %Y"])

        calls.clear()
        self.assertIsNotNone(parse_timestamp("02/01/2025 03:04 PM"))
        self.assertGreater(len(calls), yearless_attempts)

    def test_scan_timestamp_helper_reuses_parsed_value_for_same_snapshot_row(self):
        calls = []

        def fake_parser(raw):
            calls.append(raw)
            return 1234.5

        namespace = load_isolated(
            ("firebase_message_timestamp_ms",),
            {"Any": Any, "Dict": Dict, "Optional": Optional,
             "_parse_sms_timestamp_ms": fake_parser},
        )
        row = {"dateTime": "2025-01-02 03:04:05"}
        cache = {}
        self.assertEqual(namespace["firebase_message_timestamp_ms"](row, cache), 1234.5)
        self.assertEqual(namespace["firebase_message_timestamp_ms"](row, cache), 1234.5)
        self.assertEqual(calls, ["2025-01-02 03:04:05"])

    def test_sender_and_number_marker_filter_semantics_are_preserved(self):
        namespace = load_isolated(
            ("_normalize_sender_block_key", "is_sender_blocked",
             "is_verified_operator_sender", "_normalize_number_extraction_keyword_cached",
             "_normalize_number_extraction_keyword", "has_number_extraction_message_marker"),
            {"Any": Any, "Optional": Optional, "re": re, "lru_cache": lru_cache,
             "EXCLUDED_SENDERS": ["JA-JIOCFS-S"],
             "blocked_senders": ["Air Tel"],
             "OPERATOR_REGEXES": [r"airtel", r"jio"],
             "number_extraction_keywords": ["Your Number", "A/C"]},
        )
        self.assertTrue(namespace["is_sender_blocked"]("Airtel"))
        self.assertFalse(namespace["is_verified_operator_sender"](
            "Airtel", sender_blocked=True))
        self.assertTrue(namespace["is_verified_operator_sender"](
            "JioNet", sender_blocked=False))
        marker = namespace["has_number_extraction_message_marker"]
        self.assertTrue(marker("Your number is 9876543210"))
        self.assertTrue(marker("Account A/C: 9876543210"))
        self.assertFalse(marker("notyour number 9876543210"))

    def test_recent_pool_cache_key_tracks_mutable_filter_configuration(self):
        function = next(
            node for node in TREE.body
            if isinstance(node, ast.FunctionDef)
            and node.name == "recent_otp_device_pool"
        )
        referenced_names = {
            node.id for node in ast.walk(function) if isinstance(node, ast.Name)
        }
        for config in (
            "blocked_senders", "number_extraction_keywords",
            "blocked_sms_keywords", "blocked_sms_patterns",
        ):
            with self.subTest(config=config):
                self.assertIn(config, referenced_names)

    def test_node_pinned_message_records_are_excluded_from_sms_history(self):
        namespace = load_isolated(
            ("is_firebase_pinned_message", "firebase_message_text"),
            {"Any": Any, "re": re},
        )
        is_pinned = namespace["is_firebase_pinned_message"]
        self.assertTrue(is_pinned({"message": "hello", "isPinned": True}))
        self.assertTrue(is_pinned({"event": "message_pinned", "message": "hello"}))
        self.assertTrue(is_pinned({"message": "Pinned a message"}))
        self.assertFalse(is_pinned({"message": "A pinned code is not a pin event"}))
        self.assertFalse(is_pinned({"message": "Regular SMS", "isPinned": False}))
        self.assertFalse(is_pinned({"message": "Regular SMS", "isPinned": "FALSE"}))


if __name__ == "__main__":
    unittest.main()
