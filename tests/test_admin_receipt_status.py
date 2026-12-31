"""Receipt-review status regressions without importing the bot or its secrets."""

import ast
import asyncio
import html
import re
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, Optional
from unittest.mock import AsyncMock, Mock

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto
from telegram.request._requestparameter import RequestParameter


SOURCE_PATH = Path(__file__).resolve().parents[1] / "krishna.py"
SOURCE = SOURCE_PATH.read_text(encoding="utf-8")
TREE = ast.parse(SOURCE)
HELPERS = (
    "admin_receipt_status_label", "build_admin_receipt_caption",
    "build_admin_receipt_keyboard", "update_admin_receipt_status",
    "manual_deposit_action_allowed", "is_fast_receipt_manual_review",
)
REQUEST_ID = "RECEIPT-123"
BASE_CAPTION = (
    '<b>Manual Deposit Approval Required</b>\n'
    '<a href="tg://user?id=41">Alice &amp; Bob</a>\n'
    'UTR: <code>UTR12345678</code>'
)


def function_node(name):
    matches = [node for node in TREE.body
               if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
               and node.name == name]
    if len(matches) != 1:
        raise AssertionError(f"Expected one top-level function {name}; found {len(matches)}")
    return matches[0]


def function_source(name):
    return ast.get_source_segment(SOURCE, function_node(name))


def calls_named(node, name):
    return [call for call in ast.walk(node)
            if isinstance(call, ast.Call)
            and isinstance(call.func, ast.Name) and call.func.id == name]


def find_branch(function_name, marker):
    for node in ast.walk(function_node(function_name)):
        if isinstance(node, ast.If) and any(
                isinstance(part, ast.Constant) and part.value == marker
                for part in ast.walk(node.test)):
            return node
    raise AssertionError(f"Missing {marker!r} branch in {function_name}")


def branch_body(branch):
    # Exclude the following elif branches: they are not part of this flow.
    return ast.Module(body=branch.body, type_ignores=[])


class FakeRichGridBot:
    """Only an isinstance marker and mocked transport; no bot runtime setup."""

    def __init__(self):
        self._post = AsyncMock(return_value=True)
        self.edit_message_caption = AsyncMock(return_value=True)
        self.send_photo = AsyncMock()
        self.send_message = AsyncMock()


def load_helpers():
    namespace = {
        "Any": Any, "Dict": Dict, "Optional": Optional,
        "html": html, "re": re,
        "InlineKeyboardButton": InlineKeyboardButton,
        "InlineKeyboardMarkup": InlineKeyboardMarkup,
        "InputMediaPhoto": InputMediaPhoto,
        "RequestParameter": RequestParameter,
        "RichGridBot": FakeRichGridBot,
        "telegram_rich_grid_html": Mock(side_effect=lambda caption, *_args, **_kwargs:
                                         "<table>" + caption + "</table>"),
        "_analytics_payment_mode": lambda info: info.get("mode", "autopay"),
        "_persist_deposit_request_patch": AsyncMock(return_value=True),
        "logger": Mock(),
    }
    module = ast.Module(body=[function_node(name) for name in HELPERS], type_ignores=[])
    exec(compile(ast.fix_missing_locations(module), str(SOURCE_PATH), "exec"), namespace)
    return namespace


def receipt(**overrides):
    info = {
        "mode": "manual", "status": "awaiting_approval", "user_id": 41,
        "amount": 100, "utr": "UTR12345678", "screenshot_file_id": "receipt-photo-id",
        "owner_review_chat_id": 9001, "owner_review_message_id": 82,
        "owner_review_caption": BASE_CAPTION,
    }
    info.update(overrides)
    return info


def buttons(markup):
    return [button for row in markup.inline_keyboard for button in row]


