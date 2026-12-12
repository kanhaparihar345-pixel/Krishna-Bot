"""Krishna Bot with Mongo-backed owner broadcast controls."""

from __future__ import annotations

import asyncio
import logging
import os
import time
import uuid
from datetime import timedelta
from typing import Any

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

from motor.motor_asyncio import AsyncIOMotorClient
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import RetryAfter
from telegram.request import HTTPXRequest
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CallbackQueryHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

logging.basicConfig(
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
)
logger = logging.getLogger("krishna_bot")

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
MONGO_URI = os.getenv("MONGO_URI", "").strip()
OWNER_ID = int(os.getenv("OWNER_ID", "8672932823"))
if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN environment variable is required")
if not MONGO_URI:
    raise RuntimeError("MONGO_URI environment variable is required")

mongo_client = AsyncIOMotorClient(
    MONGO_URI,
    serverSelectionTimeoutMS=5000,
    connectTimeoutMS=5000,
    socketTimeoutMS=60000,
)
db = mongo_client["krishna_otp_bot"]
users_collection = db["users"]
settings_collection = db["settings"]

SERVICE_UNAVAILABLE_TEXT = (
    '<tg-emoji emoji-id="6318808555059157803">❌</tg-emoji> 𝐓ʜɪꜱ 𝐒ᴇʀᴠɪᴄᴇ 𝐈ꜱ 𝐔ɴᴀᴠᴀɪʟᴀʙʟᴇ 𝐃ᴜᴇ 𝐓ᴏ 𝐆ᴏᴠᴇʀɴᴍᴇɴᴛ 𝐆ᴜɪᴅᴇʟɪɴᴇꜱ.\n\n'
    '<tg-emoji emoji-id="6242480028362216755">💎</tg-emoji> 𝐖ᴀɴᴛ 𝐓ᴏ 𝐔ꜱᴇ 𝐘ᴏᴜʀ 𝐑ᴇᴍᴀɪɴɪɴɢ 𝐂ʀᴇᴅɪᴛꜱ?\n\n'
    '<tg-emoji emoji-id="6231283430873635587">🚀</tg-emoji> 𝐉ᴏɪɴ 𝐎ᴜʀ 𝐏ʀɪᴠᴀᴛᴇ 𝐁ᴏᴛ 𝐀ɴᴅ 𝐂ᴏɴᴛɪɴᴜᴇ 𝐔ꜱɪɴɢ 𝐘ᴏᴜʀ 𝐂ʀᴇᴅɪᴛꜱ!\n\n'
    '<tg-emoji emoji-id="5260282846706175038">⚡</tg-emoji> 𝐉ᴏɪɴ 𝐍ᴏᴡ 𝐀ɴᴅ 𝐔ꜱᴇ 𝐘ᴏᴜʀ 𝐑ᴇᴍᴀɪɴɪɴɢ 𝐂ʀᴇᴅɪᴛꜱ!\n\n'
)
SERVICE_UNAVAILABLE_MARKUP = InlineKeyboardMarkup(
    [[InlineKeyboardButton("🚀 𝐉ᴏɪɴ 𝐍ᴏᴡ", url="https://t.me/krishnaXotp/799")]]
)

BROADCAST_STATE_ID = "broadcast_job_state"
BROADCAST_CONFIRM_PREFIX = "broadcast_confirm_"
BROADCAST_CANCEL_PREFIX = "broadcast_cancel_"
BROADCAST_CONTROL_PREFIX = "broadcast_control_"
MAX_BROADCAST_WORKERS = max(1, min(64, int(os.getenv("BROADCAST_WORKER_LIMIT", "32"))))
BROADCAST_SENDS_PER_SECOND = max(1, min(30, int(os.getenv("BROADCAST_SENDS_PER_SECOND", "28"))))
BROADCAST_MIN_INTERVAL = 1.0 / BROADCAST_SENDS_PER_SECOND

broadcast_lock = asyncio.Lock()
broadcast_rate_lock = asyncio.Lock()
broadcast_next_send_at = 0.0
broadcast_active = False
broadcast_task: asyncio.Task | None = None
broadcast_state: dict[str, Any] | None = None
broadcast_pause_requested = False
broadcast_stop_requested = False
broadcast_discard_requested = False
broadcast_resume_event = asyncio.Event()
broadcast_resume_event.set()


