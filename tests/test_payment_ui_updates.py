"""Regression tests for requested payment and UI follow-up changes."""

import ast
import asyncio
import re
import typing
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock


SOURCE_PATH = Path(__file__).resolve().parents[1] / "krishna.py"
SOURCE = SOURCE_PATH.read_text(encoding="utf-8")
TREE = ast.parse(SOURCE)


def function_node(name):
    for node in TREE.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return node
    raise AssertionError(f"Missing function {name}")


def function_source(name):
    return ast.get_source_segment(SOURCE, function_node(name))


class PaymentAndUiFollowUpTests(unittest.TestCase):
    def test_broadcast_progress_metrics_are_separate_rows(self):
        broadcast = function_node("run_broadcast_background")
        assignment = next(
            node for node in ast.walk(broadcast)
            if isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id == "progress_text"
                    for target in node.targets))
        text = eval(compile(ast.Expression(assignment.value), str(SOURCE_PATH), "eval"), {
            "sent_count": 235, "fail_count": 36, "remaining": 14038,
            "total_users": 14309, "progress_pct": 1, "send_speed": 13.2,
            "eta_text": "~1061s",
        })
        self.assertEqual(text.splitlines()[1:], [
            "✅ Sent: <b>235</b>", "❌ Failed: <b>36</b>",
            "⏳ Remaining: <b>14038</b>", "👥 Total: <b>14309</b>",
            "📊 Progress: <b>1%</b>", "🚀 Speed: <b>13.2/s</b>",
            "ETA: <b>~1061s</b>",
        ])
        self.assertNotIn(" · ", text)
        self.assertNotIn(" / ", text)

    def test_requested_payment_warnings_are_removed_from_both_qr_builders(self):
        manual = function_source("send_manual_deposit_prompt")
        automatic = function_source("send_deposit_qr_prompt")
        for builder in (manual, automatic):
            with self.subTest(builder=builder[:40]):
                self.assertNotIn("𝐏ᴀʏᴍᴇɴᴛ 𝐊ᴇ 𝐁ᴀᴀᴅ 𝐄ɴᴛᴇʀ 𝐔𝐓𝐑", builder)
                self.assertNotIn("𝐂ᴏᴍᴘʟᴇᴛᴇ 𝐏ᴀʏᴍᴇɴᴛ 𝐖ɪᴛʜɪɴ 𝐓ʜᴇ 𝐓ɪᴍᴇ 𝐋ɪᴍɪᴛ", builder)

    def test_number_dashboards_show_access_time_in_single_grid_and_multiple_modes(self):
        self.assertGreaterEqual(
            SOURCE.count('format_referral_access_remaining(user_id) or "0m"'), 6)
        self.assertGreaterEqual(SOURCE.count("fancy('Access Time:')"), 2)
        self.assertIn("<b>ᴀᴄᴄᴇss ᴛɪᴍᴇ:</b> {excess_time}", SOURCE)

    def test_successful_referral_count_is_a_standalone_full_width_row(self):
        prompt = function_source("build_referral_choice_prompt")
        self.assertIn('<!-- rich-full-row -->➤ {referral_count_text}', prompt)
        self.assertIn('fancy(referral_label)', prompt)
        self.assertIn('"Successful Referral" if successful_referral_count == 1', prompt)

    def test_referral_menu_has_no_photo_and_back_returns_to_main_menu(self):
        handler = function_source("button_handler")
        referral_branch = handler.split('elif data == "refer_menu":', 1)[1].split(
            'elif data == "server_menu":', 1)[0]
        self.assertNotIn("send_photo", referral_branch)
        self.assertIn("await safe_edit_message_html(query, refer_msg, refer_markup)", referral_branch)
        self.assertIn('<!-- rich-compact -->', function_source("build_referral_choice_prompt"))
        self.assertIn('InlineKeyboardButton(btn_fancy(title_case("Back")), callback_data="main_menu")',
                      function_source("build_referral_choice_prompt"))
        self.assertIn('callback_data="main_menu"',
                      function_source("build_referral_choice_prompt"))
        self.assertIn('if getattr(query.message, "photo", None):', handler)
        self.assertIn("is_callback=False", handler)

        main_menu = function_source("show_main_menu")
        self.assertIn('menu_cell_padding = "&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;"',
                      main_menu)

    def test_search_only_debits_eight_points_on_otp_unmask(self):
        search_connect = function_source("search_and_connect_device")
        self.assertNotIn("deduct_user_balance_async", search_connect)
        self.assertIn('active_copy["search_feature"] = True', search_connect)

        poller = function_source("background_sms_checker")
        self.assertIn("search_feature=is_search_feature", poller)
        self.assertIn('f"search-otp-unmask-session:{claim_session_key}"', poller)
        duplicate_claim_branch = poller.split(
            "claim_allowed, new_number_claim = await claim_user_otp_number", 1)[1].split(
                "# All OTPs in this session share one durable idempotency", 1)[0]
        self.assertIn(
            'if (not claim_allowed\n                                and not active_obj.get("search_feature")):',
            duplicate_claim_branch)
        self.assertIn("deliver_session_sms_notification", duplicate_claim_branch)
        self.assertIn('btn_fancy("Unmask OTP")', poller)
        self.assertIn('btn_fancy("Get OTP")', poller)
        self.assertIn('mask_number(raw_sim)', poller)

        handler = function_source("button_handler")
        unmask = handler.split('if data.startswith("unmask_otp:"):', 1)[1].split(
            'if data.startswith("direct_firebase_add:"):', 1)[0]
        self.assertIn('is_search_feature = bool(pending.get("search_feature"))', unmask)
        self.assertIn("cost_override=8 if is_search_feature else None", unmask)

        charge_helper = function_source("deduct_otp_event_once_async")
        self.assertIn("cost_override: Optional[int] = None", charge_helper)
        self.assertIn("get_otp_cost()", charge_helper)
        self.assertIn("user_id, otp_cost, require_sufficient_balance=True", charge_helper)

        search_prompt = handler.split('elif data == "search_prompt":', 1)[1].split(
            'elif data == "notifier_menu":', 1)[0]
        self.assertIn("8 𝐏ᴏɪɴᴛꜱ", search_prompt)
        self.assertIn("𝐎ɴʟʏ 𝐖ʜᴇɴ 𝐘ᴏᴜ 𝐔ɴᴍᴀsᴋ", search_prompt)

    def test_auto_payment_success_message_includes_verified_utr_reference(self):
        finish = function_source("_finish_deposit")
        self.assertIn("fancy('UTR / Payment Reference')", finish)
        self.assertIn("html.escape(payment_reference)", finish)

    def test_firebase_control_center_title_is_compact_without_copy_buttons(self):
        report = SOURCE.split("status_report = (", 1)[1].split(
            "\n    )\n    try:\n        keyboard", 1)[0]
        self.assertIn("fancy('Firebase Center')", report)
        self.assertNotIn('type="copy_text"', report)
        self.assertNotIn("type='copy_text'", report)

    def test_main_app_otp_and_stats_screens_keep_separate_stat_rows(self):
        main_menu = function_source("show_main_menu")
        apps_menu = function_source("render_apps_otp_menu")
        button_handler = function_source("button_handler")
        stats = button_handler.split('elif data == "show_stats":', 1)[1].split(
            'elif data == "number_history":', 1)[0]
        self.assertIn('fancy("Bot Stats:")', main_menu)
        self.assertIn("fancy('Your Access Time -')", main_menu)
        self.assertIn("fancy('Your Balance:')", main_menu)
        self.assertIn("fancy('Your Referrals:')", main_menu)
        self.assertIn("{current_bal}", main_menu)
        self.assertNotIn("{current_bal} | ", main_menu)
        self.assertIn("👇 | ", apps_menu)
        self.assertIn("Total Users:", stats)
        self.assertIn("Your OTPs:", stats)
        self.assertIn("Uptime:", stats)
        self.assertNotIn("{total_users_count} | ", stats)
        self.assertIn("{total_live_numbers}", stats)

    def test_leaderboard_has_live_participate_between_rewards_and_live_rows(self):
        board = function_source("_render_leaderboard")
        self.assertNotIn("Any Recharge Puts You On The Board!", board)
        participate = board.index('text += "<b>Live Participate</b>\\n"')
        live_rows = board.index('for row in snapshot["rows"][:3]:')
        self.assertLess(participate, live_rows)

    def test_cancellation_persists_only_the_owned_pending_request_atomically(self):
        calls = []

        class Collection:
            async def update_one(self, query, update):
                calls.append((query, update))
                return SimpleNamespace(matched_count=1)

        namespace = {
            "re": re,
            "col_deposits": Collection(),
            "log_error_metric": lambda _message: None,
        }
        node = function_node("persist_payment_request_cancellation")
        exec(compile(ast.Module(body=[node], type_ignores=[]), str(SOURCE_PATH), "exec"), namespace)
        self.assertTrue(asyncio.run(namespace["persist_payment_request_cancellation"](
            "M123ABC", 55, 1234.5)))
        query, update = calls[0]
        self.assertEqual(query["_id"], "deposit_requests")
        self.assertEqual(query["data.M123ABC.user_id"], 55)
        self.assertEqual(query["data.M123ABC.status"], "pending")
        self.assertEqual(update["$set"]["data.M123ABC.status"], "cancelled")
        self.assertEqual(update["$set"]["data.M123ABC.cancelled_at"], 1234.5)
        self.assertFalse(asyncio.run(namespace["persist_payment_request_cancellation"](
            "bad.request.id", 55, 1234.5)))
        self.assertEqual(len(calls), 1)

    def test_cancel_callback_acknowledges_before_provider_close_and_uses_atomic_save(self):
        handler = function_source("button_handler")
        cancel_branch = handler.split('if data.startswith("cancel_payment_"):', 1)[1].split(
            'if data == "referral_access_start":', 1)[0]
        self.assertIn("persist_payment_request_cancellation(", cancel_branch)
        self.assertNotIn('db_save_doc(col_deposits, "deposit_requests", deposit_requests)', cancel_branch)
        self.assertLess(
            cancel_branch.index('fancy("Payment session cancel ho gaya.")'),
            cancel_branch.index("await close_qr("))
        self.assertLess(
            cancel_branch.index("await query.edit_message_caption("),
            cancel_branch.index("await close_qr("))

    def test_qr_request_is_durable_before_the_cancel_button_is_sent(self):
        qr_builder = function_source("send_deposit_qr_prompt")
        registration = qr_builder.index("deposit_requests[request_id] = request_info")
        photo = qr_builder.index("await update.effective_message.reply_photo(")
        first_persist = qr_builder.index(
            "await _persist_deposit_request_patch(request_id, request_info)")
        self.assertLess(registration, first_persist)
        self.assertLess(first_persist, photo)
        self.assertIn('"message_id": None', qr_builder)
        self.assertIn("not previous_info.get(\"message_id\")", function_source("button_handler"))

    def test_deposit_heading_is_separate_and_fast_slow_buttons_are_vertical(self):
        handler = function_source("button_handler")
        self.assertIn("<!-- rich-full-row -->", handler)
        points_branch = handler.split('elif data == "deposit_points":', 1)[1].split(
            'elif data == "deposit_time":', 1)[0]
        self.assertIn(
            '[InlineKeyboardButton(deposit_button_label("Fast Deposit"), callback_data="deposit_auto")],\n'
            '                [InlineKeyboardButton(deposit_button_label("Slow Deposit"), callback_data="deposit_manual")],',
            points_branch,
        )

    def test_main_menu_is_widened_and_qr_instruction_is_compact(self):
        main_menu = function_source("show_main_menu")
        self.assertNotIn("fancy('Welcome:')", main_menu)
        self.assertNotIn("welcome_name", main_menu)
        self.assertIn('menu_cell_padding = "&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;"', main_menu)
        for builder_name in ("send_manual_deposit_prompt", "send_deposit_qr_prompt"):
            builder = function_source(builder_name)
            self.assertIn("𝐒ᴄᴀɴ 𝐐𝐑 𝐓ᴏ 𝐏ᴀʏ.", builder)
            self.assertNotIn("𝐒ᴄᴀɴ 𝐓ʜᴇ 𝐐𝐑 𝐂ᴏᴅᴇ 𝐀ɴᴅ", builder)

    def test_stats_heading_has_no_surrounding_emojis(self):
        handler = function_source("button_handler")
        stats = handler.split('elif data == "show_stats":', 1)[1].split(
            'elif data == "number_history":', 1)[0]
        title_line = next(
            line for line in stats.split("stats_msg = (", 1)[1].splitlines()
            if line.strip())
        self.assertIn("fancy('Krishna X Otps Stats')", title_line)
        self.assertNotIn("tg-emoji", title_line)

    def test_full_replacement_scan_requires_explicit_confirmation(self):
        handler = function_source("button_handler")
        prompt = handler.split('if data == "admin_zero_pool_rescan":', 1)[1].split(
            'if data == "admin_zero_pool_rescan_cancel":', 1)[0]
        self.assertIn('callback_data="admin_zero_pool_rescan_confirm"', prompt)
        self.assertIn('callback_data="admin_zero_pool_rescan_cancel"', prompt)
        self.assertNotIn("run_zero_pool_rescan_and_report", prompt)
        confirmed = handler.split(
            'if data == "admin_zero_pool_rescan_confirm":', 1)[1].split(
                'if data == "admin_fast_scan_devices":', 1)[0]
        self.assertIn("cancel_active_scan_for_zero_rescan", confirmed)
        self.assertIn("run_zero_pool_rescan_and_report", confirmed)

    def test_owner_history_filters_pinned_node_messages(self):
        history = function_source("owner_number_history_command")
        self.assertIn('"limitToLast": 50', history)
        self.assertIn("not is_firebase_pinned_message(entry)", history)

    def test_time_topup_supports_more_than_three_distinct_fixed_offers(self):
        namespace = {
            "Any": typing.Any,
            "List": typing.List,
            "Optional": typing.Optional,
            "DEFAULT_DEPOSIT_PRESET_AMOUNTS": (50, 100, 500),
            "MIN_DEPOSIT_PRESET_AMOUNT": 100,
            "MAX_DEPOSIT_AMOUNT": 100000,
            "MAX_DEPOSIT_PRESET_BUTTONS": 98,
            "MAX_TIME_DURATION_MINUTES": 8760 * 60,
            "bot_settings": {
                "deposit_preset_amounts": [100, 150, 300, 450],
                "time_topup_offer_minutes": [60, None, 180, 240],
            },
            "get_minimum_deposit_amount": lambda: 50,
            "get_time_topup_package_price": lambda: 100,
            "get_time_topup_package_minutes": lambda: 1440,
        }
        for helper_name in (
                "normalize_deposit_preset_amounts", "get_deposit_preset_amounts",
                "get_time_topup_offers", "get_time_topup_offer_assignments"):
            node = function_node(helper_name)
            exec(compile(ast.Module(body=[node], type_ignores=[]),
                         str(SOURCE_PATH), "exec"), namespace)

        self.assertEqual(
            namespace["normalize_deposit_preset_amounts"]([100, 150, 300, 450]),
            [100, 150, 300, 450])
        self.assertEqual(
            namespace["normalize_deposit_preset_amounts"]([100, 100, 300]),
            [50, 100, 500])
        self.assertEqual(namespace["get_time_topup_offers"](), [
            (100, 60), (300, 180), (450, 240)])
        self.assertEqual(namespace["get_time_topup_offer_assignments"](), [
            (100, 60), (150, None), (300, 180), (450, 240)])
        namespace["bot_settings"]["deposit_preset_amounts"] = [50, 100, 300]
        namespace["bot_settings"]["time_topup_offer_minutes"] = [60, 180, 240]
        self.assertEqual(namespace["get_time_topup_offers"](), [
            (100, 180), (300, 240)])
        self.assertEqual(namespace["get_time_topup_offer_assignments"](), [
            (100, 180), (300, 240)])

    def test_only_points_topup_keeps_other_amount_and_offer_count_is_variable(self):
        admin = function_source("button_handler")
        points_keyboard = function_source("build_deposit_amount_keyboard")
        time_menu = admin.split('elif data == "deposit_time":', 1)[1].split(
            'elif data.startswith("deposit_time_offer_"):', 1)[0]
        preset_prompt = admin.split('elif data == "admin_set_deposit_presets":', 1)[1].split(
            'elif data == "admin_cancel_deposit_presets":', 1)[0]

        self.assertIn('deposit_button_label("Other Amount")', points_keyboard)
        self.assertNotIn("Other Amount", time_menu)
        self.assertIn("for amount, minutes in time_offers", time_menu)
        self.assertIn("MAX_DEPOSIT_PRESET_BUTTONS", preset_prompt)
        self.assertNotIn("Exactly 3", preset_prompt)
        self.assertIn("Set Deposit + Time Buttons", preset_prompt)

    def test_searching_number_keeps_back_button_and_ignores_stale_search_updates(self):
        animation = function_source("start_number_search_animation")
        multiple = function_source("show_multiple_numbers_dashboard")
        single = function_source("show_device_dashboard")
        handler = function_source("button_handler")

        self.assertIn("callback_data=back_callback", animation)
        self.assertGreaterEqual(animation.count("search_keyboard"), 3)
        self.assertIn("number_search_request_is_current", animation)
        self.assertIn("back_callback", multiple)
        self.assertIn("number_search_request_is_current", multiple)
        self.assertIn("back_callback", single)
        self.assertIn("number_search_request_is_current", single)
        navigation = handler.split(
            'elif data in ["next_dev", "refresh", "multiple_next"]', 1)[1].split(
                'if data.startswith("resolve_ticket_")', 1)[0]
        self.assertIn("cancel_number_search_request(user_id)", navigation)
        self.assertIn("await stop_number_search_animation(user_id)", navigation)


if __name__ == "__main__":
    unittest.main()
