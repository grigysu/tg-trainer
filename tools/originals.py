"""Shows the posts behind an answer the way they were sent in the chat.

Telegram copies the messages themselves, so an album stays an album, captions and order stay, and
nothing is uploaded again. The saved files are only used when a message cannot be copied: it was
deleted, the chat forbids copying, or it comes from an import of older posts.
"""

from __future__ import annotations

import logging
from itertools import groupby
from pathlib import Path

from telegram import Bot, InlineKeyboardButton, InlineKeyboardMarkup, InputMediaDocument, InputMediaPhoto
from telegram.error import BadRequest, Forbidden

from tools.notes import NoteStore, Post, page_picture

ALBUM = 10  # the most pictures or files Telegram puts into one album
LINKS = 6  # buttons that open the chat

logger = logging.getLogger("originals")


async def send_originals(bot: Bot, to: int, places: list[tuple[Post, int]], store: NoteStore, first_line: str) -> None:
    """Sends one line and then the posts with the titles they belong to. `places` are posts with a PDF page number, or 0."""
    chats: dict[int, int] = {}  # the chat with the best place comes first
    wanted: dict[int, Post] = {}
    pages: dict[int, set[int]] = {}
    for post, page in places:
        chats.setdefault(post.chat_id, len(chats))
        chapter = store.section_with(post).posts
        for one in [*(p for p in chapter[:1] if p.is_title), post]:
            wanted[one.id] = one
        if page:
            pages.setdefault(post.id, set()).add(page)

    places_in_chat = {}  # one button for each chapter; it opens the chat at the first post that was used
    for post, _ in sorted(places, key=lambda x: (chats[x[0].chat_id], x[0].message_id)):
        if post.link:
            places_in_chat.setdefault(store.section_with(post).title or post.title, post.link)
    buttons = [[InlineKeyboardButton(f"↗ {title}"[:60], url=link)] for title, link in list(places_in_chat.items())[:LINKS]]
    await bot.send_message(to, first_line, reply_markup=InlineKeyboardMarkup(buttons) if buttons else None)
    run: list[Post] = []  # neighbours that go out together, or albums fall apart
    for post in sorted(wanted.values(), key=lambda p: (chats[p.chat_id], p.message_id)):
        if run and (run[-1].chat_id, run[-1].can_copy) != (post.chat_id, post.can_copy):
            await _send(bot, to, run)
            run = []
        run.append(post)
        if post.id in pages:  # the file as it was sent, then the pages the answer uses
            await _send(bot, to, run)
            run = []
            await _album(bot, to, [InputMediaPhoto(page_picture(post.path, n)) for n in sorted(pages[post.id])])
    await _send(bot, to, run)


async def _send(bot: Bot, to: int, posts: list[Post]) -> None:
    if posts and posts[0].can_copy:
        try:
            copies = await bot.copy_messages(to, posts[0].chat_id, [p.message_id for p in posts])
            if len(copies) == len(posts):
                return
            if copies:  # Telegram leaves out deleted messages without saying which
                await bot.delete_messages(to, [c.message_id for c in copies])
        except (BadRequest, Forbidden) as exc:
            logger.info("Chat %s cannot be copied (%s), so the saved files are sent", posts[0].chat_id, exc)
    await _send_saved(bot, to, posts)


async def _send_saved(bot: Bot, to: int, posts: list[Post]) -> None:
    for kind, group in groupby(posts, key=lambda p: "text" if p.kind == "text" else "file" if p.name else "photo"):
        if kind == "text":
            for post in group:
                await bot.send_message(to, post.caption[:4096], disable_web_page_preview=True)
            continue
        files = [(p, Path(p.path).read_bytes()) for p in group if p.path]
        await _album(bot, to, [
            InputMediaPhoto(content, caption=p.caption[:1024]) if kind == "photo"
            else InputMediaDocument(content, caption=p.caption[:1024], filename=p.name)
            for p, content in files
        ])


async def _album(bot: Bot, to: int, media: list) -> None:
    for start in range(0, len(media), ALBUM):
        part = media[start : start + ALBUM]
        if len(part) > 1:
            await bot.send_media_group(to, part)
        elif isinstance(part[0], InputMediaPhoto):
            await bot.send_photo(to, part[0].media, caption=part[0].caption)
        else:
            await bot.send_document(to, part[0].media, caption=part[0].caption)
