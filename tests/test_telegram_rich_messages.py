"""Regression tests for native Telegram Rich Message presentation routing."""

import ast
import asyncio
import html
import inspect
import json
import re
import unittest
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from unittest.mock import AsyncMock, patch

from telegram import Chat, InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto, Message, MessageEntity
from telegram.ext import ExtBot
from telegram.request import RequestData
from telegram.request._requestparameter import RequestParameter


SOURCE = Path(__file__).resolve().parents[1] / "krishna.py"
TREE = ast.parse(SOURCE.read_text(encoding="utf-8"))
NODES = [
    node for node in TREE.body
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    and node.name in {
        "telegram_copy_text_button", "telegram_rich_html_copy_buttons",
        "telegram_rich_grid_html", "broadcast_message_rich_html",
        "broadcast_message_is_explicit_rich_html", "telegram_copy_message_api",
        "RichGridBot",
    }
]
NAMESPACE = {
    "Any": __import__("typing").Any,
    "Optional": __import__("typing").Optional,
    "html": html,
    "json": json,
    "inspect": inspect,
    "re": re,
    "datetime": datetime,
    "timezone": timezone,
    "TelegramInlineKeyboardButton": InlineKeyboardButton,
    "InlineKeyboardMarkup": InlineKeyboardMarkup,
    "InputMediaPhoto": InputMediaPhoto,
    "RequestData": RequestData,
    "RequestParameter": RequestParameter,
    "Chat": Chat,
    "Message": Message,
    "ExtBot": ExtBot,
}
exec(compile(ast.Module(body=NODES, type_ignores=[]), str(SOURCE), "exec"), NAMESPACE)
RichGridBot = NAMESPACE["RichGridBot"]
telegram_rich_grid_html = NAMESPACE["telegram_rich_grid_html"]
telegram_copy_text_button = NAMESPACE["telegram_copy_text_button"]
telegram_rich_html_copy_buttons = NAMESPACE["telegram_rich_html_copy_buttons"]
broadcast_message_rich_html = NAMESPACE["broadcast_message_rich_html"]
broadcast_message_is_explicit_rich_html = NAMESPACE[
    "broadcast_message_is_explicit_rich_html"]
telegram_copy_message_api = NAMESPACE["telegram_copy_message_api"]