def _user_default(user: Any) -> dict[str, Any]:
    return {
        "balance": 0,
        "refs": 0,
        "referred": False,
        "referrer_id": None,
        "username": str(getattr(user, "username", "") or "").strip().lstrip("@").casefold(),
        "first_name": str(getattr(user, "first_name", "") or "").strip(),
        "last_name": str(getattr(user, "last_name", "") or "").strip(),
    }


async def remember_user(user: Any) -> None:
    """Upsert a Telegram user without replacing existing balances/referrals."""
    try:
        user_id = int(user.id)
        user_key = str(user_id)
        profile = _user_default(user)
        await users_collection.update_one(
            {"_id": "referral_data", f"data.users.{user_key}": {"$exists": False}},
            {"$set": {f"data.users.{user_key}": profile}},
            upsert=True,
        )
        # Keep profile data current, but never touch wallet/referral fields.
        await users_collection.update_one(
            {"_id": "referral_data", f"data.users.{user_key}": {"$exists": True}},
            {"$set": {
                f"data.users.{user_key}.username": profile["username"],
                f"data.users.{user_key}.first_name": profile["first_name"],
                f"data.users.{user_key}.last_name": profile["last_name"],
            }},
        )
    except Exception:
        logger.exception("Could not save user for future broadcasts")


async def get_broadcast_recipients() -> list[str]:
    # referral_data keeps users under one large Mongo document.  Do not project
    # data.users to the bot: that downloads every balance/profile and can hit
    # Atlas socket timeouts as the user base grows.  Extract only object keys
    # on the MongoDB server and return the tiny ID-only result.
    pipeline = [
        {"$match": {"_id": "referral_data"}},
        {"$project": {
            "user_ids": {
                "$map": {
                    "input": {"$objectToArray": {"$ifNull": ["$data.users", {}]}},
                    "as": "user",
                    "in": "$$user.k",
                }
            }
        }},
    ]
    rows = await users_collection.aggregate(pipeline, maxTimeMS=30000).to_list(length=1)
    if not rows or not isinstance(rows[0], dict):
        return []
    user_ids = rows[0].get("user_ids", [])
    if not isinstance(user_ids, list):
        return []
    return sorted({str(uid) for uid in user_ids if str(uid).isdigit()}, key=int)


async def load_broadcast_state() -> dict[str, Any]:
    doc = await settings_collection.find_one({"_id": BROADCAST_STATE_ID})
    state = doc.get("data", {}) if isinstance(doc, dict) else {}
    return state if isinstance(state, dict) else {}


async def save_broadcast_state(state: dict[str, Any]) -> None:
    state["updated_at"] = time.time()
    await settings_collection.update_one(
        {"_id": BROADCAST_STATE_ID}, {"$set": {"data": state}}, upsert=True
    )


async def clear_broadcast_state() -> None:
    await settings_collection.update_one(
        {"_id": BROADCAST_STATE_ID}, {"$set": {"data": {}}}, upsert=True
    )


def is_resumable_state(state: Any) -> bool:
    if not isinstance(state, dict) or state.get("status") not in {
        "running", "paused", "stopped", "interrupted"
    }:
        return False
    users = state.get("all_users")
    try:
        return isinstance(users, list) and int(state.get("next_index", 0)) < len(users)
    except (TypeError, ValueError, OverflowError):
        return False


def broadcast_controls(status: str) -> InlineKeyboardMarkup | None:
    if status == "running":
        return InlineKeyboardMarkup([[
            InlineKeyboardButton("⏸ Pause", callback_data="broadcast_control_pause"),
            InlineKeyboardButton("⏹ Stop & Save", callback_data="broadcast_control_stop"),
        ]])
    if status in {"paused", "stopped", "interrupted"}:
        return InlineKeyboardMarkup([[
            InlineKeyboardButton("▶ Resume", callback_data="broadcast_control_resume"),
            InlineKeyboardButton("🗑 Discard", callback_data="broadcast_control_discard"),
        ]])
    return None


async def send_slot(weight: int = 1) -> None:
    global broadcast_next_send_at
    loop = asyncio.get_running_loop()
    async with broadcast_rate_lock:
        now = loop.time()
        send_at = max(now, broadcast_next_send_at)
        broadcast_next_send_at = send_at + BROADCAST_MIN_INTERVAL * max(1, weight)
        delay = send_at - now
    if delay > 0:
        await asyncio.sleep(delay)


