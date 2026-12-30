"""Telegram bot: turns lecture slides into a lesson package and emails it after approval.

Run with `python bot.py`. The bot only talks to the user and moves the session between
states; the work itself is in agents/orchestrator.py.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from html import escape
from pathlib import Path

import httpx
from telegram import BotCommand, ChatMember, InlineKeyboardButton, InlineKeyboardMarkup, Message, Update
from telegram.constants import ChatAction, ChatType, ParseMode
from telegram.error import NetworkError, TelegramError, TimedOut
from telegram.ext import (
    Application, ApplicationHandlerStop, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler,
    TypeHandler, filters,
)
from telegram.request import HTTPXRequest

from agents import render
from agents.librarian import Librarian
from agents.orchestrator import STEPS, Orchestrator
from agents.question_line import MOST_PER_PERSON, QuestionLine, Ticket
from agents.quiz import QuizMaker
from agents.state import LANGUAGES, LessonRequest, Session, State
from config import DATA_DIR, load_settings
from llm_backend import LLMError, LocalLLM
from quiz_chat import QuizChat, without_button
from tools import notes
from tools.embeddings import Embedder
from tools.email import EmailError, is_valid_address, send_email
from tools.originals import send_originals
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
OPEN_COMMANDS = {"/start", "/help", "/status", "/notes", "/chats"}  # these work without a seat, like questions about notes

START = """👋 I turn lecture slides into a ready lesson plan.

I also answer questions from the notes in your chats: add me to a chat, then write me a question. /chats shows the chats. /quiz tests you on the notes.

<b>How a lesson plan works</b>
1. Send me your slides as PDF or PPTX.
2. Send /plan and answer four short questions.
3. Read the preview. I send the email only after you approve it.

<b>Example</b>
<code>/plan 45 | 3rd-year students | English | name@example.com</code>
gives a 45-minute plan with objectives, timing, exercises with answers, and checked links.

/help shows all commands."""

HELP = f"""<b>Commands</b>
/plan – make the lesson package, step by step
/plan <code>minutes | audience | language | email</code> – the same in one line. Language: English, Armenian or both
/research – find web resources for your slides
/research <code>topic</code> – find web resources for any topic
/status – files, current state, last steps and errors
/send – send the approved package
/send <code>email</code> – change the recipient, then approve again

<b>Your notes</b>
Add me to a chat with notes. Then write me a question here, no command needed.
/chats – the chats we share, each can be switched on or off
/notes – topics in your notes
/quiz – a quiz about your notes: you choose the length, the chats and the topics