class RichMessagePresentationTests(unittest.TestCase):
    def test_broadcast_progress_renders_each_metric_in_its_own_table_row(self):
        broadcast = next(node for node in TREE.body
                         if isinstance(node, ast.AsyncFunctionDef)
                         and node.name == "run_broadcast_background")
        assignment = next(node for node in ast.walk(broadcast)
                          if isinstance(node, ast.Assign)
                          and any(isinstance(target, ast.Name)
                                  and target.id == "progress_text"
                                  for target in node.targets))
        text = eval(compile(ast.Expression(assignment.value), str(SOURCE), "eval"), {
            "sent_count": 235, "fail_count": 36, "remaining": 14038,
            "total_users": 14309, "progress_pct": 1, "send_speed": 13.2,
            "eta_text": "~1061s",
        })
        result = telegram_rich_grid_html(text, "HTML")
        self.assertEqual(result.count("<tr>"), 8)
        for label, value in (
                ("✅ Sent:", "235"), ("❌ Failed:", "36"),
                ("⏳ Remaining:", "14038"), ("👥 Total:", "14309"),
                ("📊 Progress:", "1%"), ("🚀 Speed:", "13.2/s"),
                ("ETA:", "~1061s")):
            self.assertIn(f"<tr><td>{label}</td><td><b>{value}</b></td></tr>", result)

    def test_compact_marker_reduces_only_the_opted_in_table_spacing(self):
        source = '<b>Refer &amp; Earn</b>\nReferrals: 5'
        compact = telegram_rich_grid_html('<!-- rich-compact -->' + source, "HTML")
        normal = telegram_rich_grid_html(source, "HTML")
        self.assertIn('<table bordered compact>', compact)
        self.assertNotIn('rich-compact', compact)
        self.assertIn('<b>Refer &amp; Earn</b>', compact)
        self.assertIn('<td>Referrals:</td><td>5</td>', compact)
        self.assertEqual(compact.replace('<table bordered compact>', '<table bordered>'), normal)

    def test_html_content_links_custom_emoji_and_variables_are_preserved(self):
        source = (
            '<b>ᴍᴀɪɴ ᴍᴇɴᴜ</b>\n'
            '🔗 <a href="https://example.test/?code=abc&amp;x=1">Open</a>\n'
            '<tg-emoji emoji-id="123">🎁</tg-emoji> User: <code>{user_id}</code>'
        )
        result = telegram_rich_grid_html(source, "HTML")
        self.assertIn("<table bordered>", result)
        self.assertNotIn("compact", result)
        self.assertIn('<a href="https://example.test/?code=abc&amp;x=1">Open</a>', result)
        self.assertIn('<tg-emoji emoji-id="123">🎁</tg-emoji>', result)
        self.assertIn("{user_id}", result)
        self.assertIn("colspan=\"2\"", result)

    def test_label_value_content_becomes_native_two_cell_rows(self):
        result = telegram_rich_grid_html("Status: Active\nBalance: ₹25", "HTML")
        self.assertIn("<td>Status:</td><td>Active</td>", result)
        self.assertIn("<td>Balance:</td><td>₹25</td>", result)
        self.assertEqual(result.count("<tr>"), 2)

    def test_formatted_label_and_value_use_separate_cells(self):
        result = telegram_rich_grid_html(
            "👤 <b>Name</b>: <b>Krishna</b>\n"
            "➡️ <b>Balance:</b> 173\n"
            "➡️ <b>Access Time -</b> 0m",
            "HTML",
        )
        self.assertIn("<td>👤 <b>Name</b>:</td><td><b>Krishna</b></td>", result)
        self.assertIn("<td>➡️ <b>Balance:</b></td><td>173</td>", result)
        self.assertIn("<td>➡️ <b>Access Time -</b></td><td>0m</td>", result)

    def test_custom_emoji_prefix_does_not_force_label_value_row_full_width(self):
        result = telegram_rich_grid_html(
            '<tg-emoji emoji-id="6262700906190475958">➡️</tg-emoji> '
            "<b>Balance:</b> 173",
            "HTML",
        )
        self.assertIn(
            '<td><tg-emoji emoji-id="6262700906190475958">➡️</tg-emoji> '
            "<b>Balance:</b></td><td>173</td>",
            result,
        )

    def test_bold_starting_otp_label_splits_but_inline_bold_sentence_stays_merged(self):
        result = telegram_rich_grid_html(
            "<b>OTP:</b> <code>123456</code>\n"
            "<b>OTP: 123456</b>",
            "HTML",
        )
        self.assertIn(
            '<td><b>OTP:</b></td><td><tg-button type="copy_text" text="123456">'
            '123456</tg-button></td>', result)
        self.assertIn(
            "<td colspan=\"2\"><b>OTP: 123456</b></td>", result)

    def test_side_by_side_balance_values_get_a_center_divider(self):
        result = telegram_rich_grid_html("Balance: 120 | Balance: 80", "HTML")
        self.assertIn("<td>Balance: 120</td><td>Balance: 80</td>", result)

    def test_long_paired_text_remains_a_merged_full_width_row(self):
        long_line = (
            "This is a long explanatory sentence on the left side | and this is "
            "another long explanatory sentence on the right side."
        )
        result = telegram_rich_grid_html(long_line, "HTML")
        self.assertIn(f"<td colspan=\"2\">{long_line}</td>", result)
        self.assertNotIn("<td>This is a long", result)

    def test_long_label_sentence_remains_a_merged_full_width_row(self):
        long_line = (
            "This is a deliberately long explanatory status line that should remain "
            "one full-width row: keep the entire description together."
        )
        result = telegram_rich_grid_html(long_line, "HTML")
        self.assertIn(f"<td colspan=\"2\">{long_line}</td>", result)
        self.assertNotIn("<td>This is</td>", result)

    def test_centered_heading_and_compact_newline_label_value_rows(self):
        result = telegram_rich_grid_html(
            "<b>Centered heading</b>\n"
            "<b>Balance:</b>\n170\n"
            "✅ <b>Server Name</b> Server 8\n"
            "👉 <b>Service:</b>General\n"
            "👉 <b>User:</b> <b>Sujan</b>\n"
            "<i>Page:</i>\n1/5",
            "HTML",
        )
        self.assertIn(
            '<td colspan="2" align="center"><b>Centered heading</b></td>', result)
        self.assertIn("<td><b>Balance:</b></td><td>170</td>", result)
        self.assertIn("<td>✅ <b>Server Name</b></td><td>Server 8</td>", result)
        self.assertIn("<td>👉 <b>Service:</b></td><td>General</td>", result)
        self.assertIn("<td>👉 <b>User:</b></td><td><b>Sujan</b></td>", result)
        self.assertIn("<td><i>Page:</i></td><td>1/5</td>", result)

    def test_service_yono_and_stats_active_are_separate_cells(self):
        result = telegram_rich_grid_html(
            "👉 <b>Service:Yono</b>\n"
            "✅ <b>Stats: Active</b> 🟢", "HTML")
        self.assertIn("<td>👉 <b>Service:</b></td><td><b>Yono</b></td>", result)
        self.assertIn("<td>✅ <b>Stats:</b></td><td><b>Active</b> 🟢</td>", result)

    def test_group_service_code_value_becomes_second_cell(self):
        result = telegram_rich_grid_html(
            '<tg-emoji emoji-id="123">👉</tg-emoji>𝐒ᴇʀᴠɪᴄᴇ:<code>General</code>',
            "HTML")
        self.assertIn(
            '<td><tg-emoji emoji-id="123">👉</tg-emoji>𝐒ᴇʀᴠɪᴄᴇ:</td>'
            '<td><code>General</code></td>',
            result)

    def test_bold_referral_link_label_pairs_with_its_url(self):
        result = telegram_rich_grid_html(
            '<tg-emoji emoji-id="123">⚡</tg-emoji> <b>+5 Points Link</b>\n'
            "<code>https://t.me/example?start=ref_12345</code>", "HTML")
        self.assertIn(
            '<td><tg-emoji emoji-id="123">⚡</tg-emoji> <b>+5 Points Link</b></td>'
            '<td><code>https://t.me/example?start=ref_12345</code></td>', result)

    def test_number_and_verification_code_copy_but_user_id_stays_plain(self):
        result = telegram_rich_grid_html(
            "<b>Number:</b> <code>123456789</code>\n"
            "<b>ID:</b> <code>9084229702</code>\n"
            "<b>OTP:</b> <code>123456</code>", "HTML")
        self.assertIn(
            '<td><b>Number:</b></td><td><tg-button type="copy_text" text="123456789">'
            '123456789</tg-button></td>', result)
        self.assertIn("<code>9084229702</code>", result)
        self.assertIn(
            '<tg-button type="copy_text" text="123456">123456</tg-button>', result)
        self.assertEqual(result.count('type="copy_text"'), 2)

    def test_non_number_value_in_number_row_does_not_get_copy_button(self):
        result = telegram_rich_grid_html(
            "<b>Number:</b> <code>NODE-12345</code>\n"
            "<b>Balance:</b> <code>123456789</code>", "HTML")
        self.assertIn("<code>NODE-12345</code>", result)
        self.assertIn("<code>123456789</code>", result)
        self.assertNotIn('type="copy_text"', result)

    def test_your_number_screen_copies_number_but_not_number_id(self):
        result = telegram_rich_grid_html(
            "👉 <b>𝐘ᴏᴜʀ 𝐍ᴜᴍʙᴇʀ</b>\n"
            "➡️ <b>𝐍ᴜᴍʙᴇʀ:</b> <code>+919876543210</code>\n"
            "➡️ <b>𝐍ᴜᴍʙᴇʀ 𝐈ᴅ:</b> <code>NODE-12345</code>", "HTML")
        self.assertIn(
            '<tg-button type="copy_text" text="+919876543210">+919876543210</tg-button>',
            result)
        self.assertIn("<code>NODE-12345</code>", result)
        self.assertEqual(result.count('type="copy_text"'), 1)

    def test_unlabelled_phone_number_lists_copy_but_timestamps_do_not(self):
        result = telegram_rich_grid_html(
            "1. <code>+919876543210</code> (WhatsApp)\n"
            "   <code>31-12-2026 11:13</code>", "HTML")
        self.assertIn(
            '<tg-button type="copy_text" text="+919876543210">+919876543210</tg-button>',
            result)
        self.assertIn("<code>31-12-2026 11:13</code>", result)
        self.assertEqual(result.count('type="copy_text"'), 1)

    def test_message_body_stays_normal_while_other_code_fields_stay_plain(self):
        sms = "Your verification code is 123456. Do not share it with anyone."
        result = telegram_rich_grid_html(
            "<b>Message:</b>\n"
            f"<code>{sms}</code>\n"
            "<b>Service:</b> <code>WhatsApp</code>\n"
            "<b>Sender:</b> <code>57273200</code>", "HTML")
        self.assertIn(f"<code>{sms}</code>", result)
        self.assertNotIn(f'<tg-button type="copy_text" text="{sms}">', result)
        self.assertIn("<code>WhatsApp</code>", result)
        self.assertIn("<code>57273200</code>", result)
        self.assertNotIn("📋", result)

    def test_group_alert_keeps_values_visible_and_copies_number_and_verification_code(self):
        sms = "Your WhatsApp verification code is 123456"
        result = telegram_rich_grid_html(
            '<b>🔔 New SMS Found 🔔</b>\n'
            '<b>👉 User:</b> Numaan Pasha\n'
            '<b>👉 ID:</b> <code>9084229702</code>\n'
            '👉𝐒ᴇʀᴠɪᴄᴇ:<code>WhatsApp</code>\n'
            '<b>✅ Server Name</b> Server 1\n'
            '🚨 <code>+919876543210</code>\n'
            '✉️ <code>57273200</code>\n'
            '🔜 <code>31-12-2026 11:13</code>\n'
            '<b>➡️ OTP:</b> <code>123456</code>\n'
            f'💬 <code>{sms}</code>', "HTML")
        self.assertIn("Numaan Pasha", result)
        self.assertIn("9084229702", result)
        self.assertIn("WhatsApp", result)
        self.assertIn("Server 1", result)
        self.assertIn("57273200", result)
        self.assertIn("31-12-2026 11:13", result)
        self.assertIn(
            '<tg-button type="copy_text" text="123456">123456</tg-button>', result)
        self.assertIn(
            '<tg-button type="copy_text" text="+919876543210">+919876543210</tg-button>',
            result)
        self.assertIn(f"<code>{sms}</code>", result)
        self.assertEqual(result.count('type="copy_text"'), 2)

    def test_verification_code_label_is_copyable(self):
        result = telegram_rich_grid_html(
            "<b>Verification Code:</b> <code>AB12CD</code>", "HTML")
        self.assertIn(
            '<tg-button type="copy_text" text="AB12CD">AB12CD</tg-button>', result)

    def test_copy_value_is_escaped_and_only_original_value_is_copied(self):
        result = telegram_rich_grid_html(
            '<b>OTP:</b> <code>A&amp;B"&lt;tag&gt;</code>', "HTML")
        self.assertIn(
            '<tg-button type="copy_text" text="A&amp;B&quot;&lt;tag&gt;">'
            'A&amp;B"&lt;tag&gt;</tg-button>', result)
        self.assertNotIn("<code>A&amp;B", result)

    def test_values_over_telegram_copy_limit_keep_original_code_format(self):
        value = "x" * 257
        result = telegram_rich_grid_html(f"Number: <code>{value}</code>", "HTML")
        self.assertIn(f"<code>{value}</code>", result)
        self.assertNotIn('type="copy_text"', result)

    def test_copy_helper_enforces_limit_and_only_converts_table_cells(self):
        self.assertIn('text="' + ("a" * 256) + '"',
                      telegram_copy_text_button("a" * 256))
        self.assertIsNone(telegram_copy_text_button("a" * 257))
        self.assertNotIn("📋", telegram_copy_text_button("123456789"))
        self.assertEqual(
            telegram_rich_html_copy_buttons("<pre><code>keep</code></pre>"),
            "<pre><code>keep</code></pre>")

    def test_number_and_leaderboard_screens_keep_compact_table_padding(self):
        number_result = telegram_rich_grid_html(
            '<tg-emoji emoji-id="6262736541534131955">👉</tg-emoji> '
            "<b>Your Number</b>", "HTML")
        leaderboard_result = telegram_rich_grid_html(
            "<b>Weekly 𝐋ᴇᴀᴅᴇʀʙᴏᴀʀᴅ</b>", "HTML")
        self.assertIn("<table bordered compact>", number_result)
        self.assertIn("<table bordered compact>", leaderboard_result)

    def test_unicode_borders_dividers_and_blank_lines_are_removed(self):
        source = (
            "┌──────────────────────┐\n\n"
            "━━━━━━━━━━━━━━━━━━━━━━\n\n"
            "┃ 👉 𝐘ᴏᴜʀ 𝐍ᴜᴍʙᴇʀ ┃ ✅\n\n"
            "━━━━━━━━━━━━━━━━━━━━━━\n"
        )
        result = telegram_rich_grid_html(source, None)
        self.assertEqual(result.count("<table"), 1)
        self.assertEqual(result.count("<tr>"), 1)
        self.assertIn("👉 𝐘ᴏᴜʀ 𝐍ᴜᴍʙᴇʀ  ✅", result)
        for divider in ("┌", "┐", "┃", "━", "&nbsp;"):
            self.assertNotIn(divider, result)

    def test_framed_search_heading_keeps_only_the_inner_title(self):
        source = "╭━━━「 𝐒ᴇᴀʀᴄʜ 🛡 𝐑ᴇǫᴜᴇꜱᴛ 」━━━╮\n╰━━━━━━━━━━━━━━━━━━━━╯"
        result = telegram_rich_grid_html(source, None)
        self.assertIn("「 𝐒ᴇᴀʀᴄʜ 🛡 𝐑ᴇǫᴜᴇꜱᴛ 」", result)
        self.assertNotIn("╭", result)
        self.assertNotIn("╯", result)
        self.assertNotIn("━", result)
        self.assertEqual(result.count("<tr>"), 1)

    def test_multiline_html_keeps_formatting_without_blank_or_separator_rows(self):
        result = telegram_rich_grid_html(
            "<b>Title\n━━━━━━━━━━━━\nBody</b>", "HTML")
        self.assertEqual(result.count("<table"), 1)
        self.assertEqual(result.count("<tr>"), 1)
        self.assertIn("<b>Title\nBody</b>", result)
        self.assertNotIn("━", result)
        self.assertIn("<table bordered>", result)
        self.assertNotIn("compact", result)

    def test_multiline_sms_body_does_not_collapse_notification_rows(self):
        source = (
            "<b>🔔 New SMS Found 🔔</b>\n"
            "<b>👉 User:</b> Nandan\n"
            "<b>👉 ID:</b> <code>9084229702</code>\n"
            "👉<b>Service:</b> <code>General</code>\n"
            "<b>✅ Server Name</b> Server 8\n"
            "🚨 <code>+919876543210</code>\n"
            "✉️ <code>57273200</code>\n"
            "🔜 <code>31-12-2026 11:13</code>\n"
            "<b>➡️ OTP:</b> <code>123456</code>\n"
            "💬 <code>first SMS line\nsecond SMS line</code>"
        )
        result = telegram_rich_grid_html(source, "HTML")
        self.assertEqual(result.count("<tr>"), 10)
        self.assertIn("<td><b>👉 User:</b></td><td>Nandan</td>", result)
        self.assertIn("<td><b>✅ Server Name</b></td><td>Server 8</td>", result)
        self.assertIn(
            "<td colspan=\"2\">💬 <code>first SMS line\nsecond SMS line</code></td>",
            result)

    def test_linked_user_and_compact_service_still_split_into_field_cells(self):
        result = telegram_rich_grid_html(
            '<tg-emoji emoji-id="1">👉</tg-emoji> <b>User:</b> '
            '<a href="tg://user?id=123">Nandan</a>\n'
            '<tg-emoji emoji-id="2">👉</tg-emoji><b>Service:</b><code>General</code>',
            "HTML",
        )
        self.assertIn(
            '<td><tg-emoji emoji-id="1">👉</tg-emoji> <b>User:</b></td>'
            '<td><a href="tg://user?id=123">Nandan</a></td>',
            result,
        )
        self.assertIn(
            '<td><tg-emoji emoji-id="2">👉</tg-emoji><b>Service:</b></td>'
            '<td><code>General</code></td>',
            result,
        )

    def test_rich_full_row_marker_keeps_deposit_heading_on_its_own_row(self):
        result = telegram_rich_grid_html(
            '<!-- rich-full-row --><b>Choose Your Preferred Bonus Type:</b>\n'
            '➡️ Points Access',
            "HTML",
        )
        self.assertIn(
            '<tr><td colspan="2"><b>Choose Your Preferred Bonus Type:</b></td></tr>',
            result,
        )
        self.assertIn('<tr><td colspan="2">➡️ Points Access</td></tr>', result)

    def test_successful_referral_count_uses_one_full_width_row(self):
        source = '<!-- rich-full-row -->➤ 𝟏 <b>𝐒ᴜᴄᴄᴇꜱꜱғᴜʟ 𝐑ᴇғᴇʀʀᴀʟ</b>'
        result = telegram_rich_grid_html(source, "HTML")
        self.assertIn(
            '<tr><td colspan="2">➤ 𝟏 <b>𝐒ᴜᴄᴄᴇꜱꜱғᴜʟ 𝐑ᴇғᴇʀʀᴀʟ</b></td></tr>',
            result)
        self.assertNotIn("<td>➤", result)

    def test_plain_dynamic_text_is_escaped_without_losing_value(self):
        result = telegram_rich_grid_html("Value < 5 & user={id}", None)
        self.assertIn("Value &lt; 5 &amp; user={id}", result)

    def test_legacy_markdown_formatting_is_converted(self):
        result = telegram_rich_grid_html("*Title* [Open](https://example.test)", "Markdown")
        self.assertIn("<b>Title</b>", result)
        self.assertIn('<a href="https://example.test">Open</a>', result)

    def test_message_entities_keep_bold_and_clickable_url_formatting(self):
        text = "Bold Open"
        entities = [
            MessageEntity("bold", offset=0, length=4),
            MessageEntity("text_link", offset=5, length=4, url="https://example.test"),
        ]
        result = telegram_rich_grid_html(text, None, entities)
        self.assertIn("<b>Bold</b>", result)
        self.assertIn('<a href="https://example.test">Open</a>', result)

    def test_send_rich_payload_keeps_original_inline_keyboard_object(self):
        bot = RichGridBot("123456:TEST")
        markup = InlineKeyboardMarkup([[InlineKeyboardButton("Keep", callback_data="keep")]])
        bot._post = AsyncMock(return_value={
            "message_id": 5, "date": 1700000000,
            "chat": {"id": 42, "type": "private"},
        })
        message = asyncio.run(bot.send_message(
            42, "<b>Menu</b>\nBalance: 9", parse_mode="HTML", reply_markup=markup))
        bot._post.assert_awaited_once()
        endpoint, data = bot._post.await_args.args[:2]
        self.assertEqual(endpoint, "sendRichMessage")
        self.assertEqual(data["reply_markup"], markup)
        self.assertEqual(data["rich_message"]["html"], telegram_rich_grid_html(
            "<b>Menu</b>\nBalance: 9", "HTML"))
        self.assertEqual(message.message_id, 5)

    def test_send_message_embeds_copy_button_and_leaves_keyboard_untouched(self):
        bot = RichGridBot("123456:TEST")
        original = InlineKeyboardButton("Existing", callback_data="same")
        markup = InlineKeyboardMarkup([[original]])
        bot._post = AsyncMock(return_value={
            "message_id": 6, "date": 1700000000,
            "chat": {"id": 42, "type": "private"},
        })
        asyncio.run(bot.send_message(
            42, '<b>Number:</b> <code>+1 (234) 567-8901</code>',
            parse_mode="HTML", reply_markup=markup))
        data = bot._post.await_args.args[1]
        self.assertIs(data["reply_markup"], markup)
        self.assertEqual(len(data["reply_markup"].inline_keyboard), 1)
        self.assertIn(
            '<tg-button type="copy_text" text="+1 (234) 567-8901">'
            '+1 (234) 567-8901</tg-button>', data["rich_message"]["html"])

    def test_copy_button_without_inline_keyboard_uses_rich_message_api(self):
        bot = RichGridBot("123456:TEST")
        bot._post = AsyncMock(return_value={
            "message_id": 7, "date": 1700000000,
            "chat": {"id": 42, "type": "private"},
        })
        asyncio.run(bot.send_message(
            42, '<b>OTP:</b> <tg-button type="copy_text" text="123456">123456</tg-button>',
            parse_mode="HTML"))
        bot._post.assert_awaited_once()
        endpoint, data = bot._post.await_args.args[:2]
        self.assertEqual(endpoint, "sendRichMessage")
        self.assertIn('<tg-button type="copy_text" text="123456">123456</tg-button>',
                      data["rich_message"]["html"])

    def test_native_rich_html_can_be_extracted_for_broadcast_fallback(self):
        message = type("Incoming", (), {
            "api_kwargs": {"rich_message": {"html": "<table bordered><tr><td>A</td></tr></table>"}}
        })()
        self.assertEqual(
            broadcast_message_rich_html(message),
            "<table bordered><tr><td>A</td></tr></table>")

    def test_json_encoded_rich_message_html_is_extracted(self):
        message = type("Incoming", (), {
            "api_kwargs": {"rich_message": json.dumps({
                "html": "<table bordered><tr><td>Rich</td></tr></table>"})}
        })()
        self.assertEqual(
            broadcast_message_rich_html(message),
            "<table bordered><tr><td>Rich</td></tr></table>")

    def test_raw_rich_message_payload_is_extracted_from_to_dict(self):
        message = type("Incoming", (), {
            "to_dict": lambda self: {"rich_message": {
                "html": "<table bordered><tr><td>Payload</td></tr></table>"}}
        })()
        self.assertEqual(
            broadcast_message_rich_html(message),
            "<table bordered><tr><td>Payload</td></tr></table>")

    def test_table_markup_in_text_or_caption_is_preserved_for_broadcast(self):
        for field in ("text", "caption"):
            with self.subTest(field=field):
                message = type("Incoming", (), {
                    field: "<table bordered><tr><td>Table</td></tr></table>"
                })()
                self.assertEqual(
                    broadcast_message_rich_html(message),
                    "<table bordered><tr><td>Table</td></tr></table>")

    def test_native_rich_table_is_copied_but_explicit_html_uses_rich_sender(self):
        native = type("Incoming", (), {
            "api_kwargs": {"rich_message": {"html": "<table bordered><tr><td>A</td></tr></table>"}}
        })()
        supplied_html = type("Incoming", (), {
            "text": "<table bordered><tr><td>A</td></tr></table>"
        })()
        self.assertFalse(broadcast_message_is_explicit_rich_html(native))
        self.assertTrue(broadcast_message_is_explicit_rich_html(supplied_html))

    def test_admin_preview_copies_original_native_table_before_confirmation(self):
        handler = next(
            node for node in TREE.body
            if isinstance(node, ast.AsyncFunctionDef)
            and node.name == "handle_incoming_text_or_file")
        handler_source = ast.get_source_segment(SOURCE.read_text(encoding="utf-8"), handler)
        preview_section = handler_source.split(
            'if user_id in user_search_state and user_search_state.get(user_id) == "waiting_broadcast_msg":',
            1)[1].split(
                'if user_search_state.get(user_id) == "waiting_broadcast_confirmation":',
                1)[0]
        self.assertIn("await telegram_copy_message_api(", preview_section)
        self.assertIn("from_chat_id=int(message.chat_id)", preview_section)
        self.assertIn("message_id=int(message.message_id)", preview_section)
        self.assertIn("await context.bot.send_rich_message(", preview_section)
        self.assertLess(
            preview_section.index("if is_rich_table:"),
            preview_section.index('user_search_state[user_id] = "waiting_broadcast_confirmation"'))

    def test_copy_helper_posts_exact_telegram_copy_message_payload(self):
        bot = type("Bot", (), {"_post": AsyncMock(return_value={"message_id": 33})})()
        result = asyncio.run(telegram_copy_message_api(
            bot, chat_id=77, from_chat_id=-1001234, message_id=22))
        self.assertEqual(result, {"message_id": 33})
        bot._post.assert_awaited_once_with("copyMessage", {
            "chat_id": 77, "from_chat_id": -1001234, "message_id": 22,
        })

    def test_table_broadcast_uses_copy_message_unless_html_was_supplied(self):
        worker = next(
            node for node in TREE.body
            if isinstance(node, ast.AsyncFunctionDef)
            and node.name == "run_broadcast_background")
        worker_source = ast.get_source_segment(SOURCE.read_text(encoding="utf-8"), worker)
        primary_sender = worker_source.split(
            "async def send_primary() -> None:", 1)[1].split("\n\n                try:", 1)[0]
        self.assertIn("if source_is_rich_table and source_rich_html_supplied:", primary_sender)
        self.assertIn("await bot.send_rich_message(", primary_sender)
        self.assertIn("await send_primary()", worker_source)
        self.assertIn("await copy_source()", primary_sender)
        self.assertIn("if source_is_rich_table and not delivered:", worker_source)
        self.assertIn("source_rich_html_supplied", worker_source)

    def test_qr_photo_caption_uses_native_table_and_keeps_keyboard(self):
        bot = RichGridBot("123456:TEST")
        markup = InlineKeyboardMarkup([[InlineKeyboardButton("Keep", callback_data="keep")]])
        request_post = AsyncMock(return_value={
            "message_id": 8, "date": 1700000000,
            "chat": {"id": 42, "type": "private"},
        })
        bot._request[1].post = request_post
        photo = BytesIO(b"qr-image-bytes")
        photo.name = "qr.png"
        message = asyncio.run(bot.send_photo(
            42, photo=photo, caption="<b>UPI:</b> merchant@upi",
            parse_mode="HTML", reply_markup=markup))
        request_post.assert_awaited_once()
        request = request_post.await_args.kwargs["request_data"]
        rich_message = json.loads(request.json_parameters["rich_message"])
        self.assertEqual(request_post.await_args.kwargs["url"].rsplit("/", 1)[-1], "sendRichMessage")
        self.assertEqual(rich_message["media"][0]["id"], "qr_photo")
        self.assertIn('<img src="tg://photo?id=qr_photo"/>', rich_message["html"])
        self.assertIn("<td><b>UPI:</b></td><td>merchant@upi</td>", rich_message["html"])
        self.assertEqual(request.parameters["reply_markup"], markup.to_dict())
        self.assertTrue(request.multipart_data)
        self.assertEqual(message.message_id, 8)

    def test_edit_uses_rich_message_and_preserves_keyboard(self):
        bot = RichGridBot("123456:TEST")
        markup = InlineKeyboardMarkup([[InlineKeyboardButton("Keep", callback_data="keep")]])
        bot._post = AsyncMock(return_value=True)
        result = asyncio.run(bot.edit_message_text(
            "Balance: 9", chat_id=42, message_id=7, parse_mode="HTML",
            reply_markup=markup))
        endpoint, data = bot._post.await_args.args[:2]
        self.assertEqual(endpoint, "editMessageText")
        self.assertEqual(result, True)
        self.assertEqual(data["reply_markup"], markup)
        self.assertEqual(data["rich_message"]["html"], "<table bordered><tr><td>Balance:</td><td>9</td></tr></table>")

    def test_edit_message_embeds_copy_button_and_leaves_keyboard_untouched(self):
        bot = RichGridBot("123456:TEST")
        markup = InlineKeyboardMarkup([[InlineKeyboardButton("Keep", callback_data="keep")]])
        bot._post = AsyncMock(return_value=True)
        asyncio.run(bot.edit_message_text(
            '<b>Number:</b> <code>9876543210</code>', chat_id=42, message_id=7,
            parse_mode="HTML", reply_markup=markup))
        data = bot._post.await_args.args[1]
        self.assertIs(data["reply_markup"], markup)
        self.assertEqual(len(data["reply_markup"].inline_keyboard), 1)
        self.assertIn(
            '<tg-button type="copy_text" text="9876543210">9876543210</tg-button>',
            data["rich_message"]["html"])

    def test_rich_broadcast_fallback_sends_native_html_and_keyboard(self):
        bot = RichGridBot("123456:TEST")
        markup = InlineKeyboardMarkup([[InlineKeyboardButton("Keep", callback_data="keep")]])
        bot._post = AsyncMock(return_value={
            "message_id": 9, "date": 1700000000,
            "chat": {"id": 42, "type": "private"},
        })
        asyncio.run(bot.send_rich_message(
            chat_id=42,
            rich_html="<table bordered><tr><td>ID</td><td><code>123456789</code></td></tr></table>",
            reply_markup=markup))
        endpoint, data = bot._post.await_args.args[:2]
        self.assertEqual(endpoint, "sendRichMessage")
        self.assertEqual(data["rich_message"]["html"],
                         '<table bordered><tr><td>ID</td><td><code>123456789</code></td></tr></table>')
        self.assertEqual(data["reply_markup"], markup)

    def test_send_without_inline_keyboard_keeps_existing_standard_path(self):
        bot = RichGridBot("123456:TEST")
        with patch.object(ExtBot, "send_message", new=AsyncMock(return_value="unchanged")) as send:
            result = asyncio.run(bot.send_message(42, "plain text"))
        self.assertEqual(result, "unchanged")
        send.assert_awaited_once_with(42, "plain text")


if __name__ == "__main__":
    unittest.main()