async def copy_to_recipient(bot: Any, recipient: str, source_chat_id: int, message_ids: list[int]) -> None:
    await send_slot(len(message_ids))
    if len(message_ids) > 1 and hasattr(bot, "copy_messages"):
        await bot.copy_messages(
            chat_id=int(recipient), from_chat_id=source_chat_id, message_ids=message_ids
        )
    else:
        for message_id in message_ids:
            await bot.copy_message(
                chat_id=int(recipient), from_chat_id=source_chat_id, message_id=message_id
            )


async def edit_status(message: Any, text: str, markup: InlineKeyboardMarkup | None = None) -> None:
    try:
        await message.edit_text(text, reply_markup=markup, parse_mode="HTML")
    except Exception:
        logger.debug("Could not update broadcast status", exc_info=True)


async def run_broadcast(context: ContextTypes.DEFAULT_TYPE, status_message: Any, state: dict[str, Any]) -> None:
    global broadcast_active, broadcast_task, broadcast_state
    global broadcast_pause_requested, broadcast_stop_requested, broadcast_discard_requested
    all_users = [str(x) for x in state.get("all_users", [])]
    source_chat_id = int(state["source_chat_id"])
    message_ids = [int(x) for x in state.get("source_message_ids", [])]
    total = len(all_users)
    try:
        next_index = max(0, int(state.get("next_index", 0)))
        sent = max(0, int(state.get("sent_count", 0)))
        failed = max(0, int(state.get("fail_count", 0)))
    except (TypeError, ValueError, OverflowError):
        next_index, sent, failed = 0, 0, 0
    semaphore = asyncio.Semaphore(MAX_BROADCAST_WORKERS)

    async def deliver(index: int) -> tuple[int, bool]:
        nonlocal sent, failed
        try:
            async with semaphore:
                try:
                    await copy_to_recipient(context.bot, all_users[index], source_chat_id, message_ids)
                except RetryAfter as exc:
                    retry_after = exc.retry_after
                    if isinstance(retry_after, timedelta):
                        retry_after = retry_after.total_seconds()
                    await asyncio.sleep(max(1.0, float(retry_after)))
                    await copy_to_recipient(context.bot, all_users[index], source_chat_id, message_ids)
            return index, True
        except Exception as exc:
            logger.debug("Broadcast delivery failed for %s (%s)", all_users[index], type(exc).__name__)
            return index, False

    try:
        while next_index < total:
            if broadcast_stop_requested:
                break
            if broadcast_pause_requested:
                state["status"] = "paused"
                state["next_index"] = next_index
                state["sent_count"] = sent
                state["fail_count"] = failed
                await save_broadcast_state(state)
                await edit_status(
                    status_message,
                    f"⏸ <b>Broadcast paused</b>\nSent: <b>{sent}</b> · Failed: <b>{failed}</b> · Remaining: <b>{total-next_index}</b>",
                    broadcast_controls("paused"),
                )
                broadcast_pause_requested = False
                broadcast_resume_event.clear()
                await broadcast_resume_event.wait()
                if broadcast_stop_requested:
                    break
                state["status"] = "running"
                await save_broadcast_state(state)
                continue

            batch_end = min(total, next_index + MAX_BROADCAST_WORKERS)
            results = await asyncio.gather(*(deliver(i) for i in range(next_index, batch_end)))
            for _, ok in results:
                if ok:
                    sent += 1
                else:
                    failed += 1
            next_index = batch_end
            state.update(next_index=next_index, sent_count=sent, fail_count=failed, status="running")
            await save_broadcast_state(state)
            await edit_status(
                status_message,
                f"📢 <b>Broadcast sending…</b>\n✅ Sent: <b>{sent}</b> / ❌ Failed: <b>{failed}</b>\n⏳ Remaining: <b>{total-next_index}</b> / 👥 Total: <b>{total}</b>",
                broadcast_controls("running"),
            )

        state.update(next_index=next_index, sent_count=sent, fail_count=failed)
        if broadcast_discard_requested:
            await clear_broadcast_state()
            broadcast_state = None
            await edit_status(status_message, "🗑 <b>Broadcast discarded and stopped.</b>")
        elif broadcast_stop_requested:
            state["status"] = "stopped"
            await save_broadcast_state(state)
            await edit_status(
                status_message,
                f"⏹ <b>Broadcast stopped; progress saved</b>\nSent: <b>{sent}</b> · Failed: <b>{failed}</b> · Remaining: <b>{total-next_index}</b>",
                broadcast_controls("stopped"),
            )
        else:
            state["status"] = "completed"
            await save_broadcast_state(state)
            await edit_status(
                status_message,
                f"✅ <b>Broadcast complete</b>\nTotal: <b>{total}</b>\nSent: <b>{sent}</b>\nFailed: <b>{failed}</b>",
            )
    except asyncio.CancelledError:
        state.update(next_index=next_index, sent_count=sent, fail_count=failed, status="interrupted")
        await save_broadcast_state(state)
        raise
    finally:
        broadcast_active = False
        broadcast_task = None
        broadcast_pause_requested = False
        broadcast_stop_requested = False
        broadcast_discard_requested = False
        broadcast_resume_event.set()