class AdminReceiptPresentationTests(unittest.TestCase):
    def setUp(self):
        self.ns = load_helpers()

    def test_labels_default_processing_failed_and_untrusted_approval_state(self):
        label = self.ns["admin_receipt_status_label"]
        cases = ((None, "Not Approved"), ("processing", "Processing"),
                 ("failed", "Failed"), ("approved", "Not Approved"),
                 ("rejected", "Not Approved"), ("unknown", "Not Approved"))
        for state, expected in cases:
            with self.subTest(state=state):
                self.assertEqual(label(receipt(), state), expected)
                self.assertEqual(label(receipt(admin_receipt_review_state=state)), expected)
        self.assertEqual(label({}), "Not Approved")

    def test_only_paid_is_approved_and_terminal_status_overrides_review_state(self):
        label = self.ns["admin_receipt_status_label"]
        for status, expected in (("paid", "Approved"), ("rejected", "Rejected")):
            for state in (None, "processing", "failed", "approved"):
                with self.subTest(status=status, state=state):
                    self.assertEqual(label(receipt(status=status,
                        admin_receipt_review_state="processing"), state), expected)
        for status in ("pending", "awaiting_approval", "expired", "cancelled", "failed"):
            with self.subTest(status=status):
                self.assertNotEqual(label(receipt(status=status), "approved"), "Approved")

    def test_explicit_review_state_overrides_stored_nonterminal_state(self):
        self.assertEqual(self.ns["admin_receipt_status_label"](
            receipt(admin_receipt_review_state="failed"), "processing"), "Processing")

    def test_initial_caption_has_one_status_row_and_preserves_html(self):
        result = self.ns["build_admin_receipt_caption"](BASE_CAPTION, receipt())
        self.assertEqual(result, BASE_CAPTION + "\n\n<b>Status:</b> Not Approved")
        self.assertNotIn("&amp;amp;", result)

    def test_repeated_caption_updates_replace_status_detail_instead_of_stacking(self):
        build = self.ns["build_admin_receipt_caption"]
        caption = build(BASE_CAPTION, receipt(), "failed", "old failure")
        caption = build(caption, receipt(), "processing", "new detail")
        caption = build(caption, receipt(status="paid"))
        self.assertEqual(caption.count("<b>Status:</b>"), 1)
        self.assertTrue(caption.endswith("<b>Status:</b> Approved"))
        self.assertNotIn("old failure", caption)
        self.assertNotIn("new detail", caption)
        self.assertNotIn("Status Detail:", caption)
        self.assertTrue(caption.startswith(BASE_CAPTION))
        self.assertEqual(build(caption, receipt(status="paid")), caption)

    def test_legacy_terminal_and_processing_suffixes_are_removed(self):
        for suffix in ("⏳ PROCESSING...", "✅ APPROVED", "❌ REJECTED", "⚠️ CREDIT FAILED",
                       "⚠️ UTR MISSING — CREDIT NOT APPLIED",
                       "⚠️ APPROVAL NOT SAVED — CREDIT NOT APPLIED"):
            with self.subTest(suffix=suffix):
                result = self.ns["build_admin_receipt_caption"](
                    BASE_CAPTION + "\n\n" + suffix, receipt(), "failed")
                self.assertEqual(result, BASE_CAPTION + "\n\n<b>Status:</b> Failed")

    def test_detail_is_html_escaped_and_old_rows_are_removed(self):
        dirty_caption = (BASE_CAPTION + "\n\n<b>Status:</b> Processing\n"
                         "<b>Status Detail:</b> obsolete detail")
        detail = '<script>alert("x")</script> & credit < pending'
        result = self.ns["build_admin_receipt_caption"](
            dirty_caption, receipt(), "failed", detail)
        self.assertEqual(result.count("<b>Status:</b>"), 1)
        self.assertEqual(result.count("<b>Status Detail:</b>"), 1)
        self.assertIn(html.escape(detail), result)
        self.assertNotIn("<script>", result)
        self.assertNotIn("obsolete detail", result)
        self.assertIn(BASE_CAPTION, result)

    def test_status_button_and_eligible_manual_and_auto_actions(self):
        for mode in ("manual", "autopay"):
            for state, label in ((None, "Not Approved"), ("failed", "Failed")):
                with self.subTest(mode=mode, state=state):
                    markup = self.ns["build_admin_receipt_keyboard"](
                        REQUEST_ID, receipt(mode=mode, verification_failures=1), state)
                    self.assertIsInstance(markup, InlineKeyboardMarkup)
                    self.assertEqual(len(markup.inline_keyboard[0]), 1)
                    self.assertEqual(markup.inline_keyboard[0][0].text, f"Status: {label}")
                    self.assertEqual([b.callback_data for b in buttons(markup)], [
                        f"admin_receipt_status_{REQUEST_ID}",
                        f"manual_approve_{REQUEST_ID}", f"manual_reject_{REQUEST_ID}"])

    def test_processing_and_terminal_keyboards_have_only_status_button(self):
        cases = ((receipt(), "processing", "Processing"),
                 (receipt(admin_receipt_review_state="processing"), None, "Processing"),
                 (receipt(status="paid"), "failed", "Approved"),
                 (receipt(status="rejected"), "processing", "Rejected"))
        for info, state, label in cases:
            with self.subTest(status=info["status"], state=state):
                markup = self.ns["build_admin_receipt_keyboard"](REQUEST_ID, info, state)
                self.assertEqual(len(buttons(markup)), 1)
                self.assertEqual(buttons(markup)[0].text, f"Status: {label}")
                self.assertEqual(buttons(markup)[0].callback_data,
                                 f"admin_receipt_status_{REQUEST_ID}")

    def test_ineligible_auto_receipt_cannot_gain_action_buttons(self):
        for overrides in ({"verification_failures": 0}, {"screenshot_file_id": ""},
                          {"utr": ""}, {"status": "pending"}):
            with self.subTest(overrides=overrides):
                info = receipt(mode="autopay", verification_failures=1)
                info.update(overrides)
                markup = self.ns["build_admin_receipt_keyboard"](REQUEST_ID, info)
                self.assertEqual(len(buttons(markup)), 1)


class AdminReceiptUpdateTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.ns = load_helpers()
        self.bot = SimpleNamespace(edit_message_caption=AsyncMock(return_value=True),
                                   send_photo=AsyncMock(), send_message=AsyncMock(),
                                   _post=AsyncMock())
        self.update_status = self.ns["update_admin_receipt_status"]
        self.persist = self.ns["_persist_deposit_request_patch"]

    def assert_no_new_message(self, bot=None):
        bot = bot or self.bot
        bot.send_photo.assert_not_awaited()
        bot.send_message.assert_not_awaited()

    async def test_native_edit_uses_persisted_receipt_identity_and_stores_review_state(self):
        info = receipt()
        await self.update_status(self.bot, REQUEST_ID, info, "processing", "Review underway")
        self.bot.edit_message_caption.assert_awaited_once()
        edit = self.bot.edit_message_caption.await_args.kwargs
        self.assertEqual((edit["chat_id"], edit["message_id"]), (9001, 82))
        self.assertEqual(edit["parse_mode"], "HTML")
        self.assertIn(BASE_CAPTION, edit["caption"])
        self.assertIn("<b>Status:</b> Processing", edit["caption"])
        self.assertEqual(len(buttons(edit["reply_markup"])), 1)
        self.assertEqual(info["admin_receipt_review_state"], "processing")
        self.assertEqual(info["admin_receipt_review_detail"], "Review underway")
        self.assertEqual(info["owner_review_caption"], BASE_CAPTION)
        self.persist.assert_awaited_once_with(REQUEST_ID, info)
        self.bot._post.assert_not_awaited()
        self.assert_no_new_message()

    async def test_query_identity_and_caption_html_backfill_old_receipts(self):
        info = receipt()
        for key in ("owner_review_chat_id", "owner_review_message_id", "owner_review_caption"):
            info.pop(key)
        message = SimpleNamespace(chat_id=711, message_id=922,
                                  caption_html=BASE_CAPTION, caption="plain fallback")
        query = SimpleNamespace(message=message)
        await self.update_status(self.bot, REQUEST_ID, info, "failed", query=query)
        edit = self.bot.edit_message_caption.await_args.kwargs
        self.assertEqual((edit["chat_id"], edit["message_id"]), (711, 922))
        self.assertIn(BASE_CAPTION, edit["caption"])
        self.assertNotIn("plain fallback", edit["caption"])
        self.assertEqual(info["owner_review_caption"], BASE_CAPTION)
        self.assertEqual(info["owner_review_chat_id"], 711)
        self.assertEqual(info["owner_review_message_id"], 922)
        self.persist.assert_awaited_once_with(REQUEST_ID, info)
        self.assert_no_new_message()

    async def test_stored_receipt_identity_is_not_replaced_by_unrelated_query_message(self):
        info = receipt()
        query = SimpleNamespace(message=SimpleNamespace(
            chat_id=7000, message_id=99, caption_html="Unrelated message"))
        await self.update_status(self.bot, REQUEST_ID, info, "processing", query=query)
        edit = self.bot.edit_message_caption.await_args.kwargs
        self.assertEqual((edit["chat_id"], edit["message_id"]), (9001, 82))
        self.assertEqual((info["owner_review_chat_id"], info["owner_review_message_id"]),
                         (9001, 82))

    async def test_all_transitions_edit_the_same_native_photo_message(self):
        info = receipt()
        for state in ("processing", "failed", "processing"):
            await self.update_status(self.bot, REQUEST_ID, info, state)
        info["status"] = "paid"
        await self.update_status(self.bot, REQUEST_ID, info, "approved")
        edits = [call.kwargs for call in self.bot.edit_message_caption.await_args_list]
        self.assertEqual([(edit["chat_id"], edit["message_id"]) for edit in edits],
                         [(9001, 82)] * 4)
        for edit, label in zip(edits, ("Processing", "Failed", "Processing", "Approved")):
            self.assertEqual(edit["caption"].count("<b>Status:</b>"), 1)
            self.assertIn(f"<b>Status:</b> {label}", edit["caption"])
        self.assert_no_new_message()

    async def test_paid_and_rejected_are_authoritative_during_updates(self):
        for status, label in (("paid", "Approved"), ("rejected", "Rejected")):
            with self.subTest(status=status):
                await self.update_status(self.bot, REQUEST_ID, receipt(status=status), "failed")
                edit = self.bot.edit_message_caption.await_args.kwargs
                self.assertIn(f"<b>Status:</b> {label}", edit["caption"])
                self.assertEqual(len(buttons(edit["reply_markup"])), 1)

    async def test_approval_state_without_paid_does_not_render_approved(self):
        await self.update_status(self.bot, REQUEST_ID, receipt(), "approved")
        edit = self.bot.edit_message_caption.await_args.kwargs
        self.assertIn("<b>Status:</b> Not Approved", edit["caption"])
        self.assertNotIn("Status: Approved", [b.text for b in buttons(edit["reply_markup"])])

    async def test_edit_failure_is_best_effort_and_review_state_is_still_persisted(self):
        self.bot.edit_message_caption.side_effect = RuntimeError("Telegram unavailable")
        info = receipt()
        await self.update_status(self.bot, REQUEST_ID, info, "failed", "credit < failed")
        self.persist.assert_awaited_once_with(REQUEST_ID, info)
        self.assertEqual(info["admin_receipt_review_state"], "failed")
        self.assertEqual(info["admin_receipt_review_detail"], "credit < failed")
        self.assert_no_new_message()

    async def test_not_modified_response_is_harmless(self):
        self.bot.edit_message_caption.side_effect = RuntimeError("Bad Request: message is not modified")
        await self.update_status(self.bot, REQUEST_ID, receipt(), "processing")
        self.persist.assert_awaited_once()
        self.assert_no_new_message()

    async def test_false_persistence_result_does_not_prevent_same_message_edit(self):
        self.persist.return_value = False
        await self.update_status(self.bot, REQUEST_ID, receipt(), "failed")
        self.bot.edit_message_caption.assert_awaited_once()
        self.assert_no_new_message()

    async def test_missing_message_identity_does_not_send_a_replacement(self):
        info = receipt()
        info.pop("owner_review_chat_id")
        info.pop("owner_review_message_id")
        await self.update_status(self.bot, REQUEST_ID, info, "failed")
        self.bot.edit_message_caption.assert_not_awaited()
        self.bot._post.assert_not_awaited()
        self.assert_no_new_message()

    async def test_rich_edit_payload_retains_receipt_photo_html_and_identity(self):
        bot = FakeRichGridBot()
        await self.update_status(bot, REQUEST_ID, receipt(), "processing")
        bot._post.assert_awaited_once()
        method, payload = bot._post.await_args.args[:2]
        self.assertEqual(method, "editMessageText")
        self.assertEqual((payload["chat_id"], payload["message_id"]), (9001, 82))
        rich = payload["rich_message"]
        self.assertIn("<img ", rich["html"])
        media = rich["media"]
        self.assertEqual(len(media), 1)
        self.assertIn(f'tg://photo?id={media[0]["id"]}', rich["html"])
        self.assertEqual(media[0]["media"]["type"], "photo")
        self.assertEqual(media[0]["media"]["media"], "receipt-photo-id")
        self.assertIn("<table>", rich["html"])
        self.assertIn("<b>Status:</b> Processing", rich["html"])
        self.assertEqual(buttons(payload["reply_markup"])[0].text, "Status: Processing")
        bot.edit_message_caption.assert_not_awaited()
        self.persist.assert_awaited_once()
        self.assert_no_new_message(bot)

    async def test_rich_transport_failure_is_best_effort_and_persists_state(self):
        bot = FakeRichGridBot()
        bot._post.side_effect = RuntimeError("Rich transport unavailable")
        info = receipt()
        await self.update_status(bot, REQUEST_ID, info, "failed")
        self.persist.assert_awaited_once_with(REQUEST_ID, info)
        self.assert_no_new_message(bot)


