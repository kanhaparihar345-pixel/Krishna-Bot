"""Minimal Krishna bot: owner broadcasts and service-unavailable replies."""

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

mongo_client = AsyncIOMotorClient(MONGO_URI, serverSelectionTimeoutMS=10000)
users_collection = mongo_client["krishna_otp_bot"]["users"]

SERVICE_UNAVAILABLE_TEXT = (
    "❌ 𝐓ʜɪꜱ 𝐒ᴇʀᴠɪᴄᴇ 𝐈ꜱ 𝐔ɴᴀᴠᴀɪʟᴀʙʟᴇ 𝐃ᴜᴇ 𝐓ᴏ 𝐆ᴏᴠᴇʀɴᴍᴇɴᴛ 𝐆ᴜɪᴅᴇʟɪɴᴇꜱ.\n\n"
    "💎 𝐖ᴀɴᴛ 𝐓ᴏ 𝐔ꜱᴇ 𝐘ᴏᴜʀ 𝐑ᴇᴍᴀɪɴɪɴɢ 𝐂ʀᴇᴅɪᴛꜱ?\n\n"
    "🚀 𝐉ᴏɪɴ 𝐎ᴜʀ 𝐏ʀɪᴠᴀᴛᴇ 𝐁ᴏᴛ 𝐀ɴᴅ 𝐂ᴏɴᴛɪɴᴜᴇ 𝐔ꜱɪɴɢ 𝐘ᴏᴜʀ 𝐂ʀᴇᴅɪᴛꜱ!\n\n"
    "⚡ 𝐉ᴏɪɴ 𝐍ᴏᴡ 𝐀ɴᴅ 𝐔ꜱᴇ 𝐘ᴏᴜʀ 𝐑ᴇᴍᴀɪɴɪɴɢ 𝐂ʀᴇᴅɪᴛꜱ!\n\n"
    "❌ 6318808555059157803\n"
    "💎 6242480028362216755\n"
    "🚀 6231283430873635587\n"
    "⚡ 5260282846706175038"
)
SERVICE_UNAVAILABLE_MARKUP = InlineKeyboardMarkup(
    [[InlineKeyboardButton("🚀 𝐉ᴏɪɴ 𝐍ᴏᴡ", url="https://t.me/krishnaXotp/799")]]
)

BROADCAST_CONFIRM_PREFIX = "broadcast_confirm_"
BROADCAST_CANCEL_PREFIX = "broadcast_cancel_"
BROADCAST_ACTIVE = False


async def load_known_users(application: Application) -> None:
    """Load the existing recipient map used by the previous bot version."""
    try:
        await mongo_client.admin.command("ping")
        document = await users_collection.find_one(
            {"_id": "referral_data"}, {"data.users": 1}
        )
        data = document.get("data", {}) if isinstance(document, dict) else {}
        users = data.get("users", {}) if isinstance(data, dict) else {}
        application.bot_data["known_users"] = {
            int(user_id)
            for user_id in users
            if str(user_id).isdigit()
        } if isinstance(users, dict) else set()
        logger.info("Loaded %s broadcast recipients", len(application.bot_data["known_users"]))
    except Exception:
        application.bot_data["known_users"] = set()
        logger.exception("Could not load existing broadcast recipients")


async def remember_user(application: Application, user_id: int) -> None:
    """Add a first-time sender without replacing any existing referral data."""
    known_users = application.bot_data.setdefault("known_users", set())
    if user_id in known_users:
        return

    user_key = str(int(user_id))
    try:
        await users_collection.update_one(
            {"_id": "referral_data"},
            {
                "$setOnInsert": {
                    f"data.users.{user_key}": {
                        "balance": 0,
                        "refs": 0,
                        "referred": False,
                        "referrer_id": None,
                    }
                }
            },
            upsert=True,
        )
        known_users.add(user_id)
    except Exception:
        logger.exception("Could not save user %s for future broadcasts", user_id)


async def get_broadcast_recipients() -> list[int]:
    document = await users_collection.find_one(
        {"_id": "referral_data"}, {"data.users": 1}
    )
    data = document.get("data", {}) if isinstance(document, dict) else {}
    users = data.get("users", {}) if isinstance(data, dict) else {}
    if not isinstance(users, dict):
        return []
    return sorted({int(user_id) for user_id in users if str(user_id).isdigit()})


