"""Small helpers for messages and buttons, used by bot.py and quiz_chat.py."""

from __future__ import annotations

import logging
from typing import Awaitable

from telegram import InlineKeyboardMarkup, Message
from telegram.constants import ParseMode
from telegram.error import BadRequest, TelegramError
from telegram.ext import ContextTypes

logger = logging.getLogger("bot")


async def say(context: ContextTypes.DEFAULT_TYPE, chat_id: int, text: str, buttons: InlineKeyboardMarkup | None = None) -> Message:
    return await context.bot.send_message(chat_id, text, parse_mode=ParseMode.HTML, reply_markup=buttons, disable_web_page_preview=True)


async def stop_loading(query) -> None:
    """Only stops the loading sign on a button, so it is no problem when this fails."""
    try:
        await query.answer()
    except TelegramError as exc:
        logger.info("Button not confirmed: %s", exc)


async def changes(edit: Awaitable) -> bool:
    """Waits for an edit. Telegram refuses one that changes nothing; that is no error, the result is just False."""
    try:
        await edit
    except BadRequest as exc:
        if "not modified" not in str(exc).lower():
            raise
        return False
    return True


async def take_press(query, left: InlineKeyboardMarkup | None = None) -> bool:
    """Each button works once: only the buttons in `left` stay. False after a double tap, when the first one did the work."""
    await stop_loading(query)
    return await changes(query.edit_message_reply_markup(left))


def without_button(query) -> InlineKeyboardMarkup | None:
    """The buttons of a message without the one that was pressed."""
    markup = getattr(query.message, "reply_markup", None)
    rows = [[b for b in row if b.callback_data != query.data] for row in markup.inline_keyboard] if markup else []
    rows = [row for row in rows if row]
    return InlineKeyboardMarkup(rows) if rows else None
