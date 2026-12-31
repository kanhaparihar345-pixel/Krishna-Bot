"""Regression tests for native Telegram Rich Message presentation routing."""

import ast
import asyncio
import html
import inspect
import re
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

from telegram import Chat, InlineKeyboardButton, InlineKeyboardMarkup, Message, MessageEntity
from telegram.ext import ExtBot


SOURCE = Path(__file__).resolve().parents[1] / "krishna.py"
TREE = ast.parse(SOURCE.read_text(encoding="utf-8"))
NODES = [
    node for node in TREE.body
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    and node.name in {"telegram_rich_grid_html", "RichGridBot"}
]
NAMESPACE = {
    "Optional": __import__("typing").Optional,
    "html": html,
    "inspect": inspect,
    "re": re,
    "datetime": datetime,
    "timezone": timezone,
    "InlineKeyboardMarkup": InlineKeyboardMarkup,
    "Chat": Chat,
    "Message": Message,
    "ExtBot": ExtBot,
}
exec(compile(ast.Module(body=NODES, type_ignores=[]), str(SOURCE), "exec"), NAMESPACE)
RichGridBot = NAMESPACE["RichGridBot"]
telegram_rich_grid_html = NAMESPACE["telegram_rich_grid_html"]


class RichMessagePresentationTests(unittest.TestCase):
    def test_html_content_links_custom_emoji_and_variables_are_preserved(self):
        source = (
            '<b>ᴍᴀɪɴ ᴍᴇɴᴜ</b>\n'
            '🔗 <a href="https://example.test/?code=abc&amp;x=1">Open</a>\n'
            '<tg-emoji emoji-id="123">🎁</tg-emoji> User: <code>{user_id}</code>'
        )
        result = telegram_rich_grid_html(source, "HTML")
        self.assertIn("<table bordered compact>", result)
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
            "<td><b>OTP:</b></td><td><code>123456</code></td>", result)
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
        self.assertIn("<table bordered compact>", result)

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
        self.assertEqual(data["rich_message"]["html"], "<table bordered compact><tr><td>Balance:</td><td>9</td></tr></table>")

    def test_send_without_inline_keyboard_keeps_existing_standard_path(self):
        bot = RichGridBot("123456:TEST")
        with patch.object(ExtBot, "send_message", new=AsyncMock(return_value="unchanged")) as send:
            result = asyncio.run(bot.send_message(42, "plain text"))
        self.assertEqual(result, "unchanged")
        send.assert_awaited_once_with(42, "plain text")


if __name__ == "__main__":
    unittest.main()
