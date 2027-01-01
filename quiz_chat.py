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
from agents.texts import LANGUAGES, t
from llm_backend import LLMError
from telegram_ui import changes, say, stop_loading, take_press, without_button

LENGTHS = {5: "short", 10: "", 15: "", 20: "long"}
MOST_QUESTIONS = 30
LISTED = 60  # topics shown for choosing
IDLE_MINUTES = 30  # after such a pause, a message is a normal question again

logger = logging.getLogger("quiz")


@dataclass
class Quiz:
    number: int  # buttons of an older quiz do nothing
    person: int
    language: str = ""  # a key of LANGUAGES; without one the questions are in the language of the notes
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
        language: Callable[[int], str] = lambda person: "", remember: Callable[[int, dict], str] = lambda person, shown: "",
    ):
        self.maker, self.shared_chats, self.on_start, self.language, self.remember = maker, shared_chats, on_start, language, remember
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
            await self._say(context, person, t(self.language(person), "quiz_no_notes"))
            return
        used = set(shared) - self.maker.librarian.store.hidden(person)
        if not used:
            await self._say(context, person, t(self.language(person), "all_off"))
            return
        self.on_start(context, person)
        quiz = self._new(person, shared=shared, chats=used)
        words = context.args or []
        if words and words[0].isdigit() and 1 <= int(words[0]) <= MOST_QUESTIONS:  # /quiz 10
            await self._take_length(context, quiz, int(words[0]))
            return
        rows = [[self._button(quiz, f"{n} · {t(quiz.language, word)}" if word else str(n), f"length:{n}") for n, word in LENGTHS.items()]]
        await self._say(context, person, t(quiz.language, "quiz_length", most=MOST_QUESTIONS), rows)

    def _new(self, person: int, **values) -> Quiz:
        old = self.quizzes.get(person)
        if old and old.writer:
            old.writer.cancel()
        quiz = self.quizzes[person] = Quiz(next(self._numbers), person, self.language(person), **values)
        return quiz

    def takes(self, person: int, reply_to: int = 0) -> bool:
        """Is this message for the quiz? Also after the end, when it is a reply to one of its questions."""
        quiz = self.quizzes.get(person)
        if quiz is None:
            return False
        active = quiz.step != "over" and time.monotonic() - quiz.used < IDLE_MINUTES * 60
        return active or reply_to in quiz.messages

    async def _look_who_is_in(self, context: ContextTypes.DEFAULT_TYPE, quiz: Quiz) -> bool:
        """Only chats the person is in right now count, also in the middle of a quiz. False when none is left."""
        now = set(await self.shared_chats(context, quiz.person))
        quiz.shared = [c for c in quiz.shared if c in now]
        quiz.chats &= now
        quiz.ready, quiz.missed = ([q for q in x if q.source.post.chat_id in now] for x in (quiz.ready, quiz.missed))
        return bool(quiz.chats)

    async def _no_chats(self, context: ContextTypes.DEFAULT_TYPE, quiz: Quiz) -> None:
        quiz.step = "over"
        await self._say(context, quiz.person, t(quiz.language, "quiz_no_notes"))

    async def receive_text(self, update: Update, context: ContextTypes.DEFAULT_TYPE, text: str, reply_to: int = 0) -> None:
        person = update.effective_user.id
        quiz = self.quizzes[person]
        quiz.used = time.monotonic()
        if quiz.step in {"running", "over"}:
            context.application.create_task(self._help(context, quiz, text[:500], quiz.messages.get(reply_to)), update=update)
            return
        if quiz.step == "length":
            if text.strip().isdigit() and 1 <= int(text) <= MOST_QUESTIONS:
                await self._take_length(context, quiz, int(text))
            else:
                await self._say(context, person, t(quiz.language, "quiz_number", most=MOST_QUESTIONS))
            return
        if quiz.step == "chats":  # at the next step a written list is welcome, even before the button for it
            await self._say(context, person, t(quiz.language, "quiz_use_buttons"))
            return
        if not await self._look_who_is_in(context, quiz):
            await self._no_chats(context, quiz)
            return
        topics = read_topics(text, self.maker.topics(quiz.chats))
        if topics:
            await self._begin(context, quiz, topics)
        else:
            await self._say(context, person, t(quiz.language, "quiz_no_topics"))

    async def _help(self, context: ContextTypes.DEFAULT_TYPE, quiz: Quiz, text: str, about: Question | None) -> None:
        """Answers a message about a question, from the pages it was made from."""
        waiting = [question for question, _ in quiz.polls.values()]
        if about:
            open_question, answered = (about, None) if about in waiting else (None, about)
        else:
            open_question, answered = waiting[-1] if waiting else None, quiz.last
        if open_question is None and answered is None:
            await self._say(context, quiz.person, t(quiz.language, "quiz_not_ready"))
            return
        if quiz.helping:
            await self._say(context, quiz.person, t(quiz.language, "quiz_busy"))
            return
        quiz.helping = True
        try:
            if (open_question or answered).source.post.chat_id not in await self.shared_chats(context, quiz.person):
                await self._say(context, quiz.person, t(quiz.language, "no_originals"))
                return
            note = await context.bot.send_message(quiz.person, t(quiz.language, "moment"))
            try:
                told = await self.maker.help(text, open_question, answered, LANGUAGES.get(quiz.language, ""))
                reply = escape(render.plain_formulas(told)[:3000])
            except LLMError as exc:
                logger.warning("No help with a quiz question: %s", exc)
                reply = t(quiz.language, "model_problem")
            hint = f"\n\n<i>{t(quiz.language, 'quiz_hint')}</i>" if quiz.step == "running" else ""
            rows = [[self._button(quiz, t(quiz.language, "next"), "next")]] if quiz.step == "running" and not quiz.polls and not quiz.waiting else []
            await note.edit_text(reply + hint, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(rows) if rows else None)
            quiz.messages[note.message_id] = open_question or answered
        finally:
            quiz.helping = False

    async def _take_length(self, context: ContextTypes.DEFAULT_TYPE, quiz: Quiz, count: int) -> None:
        quiz.count = count
        if len(quiz.shared) > 1:
            quiz.step = "chats"
            await self._say(context, quiz.person, t(quiz.language, "quiz_chats"), self._chat_rows(quiz))
        else:
            await self._ask_topics(context, quiz)

    def _chat_rows(self, quiz: Quiz) -> list[list[InlineKeyboardButton]]:
        store = self.maker.librarian.store
        rows = []
        for chat in quiz.shared:
            title = store.chat_info(chat, quiz.person).title
            rows.append([self._button(quiz, f"{'✅' if chat in quiz.chats else '⬜'} {title}"[:60], f"chat:{chat}")])
        return [*rows, [self._button(quiz, t(quiz.language, "continue"), "chats")]]

    async def _ask_topics(self, context: ContextTypes.DEFAULT_TYPE, quiz: Quiz) -> None:
        quiz.step = "topics"
        count = len(self.maker.topics(quiz.chats))
        rows = [[self._button(quiz, t(quiz.language, "quiz_all", count=count), "all")], [self._button(quiz, t(quiz.language, "quiz_my_list"), "list")]]
        await self._say(context, quiz.person, t(quiz.language, "quiz_about"), rows)

    async def _ask_list(self, context: ContextTypes.DEFAULT_TYPE, quiz: Quiz) -> None:
        quiz.step = "list"
        names = [t.name for t in self.maker.topics(quiz.chats)]
        lines = [f"<b>{n}</b>  {escape(name[:70])}" for n, name in enumerate(names[:LISTED], start=1)]
        lines += [t(quiz.language, "and_more", count=len(names) - LISTED)] if len(names) > LISTED else []
        await self._say(context, quiz.person, render.fit("\n".join([t(quiz.language, "quiz_list"), "", *lines])))

    async def press(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query, person = update.callback_query, update.effective_user.id
        _, number, action, *rest = query.data.split(":")
        quiz = self.quizzes.get(person)
        if quiz is None or quiz.number != int(number):
            if await take_press(query):
                await self._say(context, person, t(self.language(person), "quiz_old"))
            return
        quiz.used = time.monotonic()
        if action == "chat" and quiz.step == "chats":
            quiz.chats ^= {int(rest[0])} & set(quiz.shared)
            await stop_loading(query)
            await changes(query.edit_message_reply_markup(InlineKeyboardMarkup(self._chat_rows(quiz))))
            return
        if action in {"chats", "all", "list", "again"} and not await self._look_who_is_in(context, quiz):
            await stop_loading(query)
            if action == "chats" and quiz.shared:
                await self._say(context, person, t(quiz.language, "quiz_one_chat"))
            else:
                await self._no_chats(context, quiz)
            return
        if not await take_press(query, without_button(query) if action == "next" else None):
            return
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
        about = t(quiz.language, "topics", count=len(topics)) if len(topics) > 1 else f"“{escape(topics[0].name[:80])}”"
        await self._say(
            context, quiz.person, t(quiz.language, "quiz_writing", count=quiz.count, about=about), [[self._button(quiz, t(quiz.language, "quiz_stop"), "stop")]],
        )
        quiz.writer = asyncio.create_task(self._write(context, quiz, topics))  # not a task of the application, which waits for those when it stops

    async def _write(self, context: ContextTypes.DEFAULT_TYPE, quiz: Quiz, topics: list[Topic]) -> None:
        problem = ""
        try:
            async for question in self.maker.questions(topics, quiz.chats, quiz.count, quiz.shortage, LANGUAGES.get(quiz.language, "")):
                quiz.ready.append(question)
                if quiz.waiting:
                    await self._next(context, quiz)
        except LLMError as exc:
            logger.warning("The quiz stopped: %s", exc)
            problem = t(quiz.language, "model_problem")
        except Exception:
            logger.exception("Writing the quiz failed")
            problem = t(quiz.language, "quiz_failed")
        quiz.writer = None
        try:
            if problem:
                await self._say(context, quiz.person, problem)
            if quiz.waiting:
                await self._next(context, quiz)
        except TelegramError as exc:
            logger.warning("The end of the quiz was not sent: %s", exc)
            quiz.waiting = False

    async def _next(self, context: ContextTypes.DEFAULT_TYPE, quiz: Quiz) -> None:
        try:
            await self._look_who_is_in(context, quiz)
            if quiz.ready:
                await self._send_question(context, quiz)
                return
        except TelegramError as exc:
            logger.warning("A question was not sent: %s", exc)
            quiz.waiting = False
            await self._say(context, quiz.person, t(quiz.language, "quiz_not_sent"), [[self._button(quiz, t(quiz.language, "next"), "next")]])
            return
        if quiz.writer and quiz.chats:
            quiz.waiting = True
            await self._say(context, quiz.person, t(quiz.language, "quiz_still"))
        else:
            await self._finish(context, quiz)

    async def _send_question(self, context: ContextTypes.DEFAULT_TYPE, quiz: Quiz) -> None:
        quiz.waiting = False
        question = quiz.ready.pop(0)
        order = question.order = random.sample(range(4), 4)
        try:
            poll = await context.bot.send_poll(
                quiz.person, f"{quiz.shown + 1}/{quiz.count}  {question.text}", [question.options[i] for i in order],
                type="quiz", is_anonymous=False, correct_option_ids=[order.index(0)], explanation=_short(render.plain_formulas(question.why), 200),
            )
        except TelegramError as exc:
            if not isinstance(exc, BadRequest):  # the connection is lost, so keep it for later
                quiz.ready.insert(0, question)
            raise
        quiz.shown += 1
        quiz.polls[poll.poll.id] = question, order.index(0)
        quiz.messages[poll.message_id] = question

    async def poll_answered(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        answer = update.poll_answer
        quiz = self.quizzes.get(answer.user.id) if answer.user else None
        if quiz is None or quiz.step != "running" or answer.poll_id not in quiz.polls or not answer.option_ids:
            return
        question, right = quiz.polls.pop(answer.poll_id)
        quiz.last, quiz.used = question, time.monotonic()
        report = self.remember(quiz.person, question.record(question.options[question.order[answer.option_ids[0]]]))
        if answer.option_ids[0] == right:
            quiz.right += 1
            await self._next(context, quiz)
            return
        quiz.missed.append(question)
        source = question.source
        page = f"{source.post.id}.{source.page}" if source.page else str(source.post.id)
        buttons = [[InlineKeyboardButton(t(quiz.language, "original"), callback_data=f"src:{page}")], [self._button(quiz, t(quiz.language, "next"), "next")]]
        buttons.insert(1, [InlineKeyboardButton(t(quiz.language, "report"), callback_data=f"report:{report}")])
        topic = f"<i>{escape(question.topic[:120])}</i>"
        told = await self._say(
            context, quiz.person,
            f"✅ <b>{escape(question.options[0])}</b>\n{escape(render.plain_formulas(question.why)[:900])}\n\n" + (f'<a href="{source.post.link}">{topic}</a>' if source.post.link else topic), buttons,
        )
        quiz.messages[told.message_id] = question

    async def _finish(self, context: ContextTypes.DEFAULT_TYPE, quiz: Quiz) -> None:
        if quiz.writer:
            quiz.writer.cancel()
            quiz.writer = None
        quiz.step, quiz.waiting = "over", False
        answered = quiz.right + len(quiz.missed)
        score = t(quiz.language, "quiz_score", right=quiz.right, answered=answered) if answered else t(quiz.language, "quiz_empty")
        lines = [f"🏁 <b>{score}</b>"]
        if quiz.missed:
            lines.append(f"\n<b>{t(quiz.language, 'quiz_again')}</b>")
            lines += [f"• {escape(name[:100])}" for name in dict.fromkeys(q.topic for q in quiz.missed)]
        elif answered:
            lines.append(t(quiz.language, "quiz_perfect"))
        if quiz.shortage.missing:
            lines.append(f"\n<b>{t(quiz.language, 'quiz_missing')}</b>")
            lines += [f"• {escape(name[:100])}" for name in quiz.shortage.missing[:15]]
        rows = [[self._button(quiz, t(quiz.language, "quiz_repeat", count=len(quiz.missed)), "again")]] if quiz.missed else []
        await self._say(context, quiz.person, render.fit("\n".join(lines), 3900) + f"\n\n{t(quiz.language, 'quiz_new')}", rows)

    # -------------------------------------------------------------- helpers

    def _button(self, quiz: Quiz, text: str, action: str) -> InlineKeyboardButton:
        return InlineKeyboardButton(text, callback_data=f"quiz:{quiz.number}:{action}")

    async def _say(self, context: ContextTypes.DEFAULT_TYPE, person: int, text: str, rows: list | None = None) -> Message:
        return await say(context, person, text, InlineKeyboardMarkup(rows) if rows else None)


def _short(text: str, limit: int) -> str:
    """Telegram allows two line breaks and 200 characters in an explanation."""
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rsplit(" ", 1)[0] + "…"
