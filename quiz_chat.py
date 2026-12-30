"""The quiz in Telegram: three questions about the quiz, then one poll after another, then the score.

Telegram's own quiz polls show at once whether an answer is right. After a wrong answer the bot
explains it and waits, so there is time to read. The questions come from agents/quiz.py.

During a quiz every message is about the quiz. Nothing is searched, the bot only looks at the pages
the question was made from. /ask still searches all notes.
"""

from __future__ import annotations

import asyncio
import itertools
import logging
import random
import time
from dataclasses import dataclass, field
from html import escape
from typing import Awaitable, Callable

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Message, Update
from telegram.constants import ParseMode
from telegram.error import BadRequest, TelegramError
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes, PollAnswerHandler, filters

from agents import render
from agents.quiz import Question, QuizMaker, Shortage, Topic, read_topics
from llm_backend import LLMError

LENGTHS = {5: "5 · short", 10: "10", 15: "15", 20: "20 · long"}
MOST_QUESTIONS = 30
LISTED = 60  # topics shown for choosing
IDLE_MINUTES = 30  # after such a pause, a message is a normal question again

logger = logging.getLogger("quiz")


@dataclass
class Quiz:
    number: int  # buttons of an older quiz do nothing
    person: int
    step: str = "length"  # then chats, topics, list, running, over
    count: int = 0
    shared: list[int] = field(default_factory=list)
    chats: set[int] = field(default_factory=set)
    ready: list[Question] = field(default_factory=list)
    shown: int = 0
    right: int = 0
    missed: list[Question] = field(default_factory=list)
    polls: dict[str, tuple[Question, int]] = field(default_factory=dict)  # poll ID -> question and its right option
    shortage: Shortage = field(default_factory=Shortage)
    writer: asyncio.Task | None = None
    waiting: bool = False  # the person is ready for the next question, but it is not written yet
    messages: dict[int, Question] = field(default_factory=dict)  # Telegram messages that show or explain a question
    last: Question | None = None  # the question that was answered last
    helping: bool = False
    used: float = field(default_factory=time.monotonic)