def message_kind_and_preview(message: Any) -> tuple[str, str]:
    if message.text:
        return "Text", message.text.strip()[:800]
    for attr, label in (("photo", "Photo"), ("video", "Video"), ("document", "Document"),
                        ("audio", "Audio"), ("voice", "Voice note"), ("video_note", "Video note"),
                        ("animation", "Animation"), ("sticker", "Sticker")):
        if getattr(message, attr, None):
            return label, (message.caption or "").strip()[:800]
    return "Media message", (message.caption or "").strip()[:800]


async def create_preview(message: Any, context: ContextTypes.DEFAULT_TYPE, message_ids: list[int]) -> None:
    try:
        recipients = await get_broadcast_recipients()
    except Exception:
        logger.exception("Could not load broadcast recipients")
        context.user_data["waiting_for_broadcast"] = True
        await message.reply_text(
            "Broadcast preview nahi ban paya. MongoDB se users load nahi ho rahe. "
            "Bot logs/MONGO_URI check karke dobara try karein."
        )
        return
    kind, preview_body = message_kind_and_preview(message)
    broadcast_id = uuid.uuid4().hex[:12]
    context.user_data["pending_broadcast"] = {
        "broadcast_id": broadcast_id,
        "chat_id": int(message.chat_id),
        "message_ids": [int(x) for x in message_ids],
        "created_at": time.time(),
    }
    context.user_data.pop("broadcast_media_group", None)
    if len(message_ids) > 1:
        kind = f"Photo album ({len(message_ids)} photos)"
    text = (
        "📢 <b>Broadcast preview</b>\n\n"
        f"Type: <b>{kind}</b>\nRecipients: <b>{len(recipients)}</b>"
        + (f"\n\n<blockquote>{preview_body.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')}</blockquote>" if preview_body else "")
        + "\n\n<b>Send this to all saved users?</b>"
    )
    keyboard = InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Confirm & Send", callback_data=f"{BROADCAST_CONFIRM_PREFIX}{broadcast_id}"),
        InlineKeyboardButton("❌ Cancel", callback_data=f"{BROADCAST_CANCEL_PREFIX}{broadcast_id}"),
    ]])
    try:
        await message.reply_text(text, parse_mode="HTML", reply_markup=keyboard)
    except Exception:
        logger.exception("Could not send broadcast preview")
        context.user_data["waiting_for_broadcast"] = True
        await message.reply_text(
            "Broadcast preview send nahi ho paya. Message dobara bhejein ya /cancel karein."
        )


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    user = update.effective_user
    if message is None or user is None or message.chat.type != "private":
        return
    if user.id != OWNER_ID:
        asyncio.create_task(remember_user(user))
        await message.reply_text(SERVICE_UNAVAILABLE_TEXT, reply_markup=SERVICE_UNAVAILABLE_MARKUP, parse_mode="HTML")
        return

    text = message.text or ""
    command = text.split(maxsplit=1)[0].split("@", 1)[0].casefold() if text else ""
    if command in {"/cancel", "/broadcast_cancel"}:
        context.user_data.pop("waiting_for_broadcast", None)
        context.user_data.pop("pending_broadcast", None)
        context.user_data.pop("broadcast_media_group", None)
        await message.reply_text("Broadcast cancelled. Nothing was sent.")
        return
    if command == "/broadcast":
        context.user_data["waiting_for_broadcast"] = True
        context.user_data.pop("pending_broadcast", None)
        await message.reply_text("Send text, photo, video, document, audio, or a photo album to broadcast.\nUse /cancel to stop.")
        return

    if context.user_data.get("waiting_for_broadcast"):
        media_group_id = getattr(message, "media_group_id", None)
        if media_group_id:
            group = context.user_data.get("broadcast_media_group")
            if group and group["media_group_id"] != str(media_group_id):
                await message.reply_text("Pehle current photo album ka preview aane dein.")
                return
            if not group:
                group = {"media_group_id": str(media_group_id), "messages": [], "task": None}
                context.user_data["broadcast_media_group"] = group
            if all(int(m.message_id) != int(message.message_id) for m in group["messages"]):
                group["messages"].append(message)
            if group.get("task") and not group["task"].done():
                group["task"].cancel()
            async def finalize() -> None:
                await asyncio.sleep(1.5)
                if context.user_data.get("broadcast_media_group") is group:
                    messages = sorted(group["messages"], key=lambda m: int(m.message_id))
                    context.user_data.pop("waiting_for_broadcast", None)
                    await create_preview(messages[0], context, [m.message_id for m in messages])
            group["task"] = asyncio.create_task(finalize())
            return
        context.user_data.pop("waiting_for_broadcast", None)
        try:
            await create_preview(message, context, [message.message_id])
        except Exception:
            logger.exception("Broadcast preview handler failed")
            context.user_data["waiting_for_broadcast"] = True
            await message.reply_text(
                "Broadcast preview me error aa gaya. Message dobara bhejein ya /cancel karein."
            )
        return

    await message.reply_text("Owner controls: /broadcast se message send karein.")


