"""The Telegram bot. Run with `python bot.py`.

It turns lecture slides into a lesson package and emails it after approval, and it answers questions
from the notes in shared chats. This file only talks to people, checks who may see what and moves a
session between its states. The work is in agents/, and the quiz has its own file, quiz_chat.py.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from contextlib import suppress
from html import escape

import httpx
from telegram import BotCommand, ChatMember, InlineKeyboardButton, InlineKeyboardMarkup, Message, Update
from telegram.constants import ChatAction, ChatType, ParseMode
from telegram.error import BadRequest, Forbidden, NetworkError, RetryAfter, TelegramError, TimedOut
from telegram.ext import (
    Application, ApplicationHandlerStop, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler,
    TypeHandler, filters,
)
from telegram.request import HTTPXRequest

from agents import render
from agents.librarian import Librarian, TryLater
from agents.orchestrator import STEPS, Orchestrator
from agents.question_line import MOST_PER_PERSON, QuestionLine, Ticket
from agents.quiz import QuizMaker
from agents.state import LANGUAGES, LessonRequest, Session, State
from agents.texts import ASK_LANGUAGE, BUTTONS, t
from agents.texts import LANGUAGES as CHOSEN  # Armenian, English, Russian
from config import DATA_DIR, load_settings
from llm_backend import LLMError, LocalLLM
from quiz_chat import QuizChat
from telegram_ui import changes, say, stop_loading, take_press, without_button
from tools import notes
from tools.embeddings import Embedder
from tools.email import EmailError, is_valid_address, send_email
from tools.originals import send_originals
from tools.people import People
from tools.reports import Reports
from tools.run_log import RunLog
from tools.slides import SlideError, SlideIndex, parse_slides
from tools.spelling import DICTIONARY, Spelling
from tools.web_search import SearchError

logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)  # its INFO lines contain the bot token
logger = logging.getLogger("bot")

MAX_FILE_MB = 20  # Telegram does not let bots download larger files
MIN_MINUTES, MAX_MINUTES = 10, 240
BUTTON_BYTES = 64  # Telegram allows no more data behind a button
CHECK_AGAIN = 600  # seconds until a chat without the owner is checked again
SEAT_COMMANDS = {"/plan", "/research", "/send"}
FREE_BUTTONS = ("chat:", "src:", "notes:", "quiz:", "lang:", "report:")  # these need no seat

QUESTIONS = {
    "minutes": f"How long is the lesson, in minutes? ({MIN_MINUTES} to {MAX_MINUTES})",
    "audience": "Who is the audience? For example: 3rd-year computer science students, no deep learning yet",
    "language": "Which language should the package use?",
    "email": "Which email address should get the package?",
}
CHOICES = {
    "minutes": [("45", "45"), ("60", "60"), ("80", "80"), ("90", "90")],
    "language": [("English", "en"), ("Հայերեն", "hy"), ("Both", "both")],
    "email": [("Decide later", "later")],
}


# ---------------------------------------------------------------- helpers


def get_session(context: ContextTypes.DEFAULT_TYPE, chat_id: int) -> Session:
    sessions = context.bot_data.setdefault("sessions", {})
    if chat_id not in sessions:
        sessions[chat_id] = Session(chat_id, RunLog(str(chat_id)))
    return sessions[chat_id]


def keyboard(*rows: list[tuple[str, str]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton(text, callback_data=data) for text, data in row] for row in rows])


def language_of(context: ContextTypes.DEFAULT_TYPE, person: int) -> str:
    """The language this person chose at /start: hy, en, ru, or nothing yet."""
    return context.bot_data["people"].language(person)


def read_answer(name: str, text: str):
    """Turn a typed answer into a value. Raises ValueError with a message for the user."""
    text = " ".join(text.split())
    if name == "minutes":
        digits = "".join(c if c.isdigit() else " " for c in text).split()
        if len(digits) != 1 or not MIN_MINUTES <= int(digits[0]) <= MAX_MINUTES:
            raise ValueError(f"Please send one number from {MIN_MINUTES} to {MAX_MINUTES}, for example 45.")
        return int(digits[0])
    if name == "audience":
        if len(text) < 3:
            raise ValueError("Please describe the audience in a few words.")
        return text[:200]
    if name == "language":
        key = {"english": "en", "en": "en", "armenian": "hy", "hy": "hy", "հայերեն": "hy", "both": "both"}.get(text.lower())
        if key is None:
            raise ValueError("Please choose English, Armenian or both.")
        return key
    if text.lower() == "later":
        return ""
    if not is_valid_address(text):
        raise ValueError("This does not look like an email address. Example: name@example.com")
    return text


# --------------------------------------------------------------- commands


def take_seat(context: ContextTypes.DEFAULT_TYPE, chat_id: int) -> bool:
    """Give this chat a seat, or return False when all seats are taken.

    A seat is free again after sending, after discarding, or after some quiet minutes.
    It is never taken away while the bot is working on the package.
    """
    settings = context.bot_data["settings"]
    seats: dict[int, float] = context.bot_data.setdefault("seats", {})  # chat -> last activity
    sessions = context.bot_data.get("sessions", {})
    now = time.monotonic()
    for other, last in list(seats.items()):
        working = other in sessions and sessions[other].state is State.RUNNING
        if not working and now - last > settings.seat_minutes * 60:
            del seats[other]
    if chat_id not in seats and len(seats) >= settings.max_users:
        return False
    seats[chat_id] = now
    return True


def leave_seat(context: ContextTypes.DEFAULT_TYPE, chat_id: int) -> None:
    context.bot_data.get("seats", {}).pop(chat_id, None)


def needs_seat(update: Update, context: ContextTypes.DEFAULT_TYPE, command: str) -> bool:
    """Lesson plans take minutes. Questions about notes take seconds, so they wait in line instead."""
    if update.callback_query:
        return not (update.callback_query.data or "").startswith(FREE_BUTTONS)
    if command or not update.message:
        return command in SEAT_COMMANDS
    is_report = update.effective_chat.id in context.bot_data["reports"].waiting
    is_detail = bool(update.message.text and get_session(context, update.effective_chat.id).waiting_for)  # an answer for /plan
    return is_detail and not is_report or update.message.document is not None


async def guard(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Runs before every handler: who may use the bot, and is there a free seat?"""
    settings = context.bot_data["settings"]
    user, chat = update.effective_user, update.effective_chat
    if update.poll_answer:
        return  # an answer in a quiz; it has no chat, and quiz_chat.py knows whose quiz it is
    if chat is not None and chat.type != ChatType.PRIVATE:
        message = update.effective_message
        if update.my_chat_member:
            await bot_was_moved(update, context)
        elif chat.id in watched_chats(context) or (context.bot_data.get("librarian") and await watch_if_shared(context, chat)):
            store = context.bot_data["librarian"].store
            if message and message.migrate_to_chat_id:
                store.move_chat(chat.id, message.migrate_to_chat_id, chat.title or "")
            else:
                if chat.title and store.title(chat.id) != chat.title:  # it has a new name, or comes from NOTES_CHAT_IDS
                    store.watch(chat.id, chat.title)
                collect_note(message, context)
    if chat is None or chat.type != ChatType.PRIVATE:
        raise ApplicationHandlerStop  # one chat must be one person
    if user is None or not (settings.allow_everyone or user.id in settings.allowed_ids):
        if update.message and user:
            await update.message.reply_text(
                f"This bot is private. Your Telegram ID is {user.id}. "
                "To get access, it has to be added to ALLOWED_TELEGRAM_IDS in the .env file."
            )
        raise ApplicationHandlerStop

    text = (update.message.text or "") if update.message else ""
    command = text.split()[0].split("@")[0].lower() if text.startswith("/") else ""
    if command:
        context.bot_data["reports"].waiting.pop(chat.id, None)  # the person does something else, so the next text is no report
    if needs_seat(update, context, command) and not take_seat(context, chat.id):
        who = "Someone else is" if settings.max_users == 1 else f"{settings.max_users} other people are"
        busy = f"{who} using me now. Please try again in about {settings.seat_minutes:g} minutes."
        if update.callback_query:
            await update.callback_query.answer(busy, show_alert=True)  # the button stays usable
        else:
            await update.message.reply_text(f"⏳ {busy}")
        raise ApplicationHandlerStop


