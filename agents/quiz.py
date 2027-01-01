"""The quiz agent: writes multiple-choice questions about the notes and checks them.

A quiz has no question to search with, so it goes from topic to topic. For each one the model reads
a few neighbouring pages and writes two questions. Then it answers them itself without seeing the key.
A question stays only when it finds the same single right answer twice, in a different order each time.
Armenian questions are also checked with a dictionary, because the model invents words.

Photos go into the prompt as photos, without the text that was read from them. That text has misread
words, and the model copies them into its questions.
"""

from __future__ import annotations

import asyncio
import logging
import random
import re
from dataclasses import dataclass, field, replace
from typing import AsyncIterator

from agents import prompts
from agents.librarian import Librarian, excerpts, is_armenian, possible_languages
from llm_backend import AnswerCutOff
from tools import notes
from tools.notes import Found
from tools.spelling import Spelling, armenian_words, stem

logger = logging.getLogger("quiz")

READ_CHARS = 3500  # two or three pages: enough for a question, and the model stays with the subject
LEAST_CHARS = 200  # a topic with less text has nothing to ask about
TRIES = 3  # after so many in a row without a good question, a topic is left out
PHOTOS = 3  # the most photos in one prompt
QUESTION_CHARS, OPTION_CHARS = 290, 100  # limits of a Telegram quiz
CHOOSE_FIRST = {
    "English": "Please choose an answer in the quiz first. Then I can explain it. I can also translate the question or explain a word in it.",
    "Armenian": "Նախ ընտրիր պատասխանը, հետո կբացատրեմ։ Կարող եմ նաև թարգմանել հարցը կամ բացատրել որևէ բառ։",
    "Russian": "Сначала выбери ответ, потом я объясню. Ещё могу перевести вопрос или объяснить слово из него.",
}
NOT_A_SUBJECT = "Course organization"  # deadlines and rooms


@dataclass
class Topic:
    name: str
    found: list[Found] | None = None  # None: from the person's own list, it has to be searched first


@dataclass
class Question:
    topic: str
    text: str
    options: list[str]  # the right one is first; they are shuffled when they are shown
    why: str
    source: Found
    pages: list[Found] = field(default_factory=list)  # what it was written from, for questions about it
    order: list[int] = field(default_factory=lambda: [0, 1, 2, 3])  # how the options were shown

    def shown(self, with_key: bool) -> str:
        listed = "\n".join(f"{n}) {self.options[i]}" for n, i in enumerate(self.order, start=1))
        key = f"\nRight answer: {self.order.index(0) + 1}) {self.options[0]}\nWhy: {self.why}" if with_key else ""
        return f"{self.text}\n{listed}{key}"

    def record(self, chosen: str) -> dict:
        """For a report about this question."""
        return {
            "kind": "quiz", "question": self.text, "answer": f"{self.options[0]} ({self.why})", "chosen": chosen, "options": self.options, "topic": self.topic,
            "excerpts": [{"message": f.post.message_id, "chat": f.post.chat_id, "title": f.section, "place": f.place, "text": f.text} for f in self.pages],
        }


@dataclass
class Shortage:
    """Why a quiz can be shorter than asked."""

    missing: list[str] = field(default_factory=list)  # topics the notes say nothing about