async def handle_broadcast_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    global broadcast_active, broadcast_task, broadcast_state
    global broadcast_pause_requested, broadcast_stop_requested, broadcast_discard_requested
    query = update.callback_query
    if query is None:
        return
    if query.from_user.id != OWNER_ID:
        await query.answer("Owner only.", show_alert=True)
        return
    data = query.data or ""

    if data.startswith(BROADCAST_CANCEL_PREFIX):
        pending = context.user_data.get("pending_broadcast")
        if not isinstance(pending, dict) or not data.endswith(str(pending.get("broadcast_id"))):
            await query.answer("This preview is no longer active.", show_alert=True)
            return
        context.user_data.pop("pending_broadcast", None)
        await query.answer("Broadcast cancelled.")
        await query.edit_message_text("Broadcast cancelled. Nothing was sent.")
        return

    if data.startswith(BROADCAST_CONFIRM_PREFIX):
        pending = context.user_data.get("pending_broadcast")
        if not isinstance(pending, dict) or not data.endswith(str(pending.get("broadcast_id"))):
            await query.answer("This preview is no longer active.", show_alert=True)
            return
        if time.time() - float(pending.get("created_at", 0)) > 15 * 60:
            context.user_data.pop("pending_broadcast", None)
            await query.answer("Preview expired.", show_alert=True)
            await query.edit_message_text("Preview expired. Nothing was sent.")
            return
        if broadcast_active:
            await query.answer("A broadcast is already running.", show_alert=True)
            return
        saved = await load_broadcast_state()
        if is_resumable_state(saved):
            await query.answer("Saved broadcast pending hai; pehle resume ya discard karein.", show_alert=True)
            return
        recipients = await get_broadcast_recipients()
        if not recipients:
            await query.answer("No saved users found.", show_alert=True)
            await query.edit_message_text("No saved users were found; nothing was sent.")
            return
        message_ids = [int(x) for x in pending.get("message_ids", [])]
        state = {
            "broadcast_id": pending["broadcast_id"], "created_by": OWNER_ID,
            "created_at": time.time(), "source_chat_id": int(pending["chat_id"]),
            "source_message_ids": message_ids, "all_users": recipients,
            "next_index": 0, "sent_count": 0, "fail_count": 0, "status": "running",
        }
        context.user_data.pop("pending_broadcast", None)
        broadcast_state = state
        await save_broadcast_state(state)
        await query.answer("Broadcast started.")
        await query.edit_message_text(
            f"📢 <b>Broadcast sending…</b>\nRecipients: <b>{len(recipients)}</b>",
            parse_mode="HTML", reply_markup=broadcast_controls("running"),
        )
        broadcast_active = True
        broadcast_task = asyncio.create_task(run_broadcast(context, query.message, state))
        return

    if data.startswith(BROADCAST_CONTROL_PREFIX):
        action = data.removeprefix(BROADCAST_CONTROL_PREFIX)
        state = broadcast_state if isinstance(broadcast_state, dict) else await load_broadcast_state()
        if action == "pause" and broadcast_active:
            broadcast_pause_requested = True
            await query.answer("Current batch ke baad pause hoga.")
            return
        if action == "stop":
            if broadcast_active:
                broadcast_stop_requested = True
                broadcast_resume_event.set()
                await query.answer("Broadcast stop ho raha hai; progress save rahegi.")
            elif is_resumable_state(state):
                state["status"] = "stopped"
                broadcast_state = state
                await save_broadcast_state(state)
                await query.answer("Progress saved.")
            else:
                await query.answer("No resumable broadcast.", show_alert=True)
            return
        if action == "discard":
            broadcast_discard_requested = True
            broadcast_stop_requested = True
            broadcast_resume_event.set()
            if broadcast_task and not broadcast_task.done():
                broadcast_task.cancel()
                await asyncio.gather(broadcast_task, return_exceptions=True)
            await clear_broadcast_state()
            broadcast_state = None
            broadcast_active = False
            broadcast_task = None
            await query.answer("Broadcast discarded.")
            await query.edit_message_text("🗑 <b>Broadcast discarded and stopped.</b>", parse_mode="HTML")
            return
        if action == "resume":
            if broadcast_active:
                broadcast_pause_requested = False
                broadcast_resume_event.set()
                await query.answer("Broadcast resumed.")
                return
            if not is_resumable_state(state):
                await query.answer("No saved broadcast found.", show_alert=True)
                return
            state = dict(state)
            state["all_users"] = [str(x) for x in state["all_users"]]
            state["status"] = "running"
            broadcast_state = state
            broadcast_active = True
            await save_broadcast_state(state)
            await query.answer("Saved broadcast resumed.")
            await query.edit_message_text(
                f"▶ <b>Broadcast resumed</b>\nSent: <b>{state.get('sent_count', 0)}</b> · Failed: <b>{state.get('fail_count', 0)}</b>",
                parse_mode="HTML", reply_markup=broadcast_controls("running"),
            )
            broadcast_task = asyncio.create_task(run_broadcast(context, query.message, state))
            return
        await query.answer("Unknown broadcast control.", show_alert=True)