class AdminReceiptCallbackTests(unittest.IsolatedAsyncioTestCase):
    """Execute the real top-level handler with no imports of the bot module."""

    def setUp(self):
        self.ns = load_helpers()
        self.info = receipt()
        self.tasks = []
        self.bot = SimpleNamespace(edit_message_caption=AsyncMock(return_value=True),
                                   send_message=AsyncMock(), send_photo=AsyncMock())
        self.context = SimpleNamespace(bot=self.bot, user_data={})

        def spawn(coroutine):
            task = asyncio.create_task(coroutine)
            self.tasks.append(task)
            return task

        self.ns.update({
            "Update": Any, "ContextTypes": SimpleNamespace(DEFAULT_TYPE=Any),
            "callback_error_boundary": lambda function: function,
            "asyncio": SimpleNamespace(create_task=spawn, sleep=AsyncMock()),
            "time": time, "OWNER_ID": 9001,
            "metrics_telemetry": {"total_callbacks_handled": 0},
            "user_full_names": {}, "deposit_requests": {REQUEST_ID: self.info},
            "manual_payment_processing": set(),
            "is_payment_flow_callback": lambda _data: True,
            "is_admin": lambda user_id: user_id in {9001, 9002},
            "is_gift_mode_active": lambda: False,
            "is_maintenance_active": lambda: False,
            "is_user_verified": lambda _user_id: True,
            "remember_telegram_username": AsyncMock(),
            "schedule_query_answer": Mock(), "safe_query_answer": AsyncMock(),
            "fancy": lambda text: text,
            "_finish_deposit": AsyncMock(return_value=False),
            "_notify_owner_payment_credit_state": AsyncMock(),
        })
        exec(compile(ast.Module(body=[function_node("button_handler")], type_ignores=[]),
                     str(SOURCE_PATH), "exec"), self.ns)

    async def asyncTearDown(self):
        # Never leave the handler's finite background tasks running after a test.
        for task in self.tasks:
            if not task.done():
                task.cancel()
        if self.tasks:
            await asyncio.gather(*self.tasks, return_exceptions=True)

    async def dispatch(self, action, user_id=9001):
        query = SimpleNamespace(
            data=f"{action}_{REQUEST_ID}",
            from_user=SimpleNamespace(id=user_id, first_name="Owner", username="owner"),
            message=SimpleNamespace(chat_id=9001, message_id=82,
                                    caption_html=BASE_CAPTION, caption="Receipt"),
        )
        update = SimpleNamespace(callback_query=query,
                                 effective_chat=SimpleNamespace(type="private"))
        await self.ns["button_handler"](update, self.context)
        return query

    async def drain(self):
        if self.tasks:
            await asyncio.gather(*self.tasks)

    def captions(self):
        return [call.kwargs["caption"]
                for call in self.bot.edit_message_caption.await_args_list]

    def assert_same_receipt_edits(self):
        for call in self.bot.edit_message_caption.await_args_list:
            self.assertEqual((call.kwargs["chat_id"], call.kwargs["message_id"]), (9001, 82))
            self.assertEqual(call.kwargs["caption"].count("<b>Status:</b>"), 1)
        self.bot.send_photo.assert_not_awaited()

    async def test_successful_approval_is_processing_then_approved_after_paid(self):
        async def credit(*_args):
            self.assertIn("<b>Status:</b> Processing", self.captions()[-1])
            self.assertNotEqual(self.info["status"], "paid")
            self.info["status"] = "paid"
            return True

        self.ns["_finish_deposit"].side_effect = credit
        await self.dispatch("manual_approve")
        await self.drain()
        self.ns["_finish_deposit"].assert_awaited_once()
        self.assertIn("<b>Status:</b> Approved", self.captions()[-1])
        markup = self.bot.edit_message_caption.await_args.kwargs["reply_markup"]
        self.assertEqual([b.text for b in buttons(markup)], ["Status: Approved"])
        self.assertEqual(self.info["approved_by"], 9001)
        self.assertFalse(self.ns["manual_payment_processing"])
        self.assert_same_receipt_edits()

    async def test_credit_returning_true_without_paid_cannot_manufacture_approval(self):
        self.ns["_finish_deposit"].return_value = True
        await self.dispatch("manual_approve")
        await self.drain()
        self.assertIn("<b>Status:</b> Not Approved", self.captions()[-1])
        self.assertNotIn("<b>Status:</b> Approved", "\n".join(self.captions()))
        self.assert_same_receipt_edits()

    async def test_rejection_updates_same_receipt_and_does_not_credit(self):
        await self.dispatch("manual_reject")
        await self.drain()
        self.assertEqual(self.info["status"], "rejected")
        self.assertIn("<b>Status:</b> Processing", self.captions()[0])
        self.assertIn("<b>Status:</b> Rejected", self.captions()[-1])
        self.ns["_finish_deposit"].assert_not_awaited()
        markup = self.bot.edit_message_caption.await_args.kwargs["reply_markup"]
        self.assertEqual([b.text for b in buttons(markup)], ["Status: Rejected"])
        self.assertFalse(self.ns["manual_payment_processing"])
        self.assert_same_receipt_edits()

    async def test_rejection_save_failure_rolls_back_and_shows_failed(self):
        self.ns["_persist_deposit_request_patch"].return_value = False
        await self.dispatch("manual_reject")
        await self.drain()
        self.assertEqual(self.info["status"], "awaiting_approval")
        self.assertNotIn("rejected_by", self.info)
        self.assertNotIn("rejected_at", self.info)
        self.assertIn("<b>Status:</b> Failed", self.captions()[-1])
        self.ns["_finish_deposit"].assert_not_awaited()
        self.bot.send_message.assert_not_awaited()
        self.assertFalse(self.ns["manual_payment_processing"])
        self.assert_same_receipt_edits()

    async def test_failed_credit_exhausts_retries_and_retains_retry_actions(self):
        await self.dispatch("manual_approve")
        await self.drain()
        self.assertEqual(self.ns["_finish_deposit"].await_count, 3)
        self.assertIn("<b>Status:</b> Failed", self.captions()[-1])
        self.assertNotEqual(self.info["status"], "paid")
        markup = self.bot.edit_message_caption.await_args.kwargs["reply_markup"]
        self.assertEqual(len(buttons(markup)), 3)
        self.assertFalse(self.ns["manual_payment_processing"])
        self.assert_same_receipt_edits()

    async def test_missing_utr_reports_failed_without_attempting_credit(self):
        self.info["utr"] = ""
        await self.dispatch("manual_approve")
        await self.drain()
        self.ns["_finish_deposit"].assert_not_awaited()
        self.assertIn("<b>Status:</b> Failed", self.captions()[-1])
        self.assertIn("UTR missing", self.captions()[-1])
        self.assertFalse(self.ns["manual_payment_processing"])
        self.assert_same_receipt_edits()

    async def test_auto_approval_save_failure_blocks_credit_and_shows_failed(self):
        self.info.update(mode="autopay", verification_failures=1)
        self.ns["_persist_deposit_request_patch"].return_value = False
        await self.dispatch("manual_approve")
        await self.drain()
        self.ns["_finish_deposit"].assert_not_awaited()
        self.assertIn("<b>Status:</b> Failed", self.captions()[-1])
        self.assertNotEqual(self.info["status"], "paid")
        self.assertFalse(self.ns["manual_payment_processing"])
        self.assert_same_receipt_edits()

    async def test_credit_exception_reports_failed_and_releases_processing_guard(self):
        self.ns["_finish_deposit"].side_effect = RuntimeError("credit transport failed")
        await self.dispatch("manual_approve")
        await self.drain()
        self.assertIn("<b>Status:</b> Failed", self.captions()[-1])
        self.assertFalse(self.ns["manual_payment_processing"])
        self.ns["logger"].exception.assert_called_once()
        self.assert_same_receipt_edits()

    async def test_terminal_action_replay_refreshes_without_crediting(self):
        for status, label in (("paid", "Approved"), ("rejected", "Rejected")):
            for action in ("manual_approve", "manual_reject"):
                with self.subTest(status=status, action=action):
                    self.info["status"] = status
                    await self.dispatch(action)
                    await self.drain()
                    self.assertIn(f"<b>Status:</b> {label}", self.captions()[-1])
        self.ns["_finish_deposit"].assert_not_awaited()
        self.assertFalse(self.ns["manual_payment_processing"])
        self.assert_same_receipt_edits()

    async def test_status_button_refreshes_authoritative_state_without_crediting(self):
        self.info.update(status="paid", admin_receipt_review_state="failed")
        await self.dispatch("admin_receipt_status")
        await self.drain()
        self.assertIn("<b>Status:</b> Approved", self.captions()[-1])
        self.ns["_finish_deposit"].assert_not_awaited()
        self.assert_same_receipt_edits()

    async def test_concurrent_reject_cannot_run_while_approval_is_crediting(self):
        entered, release = asyncio.Event(), asyncio.Event()

        async def blocked_credit(*_args):
            entered.set()
            await release.wait()
            self.info["status"] = "paid"
            return True

        self.ns["_finish_deposit"].side_effect = blocked_credit
        await self.dispatch("manual_approve")
        await asyncio.wait_for(entered.wait(), timeout=2)
        await self.dispatch("manual_reject")
        self.assertEqual(self.info["status"], "awaiting_approval")
        self.assertEqual(self.ns["safe_query_answer"].await_args.args[1], "Already processing")
        release.set()
        await self.drain()
        self.ns["_finish_deposit"].assert_awaited_once()
        self.assertEqual(self.info["status"], "paid")
        self.assertIn("<b>Status:</b> Approved", self.captions()[-1])
        self.assertNotIn("<b>Status:</b> Rejected", "\n".join(self.captions()))
        self.assertFalse(self.ns["manual_payment_processing"])
        self.assert_same_receipt_edits()

    async def test_approval_cannot_enqueue_while_rejection_is_already_queued(self):
        await self.dispatch("manual_reject")
        await self.dispatch("manual_approve")
        self.assertEqual(self.ns["safe_query_answer"].await_args.args[1], "Already processing")
        await self.drain()
        self.assertEqual(self.info["status"], "rejected")
        self.ns["_finish_deposit"].assert_not_awaited()
        self.assertFalse(self.ns["manual_payment_processing"])
        self.assert_same_receipt_edits()

    async def test_non_owner_admin_cannot_act_on_auto_receipts(self):
        self.info.update(mode="autopay", verification_failures=1)
        for action in ("manual_approve", "manual_reject", "admin_receipt_status"):
            await self.dispatch(action, user_id=9002)
        await self.drain()
        self.ns["_finish_deposit"].assert_not_awaited()
        self.bot.edit_message_caption.assert_not_awaited()
        self.assertEqual(self.info["status"], "awaiting_approval")


