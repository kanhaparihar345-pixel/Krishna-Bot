"""Regression tests for paid-access balance gating and Fast receipt review."""

import ast
import time
import unittest
from pathlib import Path
from typing import Any, Optional


ROOT = Path(__file__).resolve().parents[1]
SOURCE_PATH = ROOT / "krishna.py"
SOURCE = SOURCE_PATH.read_text(encoding="utf-8")
TREE = ast.parse(SOURCE)


def module_constant(name):
    for node in TREE.body:
        if isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id == name
                for target in node.targets):
            return eval(compile(ast.Expression(node.value), str(SOURCE_PATH), "eval"),
                        {"__builtins__": {}})
    raise AssertionError(f"Missing module constant: {name}")


def load_functions(names, namespace):
    wanted = set(names)
    nodes = [node for node in TREE.body
             if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
             and node.name in wanted]
    if len(nodes) != len(wanted):
        found = {node.name for node in nodes}
        raise AssertionError(f"Missing functions: {wanted - found}")
    exec(compile(ast.fix_missing_locations(ast.Module(
        body=nodes, type_ignores=[])), str(SOURCE_PATH), "exec"), namespace)
    return namespace


class PaidAccessAndReceiptTests(unittest.TestCase):
    def test_balance_floor_blocks_zero_one_and_two_but_allows_three(self):
        ns = load_functions(
            ("paid_balance_meets_minimum", "can_use_paid_service"),
            {"Any": Any, "MINIMUM_PAID_BALANCE": 3,
             "is_free_mode_active": lambda: False,
             "has_referral_time_access": lambda _uid: False,
             "get_user_balance": lambda uid: balances[uid],
             "has_referral_or_successful_deposit": lambda _uid: True},
        )
        balances = {0: 0, 1: 1, 2: 2, 3: 3}
        for user_id in (0, 1, 2):
            with self.subTest(balance=balances[user_id]):
                self.assertFalse(ns["can_use_paid_service"](user_id))
        self.assertTrue(ns["can_use_paid_service"](3))
        self.assertFalse(ns["paid_balance_meets_minimum"]("invalid"))

    def test_free_mode_and_referral_time_exemptions_are_preserved(self):
        balance = {7: 0}
        ns = load_functions(
            ("paid_balance_meets_minimum", "can_use_paid_service"),
            {"Any": Any, "MINIMUM_PAID_BALANCE": 3,
             "is_free_mode_active": lambda: free_mode[0],
             "has_referral_time_access": lambda uid: uid in time_users,
             "get_user_balance": lambda uid: balance[uid],
             "has_referral_or_successful_deposit": lambda _uid: False},
        )
        free_mode = [True]
        time_users = set()
        self.assertTrue(ns["can_use_paid_service"](7))
        free_mode[0] = False
        time_users.add(7)
        self.assertTrue(ns["can_use_paid_service"](7))
        time_users.clear()
        self.assertFalse(ns["can_use_paid_service"](7))

    def test_fast_photo_stages_evidence_but_never_credits(self):
        ns = load_functions(
            ("fast_receipt_upload_available", "is_fast_receipt_manual_review",
             "stage_fast_deposit_receipt", "manual_deposit_action_allowed"),
            {"Any": Any, "time": time,
             "_analytics_payment_mode": lambda info: info.get("mode", "autopay")},
        )
        request = {
            "mode": "autopay", "status": "pending", "user_id": 41,
            "verification_failures": 1, "utr": "UPI123",
        }
        self.assertTrue(ns["fast_receipt_upload_available"](request, 41))
        self.assertFalse(ns["manual_deposit_action_allowed"](request, "approve"))
        self.assertTrue(ns["stage_fast_deposit_receipt"](request, 41, "telegram-file-id"))
        self.assertEqual(request["status"], "awaiting_approval")
        self.assertEqual(request["screenshot_file_id"], "telegram-file-id")
        self.assertNotIn("paid", request["status"])
        self.assertNotIn("balance", request)
        self.assertTrue(ns["is_fast_receipt_manual_review"](request))
        self.assertTrue(ns["manual_deposit_action_allowed"](request, "approve"))
        self.assertTrue(ns["manual_deposit_action_allowed"](request, "reject"))

    def test_receipt_review_requires_failed_verification_receipt_and_utr(self):
        ns = load_functions(
            ("is_fast_receipt_manual_review", "manual_deposit_action_allowed"),
            {"Any": Any,
             "_analytics_payment_mode": lambda info: info.get("mode", "autopay")},
        )
        base = {"mode": "autopay", "status": "awaiting_approval",
                "user_id": 4, "verification_failures": 1,
                "utr": "UTR-1", "screenshot_file_id": "file-1"}
        self.assertTrue(ns["manual_deposit_action_allowed"](base, "approve"))
        for key, value in (("screenshot_file_id", ""), ("utr", ""),
                           ("verification_failures", 0)):
            invalid = dict(base, **{key: value})
            with self.subTest(field=key):
                self.assertFalse(ns["manual_deposit_action_allowed"](invalid, "approve"))
                self.assertFalse(ns["manual_deposit_action_allowed"](invalid, "reject"))

    def test_single_and_multiple_session_durations(self):
        self.assertEqual(module_constant("SINGLE_OTP_SESSION_SECONDS"), 15 * 60)
        self.assertEqual(module_constant("MULTIPLE_OTP_SESSION_SECONDS"), 25 * 60)
        self.assertIn("time.time() + SINGLE_OTP_SESSION_SECONDS", SOURCE)
        self.assertIn("time.time() + MULTIPLE_OTP_SESSION_SECONDS", SOURCE)

    def test_expired_single_and_multiple_sessions_do_not_reserve_numbers(self):
        now = time.time()
        active = {1: {"sim": "111"}, 2: {"sim": "222"}}
        multiple = {3: [{"sim": "333"}]}
        expiry = {1: now + 60, 2: now - 1, 3: now - 1}
        ns = load_functions(
            ("_user_has_live_number_session", "_active_session_number_owners",
             "get_unreserved_session_devices"),
            {"Any": Any, "Optional": Optional, "List": __import__("typing").List,
             "Dict": __import__("typing").Dict,
             "time": time, "user_active_number": active,
             "user_multiple_numbers": multiple, "user_session_expiry": expiry,
             "session_allocation_lock": __import__("asyncio").Lock(),
             "exact_source_clean_number": lambda value: str(value or "").strip()},
        )
        self.assertEqual(ns["_active_session_number_owners"](), {"111": 1})

        async def available_items():
            return await ns["get_unreserved_session_devices"](
                9, [{"sim": "222"}, {"sim": "333"}, {"sim": "444"}])

        self.assertEqual(
            [item["sim"] for item in __import__("asyncio").run(available_items())],
            ["222", "333", "444"],
        )

    def test_reservation_collision_skips_to_next_live_candidate(self):
        async def validate(_session, batch, required, batch_size):
            return list(batch), 0

        attempts = []

        async def reserve(_user_id, items, allow_existing_session=False):
            key = items[0]["key"]
            attempts.append(key)
            if key == "taken-during-validation":
                return False, "number_in_use"
            return True, "ok"

        ns = load_functions(
            ("find_and_reserve_number_candidate",),
            {"Any": Any, "Optional": Optional, "List": __import__("typing").List,
             "Dict": __import__("typing").Dict,
             "validate_number_candidates": validate,
             "reserve_session_devices": reserve},
        )

        async def allocate():
            candidates = [
                {"key": "taken-during-validation", "sim": "111"},
                {"key": "next-eligible", "sim": "222"},
            ]
            return await ns["find_and_reserve_number_candidate"](
                None, 8, candidates, batch_size=2)

        item, failed, reason = __import__("asyncio").run(allocate())
        self.assertEqual(item["key"], "next-eligible")
        self.assertEqual(attempts, ["taken-during-validation", "next-eligible"])
        self.assertEqual(failed, 1)
        self.assertEqual(reason, "ok")

    def test_number_history_is_written_idempotently_without_storing_otp(self):
        class Result:
            matched_count = 1

        class HistoryCollection:
            def __init__(self):
                self.calls = []

            async def update_one(self, query, update, upsert=False):
                self.calls.append((query, update, upsert))
                return Result()

        collection = HistoryCollection()
        ns = load_functions(
            ("append_user_number_history",),
            {"Any": Any, "application_stopping": False,
             "col_user_number_history": collection,
             "logger": __import__("types").SimpleNamespace(
                 warning=lambda *args, **kwargs: None)},
        )

        async def append_twice():
            first = await ns["append_user_number_history"](
                55, "+15551234567", "2026-12-28 20:00:00", "WhatsApp",
                "secret-otp", event_id="delivered-event-1")
            second = await ns["append_user_number_history"](
                55, "+15551234567", "2026-12-28 20:00:00", "WhatsApp",
                "secret-otp", event_id="delivered-event-1")
            return first, second

        self.assertEqual(__import__("asyncio").run(append_twice()), (True, True))
        pushes = [call for call in collection.calls if "$push" in call[1]]
        self.assertEqual(len(pushes), 2)
        self.assertEqual(pushes[0][0]["data.event_id"], {"$ne": "delivered-event-1"})
        entry = pushes[0][1]["$push"]["data"]["$each"][0]
        self.assertEqual(entry["number"], "+15551234567")
        self.assertEqual(entry["service"], "WhatsApp")
        self.assertEqual(entry["otp"], "")
        self.assertEqual(entry["event_id"], "delivered-event-1")
        self.assertEqual(pushes[0][1]["$push"]["data"]["$slice"], -1000)

    def test_number_history_write_runs_after_delivery_before_cursor_advance(self):
        worker = next(node for node in TREE.body
                      if isinstance(node, ast.AsyncFunctionDef)
                      and node.name == "background_sms_checker")
        source = ast.get_source_segment(SOURCE, worker)
        delivered_guard = source.index("if not delivered:")
        history_write = source.index("if not await append_user_number_history")
        cursor_advance = source.index("advance_otp_poll_cursor", history_write)
        self.assertLess(delivered_guard, history_write)
        self.assertLess(history_write, cursor_advance)
        self.assertIn("event_id=delivery_key", source[history_write:cursor_advance])

        renderer = next(node for node in TREE.body
                        if isinstance(node, ast.AsyncFunctionDef)
                        and node.name == "render_user_number_history")
        renderer_source = ast.get_source_segment(SOURCE, renderer)
        self.assertNotIn('entry.get("otp")', renderer_source)

    def test_charge_failure_returns_before_any_otp_reveal(self):
        handler = next(node for node in TREE.body
                       if isinstance(node, ast.AsyncFunctionDef)
                       and node.name == "button_handler")
        source = ast.get_source_segment(SOURCE, handler)
        guard = source.index('if charge_status not in')
        unmask = source.index('await mark_otp_session_unmasked')
        reveal = source.index('await col_pending_otp_reveals.update_many')
        self.assertLess(guard, unmask)
        self.assertLess(guard, reveal)
        self.assertIn('"insufficient_balance"', SOURCE)
        self.assertIn('"balance_update_conflict"', SOURCE)

    def test_manual_fast_approval_is_persisted_before_credit_and_reconciles(self):
        finish = SOURCE.index('"manual_admin_approval_utr": manual_utr')
        credit = SOURCE.index('credited = await _finish_deposit(context, request_id, payment)')
        self.assertLess(finish, credit)
        recovery = SOURCE[SOURCE.index('async def reconcile_paid_deposits_from_ledger'):]
        expected_transaction = recovery.index('info.get("manual_admin_approval_utr")')
        provider_transaction = recovery.index('info.get("provider_transaction_id")')
        self.assertLess(expected_transaction, provider_transaction)
        self.assertIn('approved_utr == str(payment.get("transaction_id", "")).strip().upper()', SOURCE)
        self.assertIn('int(user_id) != int(OWNER_ID)', SOURCE)

    def test_fast_receipt_callbacks_use_custom_acknowledgement(self):
        handler = next(node for node in TREE.body
                       if isinstance(node, ast.AsyncFunctionDef)
                       and node.name == "button_handler")
        source = ast.get_source_segment(SOURCE, handler)
        self.assertIn('data.startswith("fast_receipt_upload_")', source)
        self.assertIn('data == "cancel_fast_receipt_submission"', source)

    def test_duplicate_active_qr_warning_has_cancel_button_for_both_payment_flows(self):
        ns = load_functions(
            ("active_deposit_cancel_keyboard",),
            {"InlineKeyboardMarkup": lambda rows: rows,
             "InlineKeyboardButton": lambda text, callback_data: {
                 "text": text, "callback_data": callback_data},
             "deposit_button_label": lambda text: text},
        )
        self.assertEqual(
            ns["active_deposit_cancel_keyboard"]("REQ-123"),
            [[{"text": "Cancel QR", "callback_data": "cancel_payment_REQ-123"}]],
        )
        for function_name in ("send_manual_deposit_prompt", "send_deposit_qr_prompt"):
            function = next(node for node in TREE.body
                            if isinstance(node, ast.AsyncFunctionDef)
                            and node.name == function_name)
            source = ast.get_source_segment(SOURCE, function)
            with self.subTest(function=function_name):
                self.assertIn("active_deposit_message(active_request[0])", source)
                self.assertIn(
                    "reply_markup=active_deposit_cancel_keyboard(active_request[0])",
                    source,
                )

    def test_autopay_upi_five_uses_its_own_key_and_admin_setting(self):
        ns = load_functions(
            ("_normalize_autopay_account", "_autopay_api_key_env",
             "get_autopay_upi_id", "autopay_account_available",
             "build_autopay_account_keyboard"),
            {"Any": Any,
             "os": __import__("types").SimpleNamespace(
                 getenv=lambda key, default="":
                 "configured-key" if key in {"NOBELOTS_API_KEY_5", "NOBELOTS_API_KEY_6"} else default),
             "razorpay_is_configured": lambda: False,
             "upi_settings": {"autopay_upi_5": "fifth@upi", "autopay_upi_6": "sixth@upi"},
             "InlineKeyboardMarkup": lambda rows: rows,
             "InlineKeyboardButton": lambda text, callback_data: {
                 "text": text, "callback_data": callback_data},
             "deposit_button_label": lambda text: text},
        )
        self.assertEqual(ns["_normalize_autopay_account"](5), 5)
        self.assertEqual(ns["_autopay_api_key_env"](5), "NOBELOTS_API_KEY_5")
        self.assertEqual(ns["get_autopay_upi_id"](5), "fifth@upi")
        self.assertTrue(ns["autopay_account_available"](5))
        self.assertEqual(ns["_normalize_autopay_account"](6), 6)
        self.assertEqual(ns["_autopay_api_key_env"](6), "NOBELOTS_API_KEY_6")
        self.assertEqual(ns["get_autopay_upi_id"](6), "sixth@upi")
        self.assertTrue(ns["autopay_account_available"](6))
        with self.assertRaises(ValueError):
            ns["_normalize_autopay_account"](7)

        admin_panel = next(node for node in TREE.body
                           if isinstance(node, ast.AsyncFunctionDef)
                           and node.name == "render_admin_panel_ui")
        admin_source = ast.get_source_segment(SOURCE, admin_panel)
        self.assertIn('callback_data="admin_set_autopay_upi_5"', admin_source)
        self.assertIn('callback_data="admin_set_autopay_upi_6"', admin_source)
        self.assertIn('os.getenv(\'NOBELOTS_API_KEY_5\'', admin_source)
        self.assertIn('os.getenv(\'NOBELOTS_API_KEY_6\'', admin_source)
        self.assertIn('"waiting_set_autopay_upi_5": 5', SOURCE)
        self.assertIn('"waiting_set_autopay_upi_6": 6', SOURCE)
        keyboard = ns["build_autopay_account_keyboard"]("points")
        self.assertEqual([row[0]["callback_data"] for row in keyboard[:2]],
                         ["autopay_select_5", "autopay_select_6"])
        self.assertEqual(keyboard[1][0]["text"], "UPI 6")

    def test_server_merge_combines_unique_urls_and_renumbers_in_order(self):
        ns = load_functions(
            ("build_merged_server_state",),
            {"Dict": __import__("typing").Dict,
             "List": __import__("typing").List,
             "Any": Any,
             "normalize_firebase_database_url": lambda value: value.rstrip("/") if isinstance(value, str) and value.startswith("https://") else None},
        )
        servers = {
            "Primary": ["https://one.firebaseio.com", "https://shared.firebaseio.com/"],
            "Backup": ["https://shared.firebaseio.com", "https://two.firebaseio.com"],
            "Third": ["https://three.firebaseio.com"],
        }
        pool = {
            "Primary": [{"key": "a", "server": "Primary"}],
            "Backup": [{"key": "b", "server": "Backup"}],
            "Third": [{"key": "c", "server": "Third"}],
        }
        merged, merged_pool, name_map, merged_name = ns["build_merged_server_state"](
            servers, pool, "Primary", "Backup")
        self.assertEqual(list(merged), ["Server 1", "Server 2"])
        self.assertEqual(merged["Server 1"], [
            "https://one.firebaseio.com", "https://shared.firebaseio.com",
            "https://two.firebaseio.com"])
        self.assertEqual(merged["Server 2"], ["https://three.firebaseio.com"])
        self.assertEqual(merged_name, "Server 1")
        self.assertEqual(name_map, {"Primary": "Server 1", "Backup": "Server 1", "Third": "Server 2"})
        self.assertEqual([n["server"] for n in merged_pool["Server 1"]], ["Server 1", "Server 1"])
        self.assertEqual(merged_pool["Server 2"][0]["key"], "c")
        with self.assertRaises(ValueError):
            ns["build_merged_server_state"](servers, pool, "Primary", "Primary")

    def test_broadcast_preserves_edited_post_entities_with_send_fallback(self):
        intake = next(node for node in TREE.body
                      if isinstance(node, ast.AsyncFunctionDef)
                      and node.name == "handle_incoming_text_or_file")
        worker = next(node for node in TREE.body
                      if isinstance(node, ast.AsyncFunctionDef)
                      and node.name == "run_broadcast_background")
        confirm = next(node for node in TREE.body
                       if isinstance(node, ast.AsyncFunctionDef)
                       and node.name == "button_handler")
        intake_source = ast.get_source_segment(SOURCE, intake)
        worker_source = ast.get_source_segment(SOURCE, worker)
        confirm_source = ast.get_source_segment(SOURCE, confirm)
        self.assertIn("fallback_text = message.text or message.caption", intake_source)
        self.assertIn('"source_fallback_text": fallback_text', intake_source)
        self.assertIn('"source_fallback_entities": [entity.to_dict()', intake_source)
        self.assertIn("MessageEntity.de_json(item, bot)", worker_source)
        self.assertIn("entities=source_entities or None", worker_source)
        self.assertIn("await bot.send_message(", worker_source)
        self.assertIn('"source_fallback_text": source_fallback_text', confirm_source)
        self.assertIn('"source_fallback_entities": source_fallback_entities', confirm_source)
        self.assertIn("logger.warning(\"Broadcast delivery failed", worker_source)

    def test_verification_referral_grant_does_not_wait_for_otp_maintenance_lock(self):
        grant = next(node for node in TREE.body
                     if isinstance(node, ast.AsyncFunctionDef)
                     and node.name == "process_successful_referral")
        lock_names = {
            node.id
            for node in ast.walk(grant)
            if isinstance(node, ast.Name) and node.id.endswith("lock")
        }
        self.assertIn("referral_completion_lock", lock_names)
        self.assertNotIn("referral_lock", lock_names)
        reconciliation = next(
            node for node in TREE.body
            if isinstance(node, ast.AsyncFunctionDef)
            and node.name == "reconcile_historical_otp_number_charges")
        reconciliation_locks = {
            node.id for node in ast.walk(reconciliation)
            if isinstance(node, ast.Name) and node.id.endswith("lock")
        }
        self.assertIn("referral_lock", reconciliation_locks)

    def test_referral_choice_has_back_button(self):
        builder = next(node for node in TREE.body
                       if isinstance(node, ast.FunctionDef)
                       and node.name == "build_referral_choice_prompt")
        source = ast.get_source_segment(SOURCE, builder)
        self.assertIn('callback_data="main_menu"', source)
        self.assertIn('title_case("Back")', source)

    def test_paid_time_waits_for_user_activation(self):
        finish = next(node for node in TREE.body
                      if isinstance(node, ast.AsyncFunctionDef)
                      and node.name == "_finish_deposit")
        source = ast.get_source_segment(SOURCE, finish)
        self.assertIn('"pending_access_minutes": time_minutes if topup_type == "time" else 0', source)
        self.assertIn('callback_data=f"paid_access_start_{request_id}"', source)
        self.assertIn('data.startswith("paid_access_start_")', SOURCE)
        self.assertIn('f"{entry_path}.pending_access_minutes": {"$gt": 0}', SOURCE)
        # Time is not added to the active expiry by the payment-success write.
        self.assertIn('new_access_expr = {"$ifNull": [access_path, 0]}', source)

    def test_time_payment_ledger_accepts_pending_activation_without_expiry(self):
        ns = load_functions(
            ("_ledger_entry_matches",),
            {"Any": Any, "Optional": Optional,
             "get_deposit_time_minutes": lambda entry: int(entry.get("time_minutes", 0)),
             "_normalize_autopay_account": lambda value: int(value or 1)},
        )
        matches = ns["_ledger_entry_matches"]
        base = {
            "request_id": "REQ-1", "user_id": 9, "amount": 100,
            "transaction_id": "TX-1", "provider_account": 1,
            "topup_type": "time", "time_minutes": 120, "time_hours": 2,
            "new_balance": 0,
        }
        pending = dict(base, new_access_until=0,
                       pending_access_minutes=120, access_started_at=None)
        activated = dict(base, new_access_until=1_800_000_000,
                         pending_access_minutes=0, access_started_at=1_700_000_000)
        legacy = dict(base, new_access_until=1_800_000_000)
        for entry in (pending, activated, legacy):
            with self.subTest(entry=entry):
                self.assertTrue(matches(entry, "REQ-1", 9, 100, "TX-1", "time", 120, 1))
        self.assertFalse(matches(dict(pending, pending_access_minutes=60),
                                 "REQ-1", 9, 100, "TX-1", "time", 120, 1))

    def test_startup_reconciliation_notifies_recovered_time_payment(self):
        reconciler = next(node for node in TREE.body
                          if isinstance(node, ast.AsyncFunctionDef)
                          and node.name == "reconcile_paid_deposits_from_ledger")
        source = ast.get_source_segment(SOURCE, reconciler)
        self.assertIn('"credit_recovery_notice_pending": True', source)
        self.assertIn('info.get("credit_recovery_notice_pending")', source)
        self.assertIn('callback_data=f"paid_access_start_{request_id}"', source)
        self.assertIn('callback_data=f"generate_invoice_{request_id}"', source)
        self.assertIn('reconcile_paid_deposits_from_ledger(context.bot)', SOURCE)

    def test_manual_utr_time_success_has_start_access_button(self):
        marker = 'f"<b>{fancy(\'Free Bot-use Time Added\')}:'
        self.assertNotIn(marker, SOURCE)
        manual_success = SOURCE[
            SOURCE.index('completed = await _finish_deposit(\n'
                         '                    context, request_id, payment, notify_user=False)'):
            SOURCE.index('except PaymentProviderError as exc:',
                         SOURCE.index('completed = await _finish_deposit(\n'
                                      '                    context, request_id, payment, notify_user=False)'))
        ]
        self.assertIn('callback_data=f"paid_access_start_{request_id}"', manual_success)
        self.assertIn('success_rows.append([InlineKeyboardButton(', manual_success)
        self.assertIn('success_rows.append([InlineKeyboardButton(', manual_success)
        self.assertIn('success_text = (', manual_success)
        self.assertIn("title_case(\"Get Invoice\")", manual_success)
        self.assertIn("title_case(\"Start Access\")", manual_success)

    def test_only_time_referral_sends_start_access_button(self):
        function = next(node for node in TREE.body
                        if isinstance(node, ast.AsyncFunctionDef)
                        and node.name == "process_successful_referral")
        source = ast.get_source_segment(SOURCE, function)
        self.assertIn('if reward_mode == "time" else None', source)
        self.assertIn('callback_data="referral_access_start"', source)
        self.assertIn('f"data.users.{referrer_id_str}.pending_referral_access_minutes": pending_access_minutes_expr', source)


if __name__ == "__main__":
    unittest.main()