class QuizChat:
    def __init__(
        self, maker: QuizMaker, shared_chats: Callable[[ContextTypes.DEFAULT_TYPE, int], Awaitable[list[int]]],
        on_start: Callable[[ContextTypes.DEFAULT_TYPE, int], None] = lambda context, person: None,
    ):
        self.maker, self.shared_chats, self.on_start = maker, shared_chats, on_start
        self.quizzes: dict[int, Quiz] = {}  # one for each person
        self._numbers = itertools.count(1)

    def register(self, app: Application) -> None:
        app.add_handler(CommandHandler("quiz", self.start, filters=filters.UpdateType.MESSAGE))
        app.add_handler(CallbackQueryHandler(self.press, pattern="^quiz:"))
        app.add_handler(PollAnswerHandler(self.poll_answered))

    @property
    def is_busy(self) -> bool:
        return self.maker.writing > 0

    def close(self) -> None:
        for quiz in self.quizzes.values():
            if quiz.writer:
                quiz.writer.cancel()

    # --------------------------------------------------------- the dialogue

    async def start(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        person = update.effective_user.id
        shared = [c for c in await self.shared_chats(context, person) if self.maker.topics({c})]
        if not shared:
            await self._say(context, person, "I have no notes to ask about yet. Add me to a chat with notes, and I collect what is posted there.")
            return
        self.on_start(context, person)
        off = self.maker.librarian.store.hidden(person)
        quiz = self._new(person, shared=shared, chats=set(shared) - off or set(shared))
        words = context.args or []
        if words and words[0].isdigit() and 1 <= int(words[0]) <= MOST_QUESTIONS:  # /quiz 10
            await self._take_length(context, quiz, int(words[0]))
            return
        rows = [[self._button(quiz, text, f"length:{n}") for n, text in LENGTHS.items()]]
        await self._say(context, person, f"🧠 <b>How long should the quiz be?</b>\nChoose or write the number of questions, up to {MOST_QUESTIONS}.", rows)

    def _new(self, person: int, **values) -> Quiz:
        old = self.quizzes.get(person)
        if old and old.writer:
            old.writer.cancel()
        quiz = self.quizzes[person] = Quiz(next(self._numbers), person, **values)
        return quiz

    def takes(self, person: int, reply_to: int = 0) -> bool:
        """Is this message for the quiz? Also after the end, when it is a reply to one of its questions."""
        quiz = self.quizzes.get(person)
        if quiz is None:
            return False
        active = quiz.step != "over" and time.monotonic() - quiz.used < IDLE_MINUTES * 60
        return active or reply_to in quiz.messages

    async def receive_text(self, context: ContextTypes.DEFAULT_TYPE, person: int, text: str, reply_to: int = 0) -> None:
        quiz = self.quizzes[person]
        quiz.used = time.monotonic()
        if quiz.step in {"running", "over"}:
            context.application.create_task(self._help(context, quiz, text[:500], quiz.messages.get(reply_to)))
            return
        if quiz.step == "length":
            if text.strip().isdigit() and 1 <= int(text) <= MOST_QUESTIONS:
                await self._take_length(context, quiz, int(text))
            else:
                await self._say(context, person, f"How many questions? Please send a number from 1 to {MOST_QUESTIONS}.")
            return
        if quiz.step == "chats":  # at the next step a written list is welcome, even before the button for it
            await self._say(context, person, "Please choose the chats with the buttons, then press Continue.")
            return
        topics = read_topics(text, self.maker.topics(quiz.chats))
        if topics:
            await self._begin(context, quiz, topics)
        else:
            await self._say(context, person, "I found no topics in this message. Send numbers from the list, or one topic per line.")

    async def _help(self, context: ContextTypes.DEFAULT_TYPE, quiz: Quiz, text: str, about: Question | None) -> None:
        """Answers a message about a question, from the pages it was made from."""
        waiting = [question for question, _ in quiz.polls.values()]
        if about:
            open_question, answered = (about, None) if about in waiting else (None, about)
        else:
            open_question, answered = waiting[-1] if waiting else None, quiz.last
        if open_question is None and answered is None:
            await self._say(context, quiz.person, "✍️ The first question is not ready yet. One moment, please.")
            return
        if quiz.helping:
            await self._say(context, quiz.person, "One moment, I am still answering your last message.")
            return
        quiz.helping = True
        try:
            note = await context.bot.send_message(quiz.person, "💬 One moment…")
            try:
                reply = escape(render.plain_formulas(await self.maker.help(text, open_question, answered))[:3000])
            except LLMError as exc:
                reply = f"❌ {escape(str(exc))}"
            hint = "\n\n<i>This is about the quiz. To search all notes: /ask and your question.</i>" if quiz.step == "running" else ""
            rows = [[self._button(quiz, "Next ▶", "next")]] if quiz.step == "running" and not quiz.polls and not quiz.waiting else []
            await note.edit_text(reply + hint, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(rows) if rows else None)
            quiz.messages[note.message_id] = open_question or answered
        finally:
            quiz.helping = False

    async def _take_length(self, context: ContextTypes.DEFAULT_TYPE, quiz: Quiz, count: int) -> None:
        quiz.count = count
        if len(quiz.shared) > 1:
            quiz.step = "chats"
            await self._say(context, quiz.person, "💬 <b>Which chats should it include?</b>", self._chat_rows(quiz))
        else:
            await self._ask_topics(context, quiz)

    def _chat_rows(self, quiz: Quiz) -> list[list[InlineKeyboardButton]]:
        store = self.maker.librarian.store
        rows = []
        for chat in quiz.shared:
            title = store.chat_info(chat, quiz.person).title
            rows.append([self._button(quiz, f"{'✅' if chat in quiz.chats else '⬜'} {title}"[:60], f"chat:{chat}")])
        return [*rows, [self._button(quiz, "Continue ▶", "chats")]]

    async def _ask_topics(self, context: ContextTypes.DEFAULT_TYPE, quiz: Quiz) -> None:
        quiz.step = "topics"
        count = len(self.maker.topics(quiz.chats))
        rows = [[self._button(quiz, f"Everything ({count} topics)", "all")], [self._button(quiz, "Only my list of topics", "list")]]
        await self._say(context, quiz.person, "📚 <b>What should I ask about?</b>", rows)

    async def _ask_list(self, context: ContextTypes.DEFAULT_TYPE, quiz: Quiz) -> None:
        quiz.step = "list"
        names = [t.name for t in self.maker.topics(quiz.chats)]
        listed = "\n".join(f"<b>{n}</b>  {escape(name[:70])}" for n, name in enumerate(names[:LISTED], start=1))
        more = f"\n… and {len(names) - LISTED} more" if len(names) > LISTED else ""
        await self._say(
            context, quiz.person,
            "📝 <b>Send me the topics.</b> Write your own list, one topic per line, like the questions for an exam. "
            f"Or send numbers from here, for example <code>1-3, 7</code>.\n\n{listed[:3400]}{more}",
        )

    async def press(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query, person = update.callback_query, update.effective_user.id
        _, number, action, *rest = query.data.split(":")
        try:
            await query.answer()
        except TelegramError as exc:
            logger.info("Button not confirmed: %s", exc)
        quiz = self.quizzes.get(person)
        if quiz is None or quiz.number != int(number):
            await query.edit_message_reply_markup(None)
            await self._say(context, person, "This quiz is over. /quiz starts a new one.")
            return
        quiz.used = time.monotonic()
        if action == "chat" and quiz.step == "chats":
            quiz.chats ^= {int(rest[0])} & set(quiz.shared)
            await query.edit_message_reply_markup(InlineKeyboardMarkup(self._chat_rows(quiz)))
            return
        if action == "chats" and quiz.step == "chats" and not quiz.chats:
            await self._say(context, person, "Please choose at least one chat.")
            return
        await query.edit_message_reply_markup(without_button(query, query.data) if action == "next" else None)
        if action == "length" and quiz.step == "length":
            await self._take_length(context, quiz, int(rest[0]))
        elif action == "chats" and quiz.step == "chats":
            await self._ask_topics(context, quiz)
        elif action == "all" and quiz.step == "topics":
            await self._begin(context, quiz, self.maker.topics(quiz.chats))
        elif action == "list" and quiz.step == "topics":
            await self._ask_list(context, quiz)
        elif action == "next" and quiz.step == "running" and not quiz.polls and not quiz.waiting:
            await self._next(context, quiz)
        elif action == "stop" and quiz.step == "running":
            await self._finish(context, quiz)
        elif action == "again" and quiz.step == "over" and quiz.missed:
            missed = random.sample(quiz.missed, len(quiz.missed))
            quiz = self._new(person, shared=quiz.shared, chats=quiz.chats, step="running", count=len(missed), ready=missed)
            await self._next(context, quiz)

    # ------------------------------------------------------------- the quiz

    async def _begin(self, context: ContextTypes.DEFAULT_TYPE, quiz: Quiz, topics: list[Topic]) -> None:
        quiz.step, quiz.waiting = "running", True
        about = f"{len(topics)} topics" if len(topics) > 1 else f"“{escape(topics[0].name[:80])}”"
        await self._say(
            context, quiz.person, f"✍️ I am writing {quiz.count} questions about {about}. The first one takes about 20 seconds, the others come while you answer.\n\n"
            "During the quiz you can write to me about a question, in any language: I explain it or translate it.",
            [[self._button(quiz, "🏁 Finish early", "stop")]],
        )
        quiz.writer = context.application.create_task(self._write(context, quiz, topics))

    async def _write(self, context: ContextTypes.DEFAULT_TYPE, quiz: Quiz, topics: list[Topic]) -> None:
        problem = ""
        try:
            async for question in self.maker.questions(topics, quiz.chats, quiz.count, quiz.shortage):
                quiz.ready.append(question)
                if quiz.waiting:
                    await self._next(context, quiz)
        except LLMError as exc:
            problem = str(exc)
        except Exception:
            logger.exception("Writing the quiz failed")
            problem = "Something went wrong while I wrote the questions."
        quiz.writer = None
        if problem:
            await self._say(context, quiz.person, f"❌ {escape(problem)}")
        if quiz.waiting:
            await self._next(context, quiz)

    async def _next(self, context: ContextTypes.DEFAULT_TYPE, quiz: Quiz) -> None:
        if quiz.ready:
            quiz.waiting = False
            question = quiz.ready.pop(0)
            quiz.shown += 1
            order = question.order = random.sample(range(4), 4)
            try:
                poll = await context.bot.send_poll(
                    quiz.person, f"{quiz.shown}/{quiz.count}  {question.text}", [question.options[i] for i in order],
                    type="quiz", is_anonymous=False, correct_option_ids=[order.index(0)], explanation=_short(render.plain_formulas(question.why), 200),
                )
            except TelegramError as exc:
                logger.warning("A question was not sent: %s", exc)
                quiz.shown -= 1
                if not isinstance(exc, BadRequest):  # the connection is lost, so keep it for later
                    quiz.ready.insert(0, question)
                await self._say(context, quiz.person, "I could not send the next question.", [[self._button(quiz, "Next ▶", "next")]])
                return
            quiz.polls[poll.poll.id] = question, order.index(0)
            quiz.messages[poll.message_id] = question
        elif quiz.writer:
            quiz.waiting = True
            await self._say(context, quiz.person, "✍️ I am still writing the next question…")
        else:
            await self._finish(context, quiz)

    async def poll_answered(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        answer = update.poll_answer
        quiz = self.quizzes.get(answer.user.id) if answer.user else None
        if quiz is None or quiz.step != "running" or answer.poll_id not in quiz.polls or not answer.option_ids:
            return
        question, right = quiz.polls.pop(answer.poll_id)
        quiz.last, quiz.used = question, time.monotonic()
        if answer.option_ids[0] == right:
            quiz.right += 1
            await self._next(context, quiz)
            return
        quiz.missed.append(question)
        source = question.source
        page = f"{source.post.id}.{source.page}" if source.page else str(source.post.id)
        buttons = [[InlineKeyboardButton("📎 Show the original", callback_data=f"src:{page}")], [self._button(quiz, "Next ▶", "next")]]
        told = await self._say(
            context, quiz.person,
            f"✅ <b>{escape(question.options[0])}</b>\n{escape(render.plain_formulas(question.why)[:900])}\n\n<i>{escape(question.topic[:120])}</i>", buttons,
        )
        quiz.messages[told.message_id] = question

    async def _finish(self, context: ContextTypes.DEFAULT_TYPE, quiz: Quiz) -> None:
        if quiz.writer:
            quiz.writer.cancel()
            quiz.writer = None
        quiz.step, quiz.waiting = "over", False
        answered = quiz.right + len(quiz.missed)
        lines = [f"🏁 <b>{quiz.right} of {answered} right</b>" if answered else "🏁 <b>No questions this time</b>"]
        if quiz.missed:
            lines.append("\n<b>Look at these again</b>")
            lines += [f"• {escape(t[:100])}" for t in dict.fromkeys(q.topic for q in quiz.missed)]
        elif answered:
            lines.append("Nothing missed. 👏")
        if quiz.shortage.missing:
            lines.append("\n<b>Not in your notes</b>")
            lines += [f"• {escape(t[:100])}" for t in quiz.shortage.missing[:15]]
        rows = [[self._button(quiz, f"🔁 Repeat what I missed ({len(quiz.missed)})", "again")]] if quiz.missed else []
        await self._say(context, quiz.person, "\n".join(lines) + "\n\n/quiz starts a new one.", rows)

    # -------------------------------------------------------------- helpers

    def _button(self, quiz: Quiz, text: str, action: str) -> InlineKeyboardButton:
        return InlineKeyboardButton(text, callback_data=f"quiz:{quiz.number}:{action}")

    async def _say(self, context: ContextTypes.DEFAULT_TYPE, person: int, text: str, rows: list | None = None) -> Message:
        buttons = InlineKeyboardMarkup(rows) if rows else None
        return await context.bot.send_message(person, text, parse_mode=ParseMode.HTML, reply_markup=buttons, disable_web_page_preview=True)


def without_button(query, data: str) -> InlineKeyboardMarkup | None:
    """The buttons of a message without the one that was used."""
    markup = getattr(query.message, "reply_markup", None)
    rows = [[b for b in row if b.callback_data != data] for row in markup.inline_keyboard] if markup else []
    rows = [row for row in rows if row]
    return InlineKeyboardMarkup(rows) if rows else None


def _short(text: str, limit: int) -> str:
    """Telegram allows two line breaks and 200 characters in an explanation."""
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rsplit(" ", 1)[0] + "…"