async def reconcile_checkpoint(application: Application) -> None:
    global broadcast_state
    state = await load_broadcast_state()
    if is_resumable_state(state):
        broadcast_state = state
        if state.get("status") == "running":
            state["status"] = "interrupted"
            await save_broadcast_state(state)
            logger.warning("Recovered interrupted broadcast checkpoint; manual resume required")


async def close_mongo_client(application: Application) -> None:
    mongo_client.close()


def build_application() -> Application:
    telegram_request = HTTPXRequest(
        connection_pool_size=64,
        connect_timeout=30.0,
        read_timeout=60.0,
        write_timeout=60.0,
        pool_timeout=30.0,
    )
    updates_request = HTTPXRequest(
        connection_pool_size=16,
        connect_timeout=30.0,
        read_timeout=90.0,
        write_timeout=60.0,
        pool_timeout=30.0,
    )
    application = (
        ApplicationBuilder()
        .token(BOT_TOKEN)
        .request(telegram_request)
        .get_updates_request(updates_request)
        .post_init(reconcile_checkpoint)
        .post_shutdown(close_mongo_client)
        .build()
    )
    application.add_handler(CallbackQueryHandler(handle_broadcast_callback, pattern=r"^broadcast_(?:confirm_|cancel_|control_).+"))
    application.add_handler(MessageHandler(filters.ALL & filters.ChatType.PRIVATE, handle_message))
    return application


def main() -> None:
    build_application().run_polling(
        allowed_updates=Update.ALL_TYPES,
        bootstrap_retries=-1,
        poll_interval=1.0,
    )


if __name__ == "__main__":
    main()