class QuizMaker:
    def __init__(self, librarian: Librarian, spelling: Spelling | None = None):
        self.librarian, self.llm, self.spelling = librarian, librarian.llm, spelling
        self.turn = asyncio.Semaphore(1)  # quizzes take turns, so questions about notes always have a free place
        self.writing = 0

    # ------------------------------------------------------------- topics

    def topics(self, chats: set[int]) -> list[Topic]:
        """All topics with enough text to ask about, in the order of the notes."""
        store = self.librarian.store
        texts: dict[int, list[Found]] = {}
        for piece in store.index(self.librarian.model).pieces:
            post = piece.found.post
            if post.chat_id in chats and not post.is_title and not post.described:
                for topic in piece.topics:
                    texts.setdefault(topic, []).append(piece.found)
        named = [(name, texts.get(number, [])) for number, name in store.topic_names(chats).items()]
        return [Topic(name, found) for name, found in named if name != NOT_A_SUBJECT and sum(len(f.text) for f in found) >= LEAST_CHARS]

    async def _read(self, topic: Topic, chats: set[int]) -> list[Found]:
        """Some neighbouring pieces. A big topic gives other ones each time."""
        if topic.found is None:
            found, _ = await self.librarian.search(topic.name, chats, hits=6, space=READ_CHARS)
            found = [f for f in found if not f.post.described]
            if not found:
                return []
            # The search always finds something. Without this check the quiz is about the wrong topic.
            reply = await self.llm.generate_json(prompts.relevant(topic.name, excerpts(found)), prompts.RELEVANT_SCHEMA, 0, 500, "relevant")
            return [found[n - 1] for n in sorted(set(reply["excerpts"])) if 1 <= n <= len(found)]
        sizes = [len(f.text) for f in topic.found]
        starts = [i for i in range(len(sizes)) if i == 0 or sum(sizes[i:]) >= READ_CHARS]
        first, size, picked = random.choice(starts), 0, []
        for found in topic.found[first:]:
            if picked and (size + len(found.text) > READ_CHARS or len({f.post.id for f in [*picked, found] if f.post.kind == "picture"}) > PHOTOS):
                break
            picked.append(found)
            size += len(found.text)
        return picked

    # ---------------------------------------------------------- questions

    async def questions(self, topics: list[Topic], chats: set[int], count: int, shortage: Shortage, language: str = "") -> AsyncIterator[Question]:
        """Up to `count` questions, one topic after another. Each is given out as soon as it is ready.

        Without a `language`, they are in the language of the notes.
        """
        left = random.sample(topics, len(topics))
        spare: dict[str, list[Question]] = {}
        asked: dict[str, list[str]] = {}
        tries = {t.name: 0 for t in left}
        made = 0
        while left and made < count:
            topic = left.pop(0)
            ready = spare.pop(topic.name, [])
            if not ready:
                self.writing += 1
                try:
                    async with self.turn:
                        ready = await self._write(topic, chats, asked.setdefault(topic.name, []), tries[topic.name], language)
                finally:
                    self.writing -= 1
                tries[topic.name] += 1
            if ready is None:  # the notes say nothing about it
                shortage.missing.append(topic.name)
                continue
            if ready:
                made += 1
                spare[topic.name] = ready[1:]
                tries[topic.name] = 0
                yield ready[0]
            if tries[topic.name] < TRIES:
                left.append(topic)  # its next turn comes after all other topics

    async def _write(
        self, topic: Topic, chats: set[int], asked: list[str], strange_words: int = 0, language: str = ""
    ) -> list[Question] | None:
        """`strange_words`: how many unknown words a question may have. Each new try is less strict, or a
        subject with words that are missing in the dictionary would never get a question."""
        try:
            found = await self._read(topic, chats)
        except AnswerCutOff:
            return []
        if not found:
            return None
        pages = found
        written = topic.name + "".join(f.text for f in found)
        found, text, photos = _look(found) if await self.llm.can_see() else (found, excerpts(found), [])
        language = language or ("Armenian" if is_armenian(written) else "Russian" if re.search("[А-Яа-я]", written) else "English")
        armenian = language == "Armenian"
        try:
            reply = await self.llm.generate_json(
                prompts.quiz(topic.name, text, language, asked, photos), prompts.quiz_schema(armenian), 0.4, 1300, "quiz"
            )
        except AnswerCutOff:
            return []
        if not reply["items"]:
            return None if topic.found is None and not asked else []
        good = []
        known = {stem(w) for w in armenian_words(f"{topic.name}\n{self.librarian.store.typed(chats)}")} if self.spelling and armenian else set()
        for item in reply["items"]:
            question = _clean(item, topic.name, found)
            if question is None or question.text in asked:
                continue
            question.pages = pages
            asked.append(question.text)
            strange = self.spelling.unknown(" ".join([question.text, *question.options]), known) if self.spelling and armenian else []
            if len(strange) > strange_words:
                logger.info("Dropped for its words: %s", ", ".join(strange))
                continue
            if await self._is_clear(question, text, photos):
                good.append(question)
        logger.info("Topic '%s': %s of %s questions are good", topic.name[:40], len(good), len(reply["items"]))
        return good

    async def help(self, message: str, open_question: Question | None, answered: Question | None, language: str = "") -> str:
        """Answers a message during a quiz. It reads only the pages of the question and searches nothing.

        While a question waits for an answer, the model does not even get its pages, or it lets the answer slip out.
        """
        text, photos = "", []
        if answered and not open_question:
            _, text, photos = _look(answered.pages) if await self.llm.can_see() else (None, excerpts(answered.pages), [])
        reply = await self.llm.generate_json(
            prompts.quiz_help(message, text, open_question.shown(False) if open_question else "", answered.shown(True) if answered else "", photos, language),
            prompts.help_schema(possible_languages(message, language)), 0, 700, "quiz help",
        )
        if open_question and reply["wants"] == "to know the right answer":
            return CHOOSE_FIRST[reply["language"]]
        return reply["reply"].strip()

    async def _is_clear(self, question: Question, text: str, photos: list[bytes]) -> bool:
        """The model does not see the key and may name several right answers, or none."""
        for _ in range(2):
            order = random.sample(range(4), 4)
            listed = [question.options[i] for i in order]
            reply = await self.llm.generate_json(prompts.solve_quiz(text, question.text, listed, photos), prompts.SOLVE_SCHEMA, 0, 60, "check quiz")
            if reply["correct"] != [order.index(0) + 1]:
                return False
        return True