# ----------------------------------------------------------- course notes


def watched_chats(context: ContextTypes.DEFAULT_TYPE) -> set[int]:
    librarian: Librarian | None = context.bot_data.get("librarian")
    return context.bot_data["settings"].notes_chats | librarian.store.watched() if librarian else set()


async def is_member(context: ContextTypes.DEFAULT_TYPE, chat_id: int, user_id: int) -> bool:
    try:
        member = await context.bot.get_chat_member(chat_id, user_id)
    except (BadRequest, Forbidden):  # after any other error nobody knows, so do not say that there are no notes
        return False  # the bot is not in this chat any more, or may not see its members
    return member.status not in {ChatMember.LEFT, ChatMember.BANNED} and getattr(member, "is_member", True)


async def bot_was_moved(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Somebody added the bot to a group or removed it."""
    chat, change = update.effective_chat, update.my_chat_member
    role, person = change.new_chat_member.status, change.from_user.id
    logger.info("Bot is now %s in %s '%s', ID %s, changed by person %s", role, chat.type, chat.title, chat.id, person)
    librarian: Librarian | None = context.bot_data.get("librarian")
    if librarian is None:
        return
    if role in {ChatMember.LEFT, ChatMember.BANNED}:
        librarian.store.unwatch(chat.id)
    elif chat.id not in watched_chats(context):
        await watch_if_shared(context, chat, added_by=person)


async def watch_if_shared(context: ContextTypes.DEFAULT_TYPE, chat, added_by: int = 0) -> bool:
    """Start to collect a chat. It is stored once, for all its members.

    With NOTES_OWNER_IDS=* every chat counts. With a list of people, only the chats they are in.
    """
    settings = context.bot_data["settings"]
    checked: dict[int, float] = context.bot_data.setdefault("checked", {})
    if not settings.notes_from_everyone:
        if not added_by and time.monotonic() - checked.get(chat.id, -CHECK_AGAIN) < CHECK_AGAIN:
            return False
        checked[chat.id] = time.monotonic()
    tell = [added_by] if added_by and settings.notes_from_everyone else []
    for owner in () if settings.notes_from_everyone else settings.notes_owners:
        if owner == added_by or await is_member(context, chat.id, owner):
            tell = [owner]
            break
    else:
        if not settings.notes_from_everyone:
            logger.info("Chat %s is not collected: no owner is in it", chat.id)
            return False
    context.bot_data["librarian"].store.watch(chat.id, chat.title or "")
    for person in tell:
        language = language_of(context, person)
        news = t(language, "collect_added" if person == added_by else "collect_shared", name=escape(chat.title or "?"))
        with suppress(TelegramError):  # this person may not have opened a private chat with the bot
            await say(context, person, f"{news} {t(language, 'collect_rules')}")
    return True


def collect_note(message: Message | None, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Saves one post for the notes agent. Reading it happens later, next to the bot."""
    librarian: Librarian | None = context.bot_data.get("librarian")
    if message is None or librarian is None:
        return
    if message.from_user and message.from_user.is_bot and not message.sender_chat:  # anonymous admins look like a bot, too
        return
    caption = (message.text or message.caption or "").strip()
    file = message.photo[-1] if message.photo else message.document
    name = (message.document.file_name or "file") if message.document else ""
    too_big = file is not None and (file.file_size or 0) > MAX_FILE_MB * 1024 * 1024
    problem = f"Larger than {MAX_FILE_MB} MB, Telegram does not give it to bots" if too_big else ""
    post = notes.sort_post(caption, name, bool(message.photo), problem)
    if post is None:
        return  # chatter, stickers, voice messages
    post |= {"chat_id": message.chat_id, "message_id": message.message_id, "date": message.date.isoformat(), "caption": caption}
    if file:
        post |= {"name": name, "file_id": file.file_id, "file_key": file.file_unique_id}
    answered = message.reply_to_message
    if message.is_topic_message:  # a group with forum topics
        created = answered.forum_topic_created if answered else None
        post["thread"] = librarian.store.thread(message.chat_id, message.message_thread_id, created.name if created else "")
    if answered and not answered.forum_topic_created:
        post["reply_to"] = answered.message_id
    if librarian.store.add(**post):
        librarian.wake.set()


async def shared_chats(context: ContextTypes.DEFAULT_TYPE, user_id: int) -> list[int]:
    """The collected chats this person is in. The bot is public, the notes are not."""
    return [chat_id for chat_id in sorted(watched_chats(context)) if await is_member(context, chat_id, user_id)]


async def chats_for_answers(context: ContextTypes.DEFAULT_TYPE, user_id: int) -> tuple[set[int], str]:
    """The chats this person uses for answers, or a text that says why there are none."""
    if context.bot_data.get("librarian") is None:
        return set(), t(language_of(context, user_id), "notes_off")
    shared = await shared_chats(context, user_id)
    if not shared:
        return set(), t(language_of(context, user_id), "no_chats")
    used = set(shared) - context.bot_data["librarian"].store.hidden(user_id)
    return used, "" if used else t(language_of(context, user_id), "all_off")


async def notes_list(context: ContextTypes.DEFAULT_TYPE, person: int) -> tuple[str, InlineKeyboardMarkup | None]:
    """/notes: what the bot is doing and what it has from each chat. A button opens the titles of a chat."""
    language, librarian = language_of(context, person), context.bot_data.get("librarian")
    if librarian is None:
        return t(language, "notes_off"), None
    chats = await shared_chats(context, person)
    if not chats:
        return t(language, "no_chats"), None
    counts, llm = librarian.store.counts(set(chats)), context.bot_data["llm"]
    is_on = await llm.is_ready()
    unreadable = counts.get("picture", 0) if is_on and not await llm.can_see() else 0
    left = sum(counts.get(status, 0) for status in ("new", "read", "picture", "unclear")) - unreadable
    infos = [librarian.store.chat_info(chat_id, person) for chat_id in chats]
    return render.notes_overview(infos, left, unreadable, is_on, language), keyboard(*[[(f"▸ {i.title}"[:60], f"notes:{i.chat_id}")] for i in infos])


async def show_notes(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await say(context, update.effective_chat.id, *await notes_list(context, update.effective_user.id))


async def press_notes_list(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Opens the titles of one chat in the same message, or goes back to the overview."""
    query, person = update.callback_query, update.effective_user.id
    chat_id = query.data.partition(":")[2]
    await stop_loading(query)
    if chat_id and context.bot_data.get("librarian") and int(chat_id) in await shared_chats(context, person):
        store, language, one = context.bot_data["librarian"].store, language_of(context, person), {int(chat_id)}
        text = render.chat_titles(store.title(int(chat_id)) or chat_id, store.topics(one, in_order=True), store.counts(one).get("failed", 0), store.failures(one), chat_id.startswith("-100"), language)
        buttons = keyboard([(t(language, "back"), "notes:")])
    else:
        text, buttons = await notes_list(context, person)
    await changes(query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=buttons))


async def chat_list(context: ContextTypes.DEFAULT_TYPE, user_id: int) -> tuple[str, InlineKeyboardMarkup | None]:
    store = context.bot_data["librarian"].store
    infos = [store.chat_info(chat_id, user_id) for chat_id in await shared_chats(context, user_id)]
    rows = [[(f"{'⬜' if i.hidden else '✅'} {i.title}"[:60], f"chat:{i.chat_id}")] for i in infos]
    return render.chat_list(infos, language_of(context, user_id)), keyboard(*rows) if rows else None


async def show_chats(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    person, text, buttons = update.effective_user.id, "", None
    if context.bot_data.get("librarian"):
        text, buttons = await chat_list(context, person)
    await say(context, update.effective_chat.id, text or t(language_of(context, person), "notes_off"), buttons)


async def ask(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    question = " ".join(context.args or [])
    if question:
        await answer_from_notes(update, context, question)
    else:
        await say(context, update.effective_chat.id, t(language_of(context, update.effective_user.id), "ask_example"))


async def answer_from_notes(update: Update, context: ContextTypes.DEFAULT_TYPE, question: str) -> None:
    """Questions need no seat. When the model is busy they wait in line."""
    session = get_session(context, update.effective_chat.id)
    chats, problem = await chats_for_answers(context, update.effective_user.id)
    if not chats:
        await say(context, session.chat_id, problem)
        return
    line: QuestionLine = context.bot_data["line"]
    ticket = line.join(session.chat_id)
    if ticket is None:
        await say(context, session.chat_id, t(language_of(context, session.chat_id), "too_many", most=MOST_PER_PERSON))
        return
    context.application.create_task(answer_in_turn(context, session, line, ticket, question[:500], chats), update=update)


async def answer_in_turn(
    context: ContextTypes.DEFAULT_TYPE, session: Session, line: QuestionLine, ticket: Ticket, question: str, chats: set[int]
) -> None:
    language = language_of(context, session.chat_id)
    text, buttons = t(language, "ask_failed"), None
    try:
        ticket.note = await say(context, session.chat_id, line_text(line.place(ticket), language))
        waited = not ticket.turn.done()
        await ticket.turn
        if waited:
            with suppress(TelegramError):
                await ticket.note.edit_text(line_text(0, language))
        reply = await context.bot_data["librarian"].answer(question, chats, CHOSEN.get(language, ""))
        session.log.add("Notes", "done", f"{len(reply.sources)} sources" if reply.text else "no answer in the notes")
        store = context.bot_data["librarian"].store
        text = render.notes_answer(reply, language, {chat: store.title(chat) for chat in chats})
        shown = {"kind": "answer", "question": question, "answer": reply.text or "(the notes do not answer this)", "chosen language": language, **reply.trace}
        rows = [[(t(language, "originals"), originals_data(reply.sources))]] if reply.sources else []
        buttons = keyboard(*rows, [(t(language, "report"), f"report:{context.bot_data['reports'].remember(session.chat_id, shown)}")])
    except LLMError as exc:
        session.log.add("Notes", "error", str(exc))
        text = t(language, "model_problem")
    except Exception:
        logger.exception("A question was not answered")
    finally:
        if ticket in line.waiting:  # it failed before its turn
            line.waiting.remove(ticket)
        else:
            line.done()
        try:
            if ticket.note:
                await ticket.note.edit_text(text, parse_mode=ParseMode.HTML, disable_web_page_preview=True, reply_markup=buttons)
        finally:
            for other in list(line.waiting):
                if other.note:
                    with suppress(TelegramError):
                        await other.note.edit_text(line_text(line.place(other), language_of(context, other.chat_id)))


def line_text(place: int, language: str = "") -> str:
    return t(language, "in_line", place=place) if place else t(language, "looking")


def originals_data(sources: list[notes.Found]) -> str:
    """The posts behind an answer, best first, as many as fit behind a button: src:12,15.3 is post 12 and page 3 of post 15."""
    data = "src:"
    for place in dict.fromkeys(f"{f.post.id}.{f.page}" if f.page else str(f.post.id) for f in sources):
        longer = f"{data},{place}" if data != "src:" else data + place
        if len(longer) > BUTTON_BYTES:
            break
        data = longer
    return data


async def press_notes_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Switches a chat on or off, or shows the originals an answer comes from."""
    query, person = update.callback_query, update.effective_user.id
    action, value = query.data.split(":")
    librarian: Librarian | None = context.bot_data.get("librarian")
    await stop_loading(query)
    if librarian is None:
        return
    allowed = set(await shared_chats(context, person))  # checked every time: the person may have left the chat
    if action == "chat":
        if int(value) in allowed:
            librarian.store.switch(person, int(value))
        text, buttons = await chat_list(context, person)
        await changes(query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=buttons))
        return
    places = [(librarian.store.post(int(number)), int(page or 0)) for number, _, page in (x.partition(".") for x in value.split(","))]
    places = [(post, page) for post, page in places if post and post.chat_id in allowed]
    if not places:
        await say(context, update.effective_chat.id, t(language_of(context, person), "no_originals"))
        return
    if not await changes(query.edit_message_reply_markup(without_button(query))):
        return  # a double tap
    try:
        await send_originals(context.bot, update.effective_chat.id, places, librarian.store, t(language_of(context, person), "sources"))
    except TelegramError:
        with suppress(TelegramError):
            await query.edit_message_reply_markup(getattr(query.message, "reply_markup", None))  # so it can be pressed again
        raise


# ---------------------------------------------------------------- reports


async def report(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/report is about the last answer or quiz question. The text can follow at once or in the next message."""
    person, reports = update.effective_user.id, context.bot_data["reports"]
    reports.waiting[person] = reports.latest(person)
    if context.args:
        await finish_report(context, person, " ".join(context.args))
    else:
        await ask_for_report(context, person)


async def ask_for_report(context: ContextTypes.DEFAULT_TYPE, person: int) -> None:
    language, about = language_of(context, person), context.bot_data["reports"].waiting[person]
    buttons = [(t(language, "cancel"), "report:cancel")]
    if about:
        buttons.insert(0, (t(language, "report_plain"), "report:plain"))
    await say(context, person, t(language, "report_ask" if about else "report_ask_general"), keyboard(buttons))


async def press_report(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query, person, reports = update.callback_query, update.effective_user.id, context.bot_data["reports"]
    language, key = language_of(context, person), query.data.partition(":")[2]
    if key not in {"plain", "cancel"}:
        await stop_loading(query)
        if reports.knows(person, key):
            reports.waiting[person] = key
            await ask_for_report(context, person)
        else:
            await say(context, person, t(language, "report_gone"))
        return
    if not await take_press(query) or person not in reports.waiting:
        return
    if key == "plain":
        await finish_report(context, person, "")
    else:
        del reports.waiting[person]
        await say(context, person, t(language, "report_cancelled"))


async def finish_report(context: ContextTypes.DEFAULT_TYPE, person: int, comment: str) -> None:
    session = get_session(context, person)
    saved = context.bot_data["reports"].save(person, comment[:2000], session.log.events[-12:], session.package.content if session.package else None)
    logger.info("Report %s is saved", saved["number"])
    await say(context, person, t(language_of(context, person), "report_thanks", number=saved["number"]))


# ------------------------------------------------------- start and language


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """The first time it asks for the language, and the button brings the introduction."""
    language = language_of(context, update.effective_user.id)
    if language:
        await introduce(context, update.effective_chat.id, language)
    else:
        await ask_language(update, context)


async def introduce(context: ContextTypes.DEFAULT_TYPE, chat_id: int, language: str) -> None:
    await say(context, chat_id, f"{t(language, 'start')}\n\n{t(language, 'language')}")


async def ask_language(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await say(context, update.effective_chat.id, ASK_LANGUAGE, keyboard([(name, f"lang:{key}") for name, key in BUTTONS]))


async def press_language(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query, person = update.callback_query, update.effective_user.id
    language = query.data.split(":")[1]
    if language not in CHOSEN or not await take_press(query):
        return
    first_time = not language_of(context, person)
    context.bot_data["people"].choose(person, language)
    if first_time:
        await introduce(context, update.effective_chat.id, language)
    else:
        await say(context, update.effective_chat.id, t(language, "language"))


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    text = t(
        language_of(context, update.effective_user.id), "help", megabytes=MAX_FILE_MB, shortest=MIN_MINUTES, longest=MAX_MINUTES,
        people=context.bot_data["settings"].max_users,
    )
    await say(context, update.effective_chat.id, text)


# ---------------------------------------------------------- lesson package


async def status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    session = get_session(context, update.effective_chat.id)
    ready = await context.bot_data["llm"].is_ready()
    lines = [f"<b>State:</b> {session.state.value}", f"<b>Local model:</b> {'ready' if ready else 'not running'}"]
    if session.deck:
        lines.append(f"<b>File:</b> {escape(session.deck.name)} ({len(session.deck.slides)} slides, {session.deck.page_count} pages)")
    else:
        lines.append("<b>File:</b> none")
    if session.request.minutes:
        r = session.request
        lines.append(f"<b>Lesson:</b> {r.minutes} min · {escape(r.audience or '?')} · {LANGUAGES.get(r.language, '?')} · {escape(r.email or 'no email yet')}")
    recent = [e for e in session.log.events if e["status"] in {"done", "warning", "error"}][-8:]
    if recent:
        marks = {"done": "✅", "warning": "⚠️", "error": "❌"}
        lines.append("\n<b>Last steps</b>")
        for e in recent:
            seconds = f" ({e['seconds']} s)" if "seconds" in e else ""
            lines.append(f"{marks[e['status']]} {e['step']}{seconds} {escape(e['detail'])}".rstrip())
    error = session.log.last_error()
    lines.append(f"\n<b>Last error:</b> {escape(error['detail']) if error else 'none'}")
    await say(context, session.chat_id, "\n".join(lines))


async def receive_file(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    session = get_session(context, update.effective_chat.id)
    document = update.message.document
    if session.state is State.RUNNING:
        await say(context, session.chat_id, "I am still working on the last package. Please send the file after that.")
        return
    name = document.file_name or "slides"
    if (document.file_size or 0) > MAX_FILE_MB * 1024 * 1024:
        await say(context, session.chat_id, f"This file is larger than {MAX_FILE_MB} MB. Please send a smaller one.")
        return
    await context.bot.send_chat_action(session.chat_id, ChatAction.TYPING)
    try:
        content = bytes(await (await document.get_file()).download_as_bytearray())
        folder = DATA_DIR / "uploads"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / hashlib.sha256(content).hexdigest()[:16]  # never use the sender's file name on disk
        path.write_bytes(content)
        try:
            deck = parse_slides(path, name)
        finally:
            path.unlink()
    except SlideError as exc:
        session.log.add("Upload", "error", f"{name}: {exc}")
        kept = f"\n\nI still have your earlier file, {escape(session.deck.name)}." if session.deck else ""
        await say(context, session.chat_id, f"❌ {escape(str(exc))}{kept}")
        return

    session.move(State.READY)
    session.deck, session.index = deck, SlideIndex(deck)
    session.package, session.waiting_for, session.request = None, None, LessonRequest()
    session.log.add("Upload", "done", f"{name}: {len(deck.slides)} slides from {deck.page_count} pages")
    warnings = "".join(f"\n⚠️ {escape(x)}" for x in deck.warnings)
    pages = f" ({deck.page_count} pages)" if deck.page_count != len(deck.slides) else ""
    await say(
        context, session.chat_id, f"✅ {escape(name)}: {len(deck.slides)} slides{pages}.{warnings}\n\nNext: /plan or /research"
    )


async def plan(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    session = get_session(context, update.effective_chat.id)
    if session.state is State.RUNNING:
        await say(context, session.chat_id, "I am already working on a package. /status shows the progress.")
        return
    if session.deck is None:
        await say(context, session.chat_id, "Please send me your slides first, as PDF or PPTX.")
        return
    request = LessonRequest()
    values = [x.strip() for x in " ".join(context.args or []).split("|")]
    for name, value in zip(("minutes", "audience", "language", "email"), values):
        if value:
            try:
                setattr(request, name, read_answer(name, value))
            except ValueError as exc:
                await say(context, session.chat_id, escape(str(exc)))
                break
    session.request = request
    session.move(State.ASKING)
    await ask_next(context, session)


def stop_asking(context: ContextTypes.DEFAULT_TYPE, chat_id: int) -> None:
    """A quiz starts, so the next message is not a lesson detail any more. /plan asks again."""
    get_session(context, chat_id).waiting_for = None


async def ask_next(context: ContextTypes.DEFAULT_TYPE, session: Session) -> None:
    """Ask for the next missing detail, or start the work when nothing is missing."""
    name = session.request.next_question()
    session.waiting_for = name
    if name is None:
        await begin_work(context, session)
        return
    choices = CHOICES.get(name)
    if name == "language":  # the chosen language comes first
        choices = sorted(choices, key=lambda choice: choice[1] != language_of(context, session.chat_id))
    buttons = keyboard([(text, f"answer:{name}:{value}") for text, value in choices]) if choices else None
    await say(context, session.chat_id, QUESTIONS[name], buttons)


async def research(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    session = get_session(context, update.effective_chat.id)
    topic = " ".join(context.args or "")[:200]
    if session.state is State.RUNNING:
        await say(context, session.chat_id, "I am working on a package now. Please try again after that.")
        return
    if topic:
        title, concepts = topic, [topic]
    elif session.package:
        content = session.package.content
        title, concepts = content["title"], [c["name"] for c in content["concepts"]]
    elif session.deck:
        titles = list(dict.fromkeys(s.title for s in session.deck.slides))
        title, concepts = titles[0], titles[1:12]
    else:
        await say(context, session.chat_id, "Send me slides first, or add a topic: <code>/research transfer learning</code>")
        return
    note = await say(context, session.chat_id, "🔎 Searching and opening the pages…")

    async def work() -> None:
        text = "❌ Something went wrong. Please try again."
        try:
            audience = session.request.audience or "university students"
            links = await context.bot_data["agent"].research(title, concepts, audience, session.log)
            session.log.add("Web research", "done", f"{len(links)} links for {title}")
            text = render.links_text(links)
        except (SearchError, LLMError) as exc:
            session.log.add("Web research", "error", str(exc))
            text = f"❌ {escape(str(exc))}"
        except Exception:
            logger.exception("The web research failed")
        await note.edit_text(text, parse_mode=ParseMode.HTML, disable_web_page_preview=True)

    context.application.create_task(work(), update=update)


async def send(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    session = get_session(context, update.effective_chat.id)
    if session.package is None or session.state in {State.RUNNING, State.ASKING, State.READY}:
        await say(context, session.chat_id, "There is no finished package yet. Start with /plan.")
        return
    if context.args:
        await set_recipient(context, session, context.args[0])
    elif session.state is State.PREVIEW:
        await say(context, session.chat_id, "Please approve the preview first.")
        await show_email(context, session)
    elif session.state is State.SENT:
        await say(context, session.chat_id, "This package is already sent. To send it again, approve it again:")
        await show_email(context, session)
    else:
        await deliver(context, session)


# --------------------------------------------------------- answers, buttons


async def receive_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    session = get_session(context, update.effective_chat.id)
    name, text = session.waiting_for, update.message.text
    reply_to = update.message.reply_to_message.message_id if update.message.reply_to_message else 0
    if session.chat_id in context.bot_data["reports"].waiting:
        await finish_report(context, session.chat_id, text)
    elif name == "change":
        session.waiting_for = None
        await begin_work(context, session, wish=text[:1000])
    elif name == "recipient":
        await set_recipient(context, session, text)
    elif name:
        await take_answer(context, session, name, text)
    elif context.bot_data["quiz"] and context.bot_data["quiz"].takes(session.chat_id, reply_to):
        await context.bot_data["quiz"].receive_text(update, context, text, reply_to)
    elif context.bot_data.get("librarian"):
        await answer_from_notes(update, context, text)
    else:
        await say(context, session.chat_id, "Send me slides as PDF or PPTX, or use /plan. /help shows all commands.")


async def take_answer(context: ContextTypes.DEFAULT_TYPE, session: Session, name: str, text: str) -> None:
    try:
        setattr(session.request, name, read_answer(name, text))
    except ValueError as exc:
        await say(context, session.chat_id, escape(str(exc)))
        return
    await ask_next(context, session)


async def not_understood(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """A photo, a voice message or an unknown command."""
    await say(context, update.effective_chat.id, t(language_of(context, update.effective_user.id), "not_understood"))


async def set_recipient(context: ContextTypes.DEFAULT_TYPE, session: Session, text: str) -> None:
    """A new address always needs a new approval."""
    address = text.strip()
    if not is_valid_address(address):
        await say(context, session.chat_id, "This does not look like an email address. Example: name@example.com")
        return
    session.waiting_for = None
    session.request.email = session.package.request.email = address
    if session.state is not State.PREVIEW:
        session.move(State.PREVIEW)
    await show_email(context, session)


async def press_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    session = get_session(context, update.effective_chat.id)
    action, *rest = query.data.split(":")
    if not await take_press(query):
        return
    if action == "answer":
        name, value = rest
        if session.state is State.ASKING and session.waiting_for == name:
            await take_answer(context, session, name, value)
        return
    if session.package is None or int(rest[0]) != session.version or session.state is State.RUNNING:
        await say(context, session.chat_id, "This preview is out of date. Please use the newest one.")
        return
    if action == "approve":
        await approve(context, session)
    elif action == "change":
        session.waiting_for = "change"
        await say(context, session.chat_id, "What should I change? For example: more time for the exercise, simpler examples")
    elif action == "discard":
        session.package, session.waiting_for = None, None
        session.move(State.READY)
        leave_seat(context, session.chat_id)
        await say(context, session.chat_id, "Discarded. Nothing was sent. Your slides are still here: /plan")
    elif session.state is State.APPROVED:
        await deliver(context, session)
    elif session.state is State.SENT:
        await say(context, session.chat_id, "This package is already sent. To send it again, use /send.")
    else:
        await say(context, session.chat_id, "Please approve the preview first.")


async def approve(context: ContextTypes.DEFAULT_TYPE, session: Session) -> None:
    address = session.package.request.email
    if not address:
        session.waiting_for = "recipient"
        await say(context, session.chat_id, "There is no email address yet. Which address should get the package?")
        return
    session.waiting_for = None  # nothing else is asked any more, like the wish after "Change the plan"
    if session.state is not State.PREVIEW:
        session.move(State.PREVIEW)
    session.move(State.APPROVED)
    session.log.add("Approval", "done", f"for {address}")
    await say(
        context, session.chat_id, f"👍 Approved. Press the button or use /send to email it to {escape(address)}.",
        keyboard([(f"📧 Send to {address}"[:60], f"send:{session.version}")]),
    )


# ------------------------------------------------------------- the real work


async def begin_work(context: ContextTypes.DEFAULT_TYPE, session: Session, wish: str = "") -> None:
    llm: LocalLLM = context.bot_data["llm"]
    if not await llm.is_ready():
        session.log.add("Local model", "error", "The local model server is not running.")
        await say(context, session.chat_id, "❌ The local model server is not running. Start it, then use /plan again.")
        if session.state is State.ASKING:
            session.move(State.READY)
        return
    before = session.state
    session.move(State.RUNNING)
    # Runs next to the bot, so /status and other chats still get answers.
    context.application.create_task(work_and_keep_seat(context, session, wish, before))


async def work_and_keep_seat(context: ContextTypes.DEFAULT_TYPE, session: Session, wish: str, before: State) -> None:
    try:
        await run_agent(context, session, wish, before)
    except Exception as exc:
        logger.exception("The package was not shown")
        with suppress(TelegramError):
            if session.state is State.PREVIEW:
                await say(context, session.chat_id, "❌ Telegram did not take the whole preview, but the package is ready. /send shows the email again.")
            else:
                await tell_error(context, session.chat_id, exc)
    finally:
        if session.state is State.RUNNING:
            session.move(State.READY)
        take_seat(context, session.chat_id)  # the quiet minutes start when the result arrives


async def run_agent(context: ContextTypes.DEFAULT_TYPE, session: Session, wish: str, before: State) -> None:
    agent: Orchestrator = context.bot_data["agent"]
    marks: dict[str, str] = {}
    steps = ["Revision", "Email draft", "Translation"] if wish else STEPS
    if session.request.language == "en":
        steps = [s for s in steps if s != "Translation"]

    def progress_text() -> str:
        return "<b>Working on it</b>\n" + "\n".join(f"{marks.get(s, '▫️')} {s}" for s in steps)

    board = None
    with suppress(TelegramError):  # a missed progress message must not stop the work
        board = await say(context, session.chat_id, progress_text())

    async def progress(step: str, event: str) -> None:
        marks[step] = {"start": "⏳", "done": "✅", "warning": "⚠️"}[event]
        if board:
            with suppress(TelegramError):
                await board.edit_text(progress_text(), parse_mode=ParseMode.HTML)

    try:
        package = await (agent.change(session, wish, progress) if wish else agent.build(session, progress))
        files = make_files(package)
    except Exception as exc:
        known = isinstance(exc, LLMError)
        if not known:
            logger.exception("The workflow failed")
        reason = str(exc) if known else "Something went wrong inside the bot."
        session.log.add("Package", "error", reason)
        session.move(State.READY)
        if wish and before is not State.READY:  # the earlier package is still good
            session.state = State.PREVIEW
            await say(context, session.chat_id, f"❌ {escape(reason)}\nYour earlier version is unchanged.")
            await show_email(context, session)
        else:
            await say(context, session.chat_id, f"❌ {escape(reason)}\nYour slides are still here. Use /plan to try again.")
        return

    session.package = package
    session.move(State.PREVIEW)
    total = round(sum(seconds for _, seconds in package.timings))
    session.log.add("Package", "done", f"ready after {total} s")
    for text in render.preview(package):
        await say(context, session.chat_id, text)
    name, content, _ = files[0]
    await context.bot.send_document(session.chat_id, content, filename=name, caption="The full package")
    await show_email(context, session)


def make_files(package) -> list[tuple[str, bytes, str]]:
    stem = render.file_stem(package)
    return [
        (f"{stem}.pdf", render.to_pdf(package), "application/pdf"),
        (f"{stem}.md", render.to_markdown(package).encode("utf-8"), "text/markdown"),
    ]


async def show_email(context: ContextTypes.DEFAULT_TYPE, session: Session) -> None:
    """The email preview with the approval buttons."""
    session.version += 1
    v = session.version
    text = render.email_preview(session.package, context.bot_data["settings"].sender_name)
    buttons = keyboard(
        [("✅ Approve", f"approve:{v}")], [("✏️ Change the plan", f"change:{v}"), ("🗑 Discard", f"discard:{v}")]
    )
    await say(context, session.chat_id, text, buttons)


async def deliver(context: ContextTypes.DEFAULT_TYPE, session: Session) -> None:
    settings, package = context.bot_data["settings"], session.package
    subject, body = render.email_text(package, settings.sender_name)
    try:
        result = await send_email(settings, package.request.email, subject, body, make_files(package))
    except EmailError as exc:
        session.log.add("Email", "error", str(exc))
        await say(context, session.chat_id, f"❌ {escape(str(exc))}\nThe package is still approved. Use /send to try again.")
        return
    session.move(State.SENT)
    leave_seat(context, session.chat_id)
    session.log.add("Email", "done", result)
    await say(context, session.chat_id, f"✅ {escape(result)}\nRecipient: {escape(package.request.email)}")


def is_connection_problem(error: BaseException | None) -> bool:
    return isinstance(error, (TimedOut, RetryAfter)) or type(error) is NetworkError  # its other subclass is a refused request


async def tell_error(context: ContextTypes.DEFAULT_TYPE, chat_id: int, error: BaseException | None) -> None:
    is_slow = is_connection_problem(error)
    detail = "Telegram did not answer in time" if is_slow else f"Unexpected error: {type(error).__name__}"
    get_session(context, chat_id).log.add("Bot", "error", detail)
    await say(context, chat_id, t(language_of(context, chat_id), "telegram_slow" if is_slow else "went_wrong"))


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.error("Unexpected error", exc_info=context.error)
    private = isinstance(update, Update) and update.effective_chat and update.effective_chat.type == ChatType.PRIVATE
    if private:  # never write into a chat with notes
        await tell_error(context, update.effective_chat.id, context.error)


# ------------------------------------------------------------------ start-up


async def after_start(app: Application) -> None:
    await app.bot.set_my_commands(
        [
            BotCommand("start", "What this bot does"),
            BotCommand("plan", "Make a lesson package from your slides"),
            BotCommand("research", "Find supporting web resources"),
            BotCommand("status", "Files, state and errors"),
            BotCommand("send", "Email the approved package"),
            BotCommand("ask", "Ask your notes"),
            BotCommand("notes", "What I collected, and what I am doing now"),
            BotCommand("quiz", "A quiz about your notes"),
            BotCommand("chats", "Your chats with notes, on or off"),
            BotCommand("report", "Say what was wrong"),
            BotCommand("language", "Հայերեն, English, Русский"),
            BotCommand("help", "Commands and limits"),
        ]
    )
    ready = await app.bot_data["llm"].is_ready()
    logger.info("Bot started. Local model: %s", "ready" if ready else "NOT RUNNING")
    librarian: Librarian | None = app.bot_data["librarian"]
    if librarian:

        def is_busy() -> bool:
            return app.bot_data["line"].is_busy or app.bot_data["quiz"].is_busy or any(s.state is State.RUNNING for s in app.bot_data.get("sessions", {}).values())

        app.bot_data["reader"] = asyncio.create_task(librarian.run(is_busy))


async def after_stop(app: Application) -> None:
    if "reader" in app.bot_data:
        app.bot_data["reader"].cancel()
        await asyncio.gather(app.bot_data["reader"], return_exceptions=True)
    if app.bot_data["quiz"]:
        app.bot_data["quiz"].close()
    if app.bot_data["librarian"]:
        app.bot_data["librarian"].store.close()
        if app.bot_data["librarian"].embedder:
            await app.bot_data["librarian"].embedder.close()
    await app.bot_data["llm"].close()


def telegram_connection() -> HTTPXRequest:
    """A failed connection is tried again. That is safe, because Telegram has not received anything yet."""
    transport = httpx.AsyncHTTPTransport(retries=3, limits=httpx.Limits(max_connections=256, max_keepalive_connections=20))
    return HTTPXRequest(connect_timeout=10, read_timeout=30, write_timeout=30, media_write_timeout=60, httpx_kwargs={"transport": transport})


def build_app(settings, llm=None, connection=None) -> Application:
    builder = Application.builder().token(settings.telegram_token).request(connection or telegram_connection())
    app = builder.post_init(after_start).post_shutdown(after_stop).build()
    llm = llm or LocalLLM(settings)
    app.bot_data.update(
        settings=settings, llm=llm, agent=Orchestrator(llm), librarian=None, quiz=None, line=QuestionLine(settings.llm_parallel), people=People(DATA_DIR / "people.json"),
        reports=Reports(DATA_DIR / "reports"),
    )
    if settings.notes_from_everyone or settings.notes_owners or settings.notes_chats:

        async def download(file_id: str) -> bytes:
            try:
                return bytes(await (await app.bot.get_file(file_id)).download_as_bytearray())
            except TelegramError as exc:
                if is_connection_problem(exc):
                    raise TryLater("Telegram did not send a file in time") from exc
                raise

        embedder = None
        if settings.embed_base_url:
            embedder = Embedder(settings.embed_base_url, settings.embed_model, settings.embed_query_prefix, settings.embed_passage_prefix)
        app.bot_data["librarian"] = Librarian(llm, notes.NoteStore(DATA_DIR / "notes"), download, embedder)
        app.bot_data["quiz"] = QuizChat(QuizMaker(app.bot_data["librarian"], Spelling() if DICTIONARY.exists() else None), shared_chats, stop_asking, app.bot_data["people"].language, app.bot_data["reports"].remember)
        app.bot_data["quiz"].register(app)
    else:
        app.add_handler(CommandHandler("quiz", show_notes, filters=filters.UpdateType.MESSAGE))  # says that there are no notes
    app.add_handler(TypeHandler(Update, guard), group=-1)
    for name, handler in {
        "start": start, "language": ask_language, "help": help_command, "plan": plan, "research": research, "status": status, "send": send,
        "ask": ask, "notes": show_notes, "chats": show_chats, "report": report,
    }.items():
        app.add_handler(CommandHandler(name, handler, filters=filters.UpdateType.MESSAGE))
    app.add_handler(MessageHandler(filters.UpdateType.MESSAGE & filters.Document.ALL, receive_file))
    app.add_handler(MessageHandler(filters.UpdateType.MESSAGE & filters.TEXT & ~filters.COMMAND, receive_text))
    app.add_handler(MessageHandler(filters.UpdateType.MESSAGE & ~filters.StatusUpdate.ALL, not_understood))
    app.add_handler(CallbackQueryHandler(press_notes_button, pattern="^(chat|src):"))
    app.add_handler(CallbackQueryHandler(press_notes_list, pattern="^notes:"))
    app.add_handler(CallbackQueryHandler(press_report, pattern="^report:"))
    app.add_handler(CallbackQueryHandler(press_language, pattern="^lang:"))
    app.add_handler(CallbackQueryHandler(press_button))
    app.add_error_handler(on_error)
    return app


def main() -> None:
    settings = load_settings()
    if not settings.telegram_token:
        raise SystemExit("TELEGRAM_BOT_TOKEN is missing. Copy .env.example to .env and fill it in.")
    if settings.allow_everyone:
        logger.warning("ALLOWED_TELEGRAM_IDS is *, so anyone can use this bot and send email with it.")
    build_app(settings).run_polling()


if __name__ == "__main__":
    main()