class AdminReceiptSourceIntegrationTests(unittest.TestCase):
    def test_manual_and_auto_photo_submission_use_shared_caption_and_keyboard(self):
        for marker in ("waiting_manual_screenshot", "waiting_fast_deposit_screenshot"):
            with self.subTest(branch=marker):
                body = branch_body(find_branch("handle_incoming_text_or_file", marker))
                self.assertTrue(calls_named(body, "build_admin_receipt_caption"))
                self.assertTrue(calls_named(body, "build_admin_receipt_keyboard"))
                source = ast.unparse(body)
                self.assertIn(".send_photo(", source)
                for field in ("owner_review_chat_id", "owner_review_message_id", "owner_review_caption"):
                    self.assertIn(field, source)

    def test_status_callback_refreshes_receipt_with_shared_updater(self):
        branch = find_branch("button_handler", "admin_receipt_status_")
        self.assertTrue(calls_named(branch_body(branch), "update_admin_receipt_status"))
        self.assertIn("is_admin", ast.unparse(branch_body(branch)))

    def test_manual_action_flow_updates_processing_rejection_and_failure(self):
        body = branch_body(find_branch("button_handler", "manual_approve_"))
        updates = calls_named(body, "update_admin_receipt_status")
        self.assertGreaterEqual(len(updates), 4)
        states = {part.value for call in updates for part in ast.walk(call)
                  if isinstance(part, ast.Constant) and isinstance(part.value, str)}
        self.assertIn("processing", states)
        self.assertIn("failed", states)
        rejection = next(node for node in ast.walk(body)
                         if isinstance(node, ast.If)
                         and isinstance(node.test, ast.Compare)
                         and any(isinstance(part, ast.Constant) and part.value == "reject"
                                 for part in ast.walk(node.test)))
        self.assertTrue(calls_named(branch_body(rejection), "update_admin_receipt_status"))
        source = ast.unparse(body)
        self.assertNotIn("⏳ PROCESSING...", source)
        self.assertNotIn("✅ APPROVED", source)
        self.assertNotIn("❌ REJECTED", source)
        self.assertNotIn("⚠️ CREDIT FAILED", source)

    def test_approval_refresh_follows_credit_attempt_and_handles_exceptions(self):
        branch = find_branch("button_handler", "manual_approve_")
        worker = next(node for node in ast.walk(branch_body(branch))
                      if isinstance(node, ast.AsyncFunctionDef)
                      and node.name == "finish_manual_payment_action")
        credit_calls = calls_named(worker, "_finish_deposit")
        updates = calls_named(worker, "update_admin_receipt_status")
        self.assertTrue(credit_calls)
        self.assertTrue(any(call.lineno > credit_calls[0].lineno for call in updates))
        handlers = [node for node in ast.walk(worker) if isinstance(node, ast.ExceptHandler)]
        self.assertTrue(any(calls_named(handler, "update_admin_receipt_status")
                            for handler in handlers))


if __name__ == "__main__":
    unittest.main()