def _look(found: list[Found]) -> tuple[list[Found], str, list[bytes]]:
    """Every scan once, shown as a picture. Real text stays text."""
    kept: dict[tuple, Found] = {}
    photos: list[bytes] = []
    for number, f in enumerate(found):
        if not notes.is_scan(f):
            kept[(number,)] = f
        elif (f.post.id, f.page) not in kept and len(photos) < PHOTOS:
            photos.append(notes.original_picture(f))
            kept[(f.post.id, f.page)] = replace(f, text=f"(picture {len(photos)})")
    return list(kept.values()), excerpts(list(kept.values())), photos


def _clean(item: dict, topic: str, found: list[Found]) -> Question | None:
    """The checks that need no model. None when the question cannot be used."""
    text, right, *wrong = (_tidy(x) for x in (item["question"], item["correct"], *item["wrong"]))
    options = [x.rstrip(" :։.") for x in (right, *wrong)]
    usable = (
        1 <= item["source"] <= len(found)
        and 10 <= len(text) <= QUESTION_CHARS
        and all(0 < len(x) <= OPTION_CHARS for x in options)
        and len({re.sub(r"[\W_]+", "", x).lower() or x for x in options}) == 4
        and len(options[0]) <= 1.6 * max(len(x) for x in options[1:]) + 10  # or the longest answer is always the right one
        and not re.search("[ա-և][Ա-Ֆ]", " ".join([text, *options]))  # two words grown together
    )
    return Question(topic, text, options, _tidy(item["why"]), found[item["source"] - 1]) if usable else None


def _tidy(text: str) -> str:
    text = " ".join(text.split())
    text = re.sub(r"^(?:[\s:;,.)\]]+|\d\)\s+)+", "", text)
    return re.sub(r"\s*:$", "։", text) if is_armenian(text) else text


def read_topics(text: str, known: list[Topic]) -> list[Topic]:
    """A list of topics from a message: numbers of known topics like "3-7, 12", or one topic per line."""
    if re.fullmatch(r"[\d\s,;.\-–]+", text):
        numbers: list[int] = []
        for first, last in re.findall(r"(\d+)(?:\s*[-–]\s*(\d+))?", text):
            numbers += range(int(first), min(int(last or first), len(known)) + 1)
        return [known[n - 1] for n in dict.fromkeys(numbers) if 1 <= n <= len(known)]
    lines = [re.sub(r"^\s*(?:[-•*–]|\d+\s*[.)։])\s*", "", line).strip()[:200] for line in re.split(r"[\n;]", text)]
    return [Topic(line) for line in dict.fromkeys(lines) if len(line) > 1]