<b>Limits</b>
• PDF or PPTX, up to {MAX_FILE_MB} MB and 200 pages
• I read text and tables, not pictures or scans
• Lessons from {MIN_MINUTES} to {MAX_MINUTES} minutes
• A small local model writes the text, so check facts and answers before class"""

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


async def say(context: ContextTypes.DEFAULT_TYPE, chat_id: int, text: str, buttons=None) -> Message:
    return await context.bot.send_message(
        chat_id, text, parse_mode=ParseMode.HTML, reply_markup=buttons, disable_web_page_preview=True
    )


def keyboard(*rows: list[tuple[str, str]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton(text, callback_data=data) for text, data in row] for row in rows])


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


def is_about_notes(update: Update, context: ContextTypes.DEFAULT_TYPE, text: str, command: str) -> bool:
    """Questions about notes take seconds, so they wait in line instead of needing a seat."""
    if update.callback_query:
        return (update.callback_query.data or "").startswith(("chat:", "src:", "quiz:"))
    asks_for_detail = get_session(context, update.effective_chat.id).waiting_for  # the text is an answer for /plan
    return command in {"/ask", "/quiz"} or bool(text and not command and not asks_for_detail and context.bot_data.get("librarian"))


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
            if message and message.migrate_to_chat_id:
                context.bot_data["librarian"].store.move_chat(chat.id, message.migrate_to_chat_id, chat.title or "")
            else:
                collect_note(message, context)
    if chat is None or chat.type != ChatType.PRIVATE:
        raise ApplicationHandlerStop  # one chat must be one person
    if user is None or not (settings.allow_everyone or user.id in settings.allowed_ids):
        if update.message and user:
            await update.message.reply_text(
                f"This bot is private. Your Telegram ID is {user.id}. "
                "The owner can add it to ALLOWED_TELEGRAM_IDS in the .env file and restart the bot."
            )
        raise ApplicationHandlerStop

    text = (update.message.text or "") if update.message else ""
    command = text.split()[0].split("@")[0].lower() if text.startswith("/") else ""
    if command in OPEN_COMMANDS or not (update.message or update.callback_query) or is_about_notes(update, context, text, command):
        return
    if not take_seat(context, chat.id):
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
    except TelegramError as exc:
        if is_connection_problem(exc):
            raise  # nobody knows yet, so do not say that there are no notes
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
    name = escape(chat.title or "a group")
    for person in tell:
        who = f"I now collect notes from <b>{name}</b>" if person == added_by else f"I was added to <b>{name}</b>, where you are too, and collect its notes"
        try:
            await say(
                context, person, f"✅ {who}. I see only new messages.\n\nEveryone in that chat can ask me about it here, as long as they are in it. "
                "/chats switches chats on and off for you.",
            )
        except TelegramError:
            pass  # this person has not opened a private chat with the bot
    return True


def collect_note(message: Message | None, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Saves one post for the notes agent. Reading it happens later, next to the bot."""
    librarian: Librarian | None = context.bot_data.get("librarian")
    if message is None or librarian is None or (message.from_user and message.from_user.is_bot):
        return
    caption = (message.text or message.caption or "").strip()
    file = message.photo[-1] if message.photo else message.document
    name = (message.document.file_name or "file") if message.document else ""
    post = notes.sort_post(caption, name, bool(message.photo))
    if post is None:
        return  # chatter, stickers, voice messages
    post |= {"chat_id": message.chat_id, "message_id": message.message_id, "date": message.date.isoformat(), "caption": caption}
    if file:
        post |= {"name": name, "file_id": file.file_id, "file_key": file.file_unique_id}
        if (file.file_size or 0) > MAX_FILE_MB * 1024 * 1024 and "status" not in post:
            post |= {"status": "failed", "reason": f"Larger than {MAX_FILE_MB} MB, Telegram does not give it to bots"}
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
        return set(), "This bot does not collect notes."
    shared = await shared_chats(context, user_id)
    if not shared:
        return set(), "I have no notes for you. Add me to a chat with notes, and I collect what is posted there.\n\nFor a lesson plan, send me slides."
    used = set(shared) - context.bot_data["librarian"].store.hidden(user_id)
    return used, "" if used else "All your chats are switched off. /chats switches them on again."


