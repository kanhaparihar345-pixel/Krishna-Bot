"""Regression tests for requested payment and UI follow-up changes."""

import ast
import asyncio
import re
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

    def test_referral_menu_uses_photo_caption_and_back_returns_to_main_menu(self):
        handler = function_source("button_handler")
        referral_branch = handler.split('elif data == "refer_menu":', 1)[1].split(
            'elif data == "server_menu":', 1)[0]
        self.assertIn('photo="https://i.ibb.co/6JrDM3kD/file-1830.jpg"', referral_branch)
        self.assertIn("caption=refer_msg", referral_branch)
        self.assertIn("reply_markup=refer_markup", referral_branch)
        self.assertIn("await query.message.delete()", referral_branch)
        self.assertIn('if getattr(query.message, "photo", None):', handler)
        self.assertIn("is_callback=False", handler)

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
        self.assertIn('menu_cell_padding = "&nbsp;&nbsp;"', main_menu)
        for builder_name in ("send_manual_deposit_prompt", "send_deposit_qr_prompt"):
            builder = function_source(builder_name)
            self.assertIn("𝐒ᴄᴀɴ 𝐐𝐑 𝐓ᴏ 𝐏ᴀʏ.", builder)
            self.assertNotIn("𝐒ᴄᴀɴ 𝐓ʜᴇ 𝐐𝐑 𝐂ᴏᴅᴇ 𝐀ɴᴅ", builder)

    def test_owner_history_filters_pinned_node_messages(self):
        history = function_source("owner_number_history_command")
        self.assertIn('"limitToLast": 50', history)
        self.assertIn("not is_firebase_pinned_message(entry)", history)


if __name__ == "__main__":
    unittest.main()