def message_description(message: Any) -> str:
    """Build a short plain-text preview without changing the broadcast payload."""
    text = message.text or message.caption or ""
    if text:
        text = text.strip()
        if len(text) > 500:
            text = text[:500] + "…"
        return f"Content preview:\n{text}"

    for attribute, label in (
        ("photo", "Photo"),
        ("video", "Video"),
        ("document", "Document"),
        ("audio", "Audio"),
        ("voice", "Voice message"),
        ("video_note", "Video note"),
        ("animation", "Animation"),
        ("sticker", "Sticker"),
    ):
        if getattr(message, attribute, None):
            return f"Content: {label}"
    return "Content: message"


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    user = update.effective_user
    if message is None or user is None:
        return

    # Keep the broadcast controls in the owner's private chat only.
    if message.chat.type != "private":
        return

    if user.id != OWNER_ID:
        await remember_user(context.application, user.id)
        await message.reply_text(
            SERVICE_UNAVAILABLE_TEXT,
            reply_markup=SERVICE_UNAVAILABLE_MARKUP,
        )
        return

    text = message.text or ""
    command = text.split(maxsplit=1)[0].split("@", 1)[0].casefold() if text else ""

    if command == "/cancel":
        context.user_data.pop("waiting_for_broadcast", None)
        context.user_data.pop("pending_broadcast", None)
        await message.reply_text("Broadcast cancelled. Nothing was sent.")
        return

    if command == "/broadcast":
        context.user_data["waiting_for_broadcast"] = True
        context.user_data.pop("pending_broadcast", None)
        await message.reply_text(
            "Send the message, photo, video, document, or other single item to broadcast.\n"
            "Use /cancel to stop."
        )
        return

    if context.user_data.get("waiting_for_broadcast"):
        context.user_data.pop("waiting_for_broadcast", None)
        broadcast_id = uuid.uuid4().hex[:12]
        context.user_data["pending_broadcast"] = {
            "id": broadcast_id,
            "chat_id": int(message.chat_id),
            "message_id": int(message.message_id),
            "created_at": time.time(),
        }
        try:
            recipient_count = len(await get_broadcast_recipients())
        except Exception:
            logger.exception("Could not count broadcast recipients")
            recipient_count = 0
        preview = (
            "Broadcast preview\n\n"
            f"Recipients: {recipient_count}\n"
            f"{message_description(message)}\n\n"
            "Send this to all saved users?"
        )
        keyboard = InlineKeyboardMarkup([[
            InlineKeyboardButton(
                "✅ Confirm & Send",
                callback_data=f"{BROADCAST_CONFIRM_PREFIX}{broadcast_id}",
            ),
            InlineKeyboardButton(
                "❌ Cancel",
                callback_data=f"{BROADCAST_CANCEL_PREFIX}{broadcast_id}",
            ),
        ]])
        await message.reply_text(preview, reply_markup=keyboard)
        return

    await message.reply_text("Owner controls: use /broadcast to send a message to saved users.")


async def send_broadcast(
    context: ContextTypes.DEFAULT_TYPE,
    status_message: Any,
    source_chat_id: int,
    source_message_id: int,
    recipients: list[int],
) -> None:
    global BROADCAST_ACTIVE
    sent = 0
    failed = 0
    total = len(recipients)

    for index, recipient_id in enumerate(recipients, start=1):
        try:
            await context.bot.copy_message(
                chat_id=recipient_id,
                from_chat_id=source_chat_id,
                message_id=source_message_id,
            )
            sent += 1
        except RetryAfter as exc:
            retry_after = exc.retry_after
            if isinstance(retry_after, timedelta):
                retry_after = retry_after.total_seconds()
            await asyncio.sleep(max(1.0, float(retry_after)))
            try:
                await context.bot.copy_message(
                    chat_id=recipient_id,
                    from_chat_id=source_chat_id,
                    message_id=source_message_id,
                )
                sent += 1
            except Exception:
                failed += 1
        except Exception:
            failed += 1

        if index % 25 == 0 or index == total:
            try:
                await status_message.edit_text(
                    f"Broadcast running…\nSent: {sent}\nFailed: {failed}\n"
                    f"Progress: {index}/{total}"
                )
            except Exception:
                logger.debug("Could not update broadcast progress", exc_info=True)
        await asyncio.sleep(0.05)

    try:
        await status_message.edit_text(
            f"Broadcast complete.\nTotal: {total}\nSent: {sent}\nFailed: {failed}"
        )
    except Exception:
        logger.debug("Could not display final broadcast status", exc_info=True)
    BROADCAST_ACTIVE = False


async def handle_broadcast_callback(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    global BROADCAST_ACTIVE
    query = update.callback_query
    if query is None:
        return
    if query.from_user.id != OWNER_ID:
        await query.answer("Owner only.", show_alert=True)
        return

    data = query.data or ""
    pending = context.user_data.get("pending_broadcast")
    expected_id = pending.get("id") if isinstance(pending, dict) else None
    if not expected_id or not data.endswith(expected_id):
        await query.answer("This preview is no longer active.", show_alert=True)
        return

    if data.startswith(BROADCAST_CANCEL_PREFIX):
        context.user_data.pop("pending_broadcast", None)
        await query.answer("Broadcast cancelled.")
        await query.edit_message_text("Broadcast cancelled. Nothing was sent.")
        return

    if not data.startswith(BROADCAST_CONFIRM_PREFIX):
        await query.answer()
        return

    if BROADCAST_ACTIVE:
        await query.answer("A broadcast is already running.", show_alert=True)
        return

    try:
        recipients = await get_broadcast_recipients()
    except Exception:
        logger.exception("Could not read broadcast recipients")
        await query.answer("Could not load the saved users.", show_alert=True)
        return

    context.user_data.pop("pending_broadcast", None)
    if not recipients:
        await query.answer("No saved users were found.", show_alert=True)
        await query.edit_message_text("No saved users were found; nothing was sent.")
        return

    BROADCAST_ACTIVE = True
    await query.answer("Broadcast started.")
    await query.edit_message_text(f"Broadcast running…\nRecipients: {len(recipients)}")
    await send_broadcast(
        context,
        query.message,
        int(pending["chat_id"]),
        int(pending["message_id"]),
        recipients,
    )


async def close_mongo_client(application: Application) -> None:
    mongo_client.close()


def build_application() -> Application:
    application = (
        ApplicationBuilder()
        .token(BOT_TOKEN)
        .post_init(load_known_users)
        .post_shutdown(close_mongo_client)
        .build()
    )
    application.add_handler(CallbackQueryHandler(handle_broadcast_callback))
    application.add_handler(
        MessageHandler(filters.ALL & filters.ChatType.PRIVATE, handle_message)
    )
    return application


def main() -> None:
    build_application().run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