async def show_notes(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chats, problem = await chats_for_answers(context, update.effective_user.id)
    if chats:
        store = context.bot_data["librarian"].store
        problem = render.notes_overview(store.topics(chats), store.counts(chats), store.failures(chats))
    await say(context, update.effective_chat.id, problem)


async def chat_list(context: ContextTypes.DEFAULT_TYPE, user_id: int) -> tuple[str, InlineKeyboardMarkup | None]:
    librarian: Librarian | None = context.bot_data.get("librarian")
    shared = await shared_chats(context, user_id) if librarian else []
    infos = [librarian.store.chat_info(chat_id, user_id) for chat_id in shared]
    rows = [[(f"{'⬜' if i.hidden else '✅'} {i.title}"[:60], f"chat:{i.chat_id}")] for i in infos]
    return render.chat_list(infos), keyboard(*rows) if rows else None


async def show_chats(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    text, buttons = await chat_list(context, update.effective_user.id)
    await say(context, update.effective_chat.id, text, buttons)


async def ask(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    question = " ".join(context.args or [])
    if question:
        await answer_from_notes(update, context, question)
    else:
        await say(context, update.effective_chat.id, "Write your question, for example: <code>/ask what is fine-tuning?</code>")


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
        await say(context, session.chat_id, f"You already have {MOST_PER_PERSON} questions in line. Please wait for an answer first.")
        return
    context.application.create_task(answer_in_turn(context, session, line, ticket, question[:500], chats))


async def answer_in_turn(
    context: ContextTypes.DEFAULT_TYPE, session: Session, line: QuestionLine, ticket: Ticket, question: str, chats: set[int]
) -> None:
    text, buttons = "❌ Something went wrong. Please ask again.", None
    try:
        ticket.note = await say(context, session.chat_id, line_text(line.place(ticket)))
        waited = not ticket.turn.done()
        await ticket.turn
        if waited:
            await ticket.note.edit_text(line_text(0))
        reply = await context.bot_data["librarian"].answer(question, chats)
        session.log.add("Notes", "done", f"{len(reply.sources)} sources" if reply.text else "no answer in the notes")
        text = render.notes_answer(reply)
        if reply.sources:
            buttons = keyboard([("📎 Show the originals", originals_data(reply.sources))])
    except LLMError as exc:
        session.log.add("Notes", "error", str(exc))
        text = f"❌ {escape(str(exc))}"
    finally:
        if ticket in line.waiting:  # it failed before its turn
            line.waiting.remove(ticket)
        else:
            line.done()
        if ticket.note:
            await ticket.note.edit_text(text, parse_mode=ParseMode.HTML, disable_web_page_preview=True, reply_markup=buttons)
        for other in list(line.waiting):
            if other.note:
                await other.note.edit_text(line_text(line.place(other)))


def line_text(place: int) -> str:
    return f"⏳ I am answering other questions. Yours is number {place} in line." if place else "📚 Looking in the notes…"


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
    query = update.callback_query
    user_id, (action, value) = update.effective_user.id, query.data.split(":")
    librarian: Librarian | None = context.bot_data.get("librarian")
    try:
        await query.answer()  # only stops the loading sign on the button
    except TelegramError as exc:
        logger.info("Button not confirmed: %s", exc)
    if librarian is None:
        return
    if action == "chat":
        if int(value) in await shared_chats(context, user_id):
            librarian.store.switch(user_id, int(value))
        text, buttons = await chat_list(context, user_id)
        await query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=buttons)
        return
    allowed = set(await shared_chats(context, user_id))  # checked again: the person may have left the chat
    places = [(librarian.store.post(int(number)), int(page or 0)) for number, _, page in (x.partition(".") for x in value.split(","))]
    places = [(post, page) for post, page in places if post and post.chat_id in allowed]
    if not places:
        await say(context, update.effective_chat.id, "I can't show these posts. They were changed, or you are not in that chat any more.")
        return
    await query.edit_message_reply_markup(without_button(query, query.data))  # one press is enough
    try:
        await send_originals(context.bot, update.effective_chat.id, places, librarian.store)
    except TelegramError:
        await query.edit_message_reply_markup(getattr(query.message, "reply_markup", None))  # so it can be pressed again
        raise


# ---------------------------------------------------------- lesson package


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await say(context, update.effective_chat.id, START)


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    people = context.bot_data["settings"].max_users
    await say(context, update.effective_chat.id, f"{HELP}\n• People I can help at the same time: {people}")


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
        deck = parse_slides(path, name)
    except SlideError as exc:
        session.log.add("Upload", "error", f"{name}: {exc}")
        kept = f"\n\nI still have your earlier file, {escape(session.deck.name)}." if session.deck else ""
        await say(context, session.chat_id, f"❌ {escape(str(exc))}{kept}")
        return

    session.move(State.READY)
    session.deck, session.index = deck, SlideIndex(deck)
    session.package, session.waiting_for, session.request = None, None, LessonRequest()
    session.log.add("Upload", "done", f"{name}: {len(deck.slides)} slides from {deck.page_count} pages")
    notes = "".join(f"\n⚠️ {escape(x)}" for x in deck.warnings)
    pages = f" ({deck.page_count} pages)" if deck.page_count != len(deck.slides) else ""
    await say(
        context, session.chat_id, f"✅ {escape(name)}: {len(deck.slides)} slides{pages}.{notes}\n\nNext: /plan or /research"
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
        try:
            audience = session.request.audience or "university students"
            links = await context.bot_data["agent"].research(title, concepts, audience, session.log)
            session.log.add("Web research", "done", f"{len(links)} links for {title}")
            text = render.links_text(links)
        except (SearchError, LLMError) as exc:
            session.log.add("Web research", "error", str(exc))
            text = f"❌ {escape(str(exc))}"
        await note.edit_text(text, parse_mode=ParseMode.HTML, disable_web_page_preview=True)

    context.application.create_task(work())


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
    if name == "change":
        session.waiting_for = None
        await begin_work(context, session, wish=text[:1000])
    elif name == "recipient":
        await set_recipient(context, session, text)
    elif name:
        await take_answer(context, session, name, text)
    elif context.bot_data["quiz"] and context.bot_data["quiz"].takes(session.chat_id, reply_to):
        await context.bot_data["quiz"].receive_text(context, session.chat_id, text, reply_to)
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
    await query.answer()
    await query.edit_message_reply_markup(None)  # each button works once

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
    elif action == "send" and session.state is State.APPROVED:
        await deliver(context, session)


async def approve(context: ContextTypes.DEFAULT_TYPE, session: Session) -> None:
    address = session.package.request.email
    if not address:
        session.waiting_for = "recipient"
        await say(context, session.chat_id, "There is no email address yet. Which address should get the package?")
        return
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
    finally:
        take_seat(context, session.chat_id)  # the quiet minutes start when the result arrives


async def run_agent(context: ContextTypes.DEFAULT_TYPE, session: Session, wish: str, before: State) -> None:
    agent: Orchestrator = context.bot_data["agent"]
    marks: dict[str, str] = {}
    steps = ["Revision", "Email draft", "Translation"] if wish else STEPS
    if session.request.language == "en":
        steps = [s for s in steps if s != "Translation"]

    def progress_text() -> str:
        return "<b>Working on it</b>\n" + "\n".join(f"{marks.get(s, '▫️')} {s}" for s in steps)

    board = await say(context, session.chat_id, progress_text())

    async def progress(step: str, event: str) -> None:
        marks[step] = {"start": "⏳", "done": "✅", "warning": "⚠️"}[event]
        try:
            await board.edit_text(progress_text(), parse_mode=ParseMode.HTML)
        except TelegramError:
            pass  # a missed progress update must not stop the work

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
    for text in render.preview(package, context.bot_data["settings"].sender_name):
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
    return isinstance(error, TimedOut) or type(error) is NetworkError  # its other subclass is a refused request


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.error("Unexpected error", exc_info=context.error)
    private = isinstance(update, Update) and update.effective_chat and update.effective_chat.type == ChatType.PRIVATE
    if private:  # never write into the notes channel
        session = get_session(context, update.effective_chat.id)
        if is_connection_problem(context.error):
            session.log.add("Bot", "error", "Telegram did not answer in time")
            await say(context, session.chat_id, "❌ Telegram did not answer in time. Please try that again.")
            return
        session.log.add("Bot", "error", f"Unexpected error: {type(context.error).__name__}")
        await say(context, session.chat_id, "❌ Something went wrong. /status shows where we are.")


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
            BotCommand("notes", "Topics in your notes"),
            BotCommand("quiz", "A quiz about your notes"),
            BotCommand("chats", "Your chats with notes, on or off"),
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
    app.bot_data.update(settings=settings, llm=llm, agent=Orchestrator(llm), librarian=None, quiz=None, line=QuestionLine(settings.llm_parallel))
    if settings.notes_from_everyone or settings.notes_owners or settings.notes_chats:

        async def download(file_id: str) -> bytes:
            return bytes(await (await app.bot.get_file(file_id)).download_as_bytearray())

        embedder = None
        if settings.embed_base_url:
            embedder = Embedder(settings.embed_base_url, settings.embed_model, settings.embed_query_prefix, settings.embed_passage_prefix)
        app.bot_data["librarian"] = Librarian(llm, notes.NoteStore(DATA_DIR / "notes"), download, embedder)
        app.bot_data["quiz"] = QuizChat(QuizMaker(app.bot_data["librarian"], Spelling() if DICTIONARY.exists() else None), shared_chats, stop_asking)
        app.bot_data["quiz"].register(app)
    app.add_handler(TypeHandler(Update, guard), group=-1)
    for name, handler in {
        "start": start, "help": help_command, "plan": plan, "research": research, "status": status, "send": send,
        "ask": ask, "notes": show_notes, "chats": show_chats,
    }.items():
        app.add_handler(CommandHandler(name, handler, filters=filters.UpdateType.MESSAGE))
    app.add_handler(MessageHandler(filters.UpdateType.MESSAGE & filters.Document.ALL, receive_file))
    app.add_handler(MessageHandler(filters.UpdateType.MESSAGE & filters.TEXT & ~filters.COMMAND, receive_text))
    app.add_handler(CallbackQueryHandler(press_notes_button, pattern="^(chat|src):"))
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
