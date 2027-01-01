"""The notes agent: reads new posts of the chats, finds their topics and answers questions.

The same rule as for lesson plans: the model writes, code checks. An answer is shown only
when it names excerpts that were really given to the model.
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Awaitable, Callable

from agents import prompts
from llm_backend import AnswerCutOff, LLMError, LocalLLM
from tools import notes
from tools.embeddings import BATCH, Embedder
from tools.notes import Found, NeedsEyes, NoteError, NoteStore, Post

logger = logging.getLogger("notes")

TOPIC_CHARS = 6000  # how much of a post the model reads to name its topics
PICTURE_PAGES = 300  # the most pages of one scan that are read
MAX_LISTED = 80  # topics the model can choose from
LOOK_AT = 2  # original pictures that go into the prompt of an answer
SIFT_SIZE = 15  # messages judged in one request
TITLE_CHARS = 200  # a longer message is never a title
UNREADABLE = "The model could not read this picture. It may be handwriting"
DESCRIBED = "a photo that could not be read, only a description"
DOWNLOADS = 5  # how often a file is asked for before the bot gives up


class TryLater(Exception):
    """Telegram did not send a file in time. The post stays new."""


@dataclass
class Answer:
    text: str  # empty when the notes do not contain the answer
    sources: list[Found]  # the excerpts it uses, or the closest ones when there is no answer
    trace: dict = field(default_factory=dict)  # how it was found, for a report about a wrong answer


class Librarian:
    def __init__(
        self, llm: LocalLLM, store: NoteStore, download: Callable[[str], Awaitable[bytes]], embedder: Embedder | None = None
    ):
        self.llm, self.store, self.download, self.embedder = llm, store, download, embedder
        self.wake = asyncio.Event()
        self.tries: dict[int, int] = {}  # post -> downloads that failed

    # ------------------------------------------------------ new posts

    async def run(self, is_busy: Callable[[], bool], pause: float = 30) -> None:
        """Reads posts one by one, forever. A person who uses the bot goes first."""
        while True:
            try:
                worked = not is_busy() and await self.step()
            except (LLMError, TryLater) as exc:
                logger.warning("Waiting: %s", exc)
                worked = False
            except Exception:
                logger.exception("Reading a post failed")
                worked = False
            if not worked:
                self.wake.clear()
                try:
                    await asyncio.wait_for(self.wake.wait(), pause)
                except asyncio.TimeoutError:
                    pass

    async def step(self) -> bool:
        """Do the next piece of work. False when there is nothing to do."""
        if not await self.llm.is_ready():
            return False
        can_see = await self.llm.can_see()
        post = self.store.next_post(can_see)
        if post is None:
            return await self._embed()
        if post.kind == "text" and post.status == "new":
            await self._sift(self.store.new_texts(post, SIFT_SIZE))
            return True
        if post.status in {"new", "picture", "unclear"}:
            try:
                await (self._describe(post) if post.status == "unclear" else self._read(post, can_see))
            except AnswerCutOff:  # it would happen again, and block all posts behind this one
                self.store.mark(post, "failed", "The model could not finish reading it")
            except LLMError:
                raise
            except TryLater:
                self.tries[post.id] = self.tries.get(post.id, 0) + 1
                if self.tries[post.id] < DOWNLOADS:
                    raise
                self.store.mark(post, "failed", "Telegram did not send this file")
            except NoteError as exc:
                self.store.mark(post, "failed", str(exc))
            except Exception as exc:  # one strange file must not block all others
                logger.exception("Could not read post %s", post.message_id)
                self.store.mark(post, "failed", f"Unexpected error: {type(exc).__name__}")
        else:
            await self._find_topics(post)
        logger.info("Post %s: %s %s", post.message_id, post.status, post.reason)
        return True

    async def _sift(self, posts: list[Post]) -> None:
        """The model reads messages like a conversation and says which ones are worth keeping."""
        earlier = [p.caption[:300] for p in self.store.before(posts[0])]
        numbers = {p.message_id: n for n, p in enumerate(posts, start=1)}
        texts = [(f"(reply to {numbers[p.reply_to]}) " if p.reply_to in numbers else "") + p.caption[:600] for p in posts]
        try:
            reply = await self.llm.generate_json(
                prompts.sift(earlier, texts), prompts.SIFT_SCHEMA, 0, 700, "sift"
            )
        except AnswerCutOff:
            reply = {"messages": []}
        verdict = {x["id"]: x["role"] for x in reply["messages"]}
        for number, post in enumerate(posts, start=1):
            role = verdict.get(number, "note")  # when the model forgets a message, keep it
            if role != "chatter":
                self.store.save_text(post, [("", post.caption)])
                if role == "title" and len(post.caption) <= TITLE_CHARS:
                    self.store.set_title(post)
            else:
                self.store.mark(post, "skipped", "Chatter")
        for post in posts:
            question = self.store.answered_by(post) if post.status == "read" else None
            if question and question.kind == "text" and question.status == "skipped":
                self.store.save_text(question, [("", question.caption)])  # an answer needs its question
        logger.info("Judged %s messages, kept %s", len(posts), sum(p.status == "read" for p in posts))

    async def _read(self, post: Post, can_see: bool) -> None:
        parts = [("", post.caption)] if post.caption else []
        if not post.path:
            self.store.save_file(post, await self.download(post.file_id))
        twin = self.store.twin(post)
        if twin:
            chapter = self.store.section_with(post).posts
            if post.caption in {"", twin.caption} and any(p.id == twin.id for p in chapter):
                self.store.mark(post, "skipped", f"The same file as post {twin.message_id}")
            elif twin.described:
                self.store.mark(post, "unclear")  # described again, because the text around it is different
            else:
                self.store.copy_text(twin, post)  # one page can belong to two titles
            return
        if post.kind == "picture":
            if not can_see:
                self.store.mark(post, "picture")
                return
            try:
                parts.append(("", await self._look(Path(post.path).read_bytes())))
            except NoteError:
                self.store.mark(post, "unclear")
                return
        else:
            try:
                text, pictures = notes.read_file(post.path, post.name)
            except NeedsEyes:
                if not post.name.lower().endswith(".pdf"):
                    raise NoteError("There is no text in this file, only pictures.") from None
                if not can_see:
                    self.store.mark(post, "picture")
                    return
                text, pictures = [], list(range(1, notes.page_count(post.path) + 1))
            parts += text
            if can_see:
                for page in pictures[:PICTURE_PAGES]:
                    try:
                        parts.append((f"page {page}", await self._look(notes.page_picture(post.path, page))))
                    except NoteError:  # the other pages are still useful
                        logger.info("Post %s: page %s is unreadable", post.message_id, page)
        if not any(text for _, text in parts):
            raise NoteError("No text was found.")
        self.store.save_text(post, parts)
        if post.kind == "file" and can_see and len(pictures) > PICTURE_PAGES:
            self.store.mark(post, "read", f"Only the first {PICTURE_PAGES} of {len(pictures)} picture pages were read")

    async def _describe(self, post: Post) -> None:
        """A photo without readable text still belongs to its chapter: link it to the posts around it."""
        title, above, below = self.store.around(post)
        reply = await self.llm.generate_json(
            prompts.describe(Path(post.path).read_bytes(), title, above, below), prompts.DESCRIBE_SCHEMA, 0, 400, "describe"
        )
        if not reply["is_course_material"] and not post.caption:
            self.store.mark(post, "skipped", "Not course material")
            return
        text = f"({reply['kind']}, {DESCRIBED}) {reply['about']} {', '.join(reply['words'])}"
        self.store.save_text(post, [("", x) for x in (post.caption, text) if x])
        self.store.set_described(post)

    async def _embed(self) -> bool:
        """Make the missing vectors, a few at a time."""
        if self.embedder is None or not await self.embedder.is_ready():
            return False
        index = self.store.index(self.model)
        missing = index.without_vector(BATCH)
        if not missing:
            return False
        vectors = await self.embedder.passages([index.pieces[i].full_text for i in missing])
        self.store.save_vectors([index.keys[i] for i in missing], vectors)
        if len(missing) < BATCH:
            self.store.clean_vectors(self.model)
        return True

    async def _look(self, picture: bytes) -> str:
        try:
            text = await self.llm.generate(prompts.read_picture(picture), 0, 2000, label="read picture")
        except AnswerCutOff as exc:
            text = exc.text  # a very full page, or the model repeats itself
        if text.count("[unclear]") * 3 > len(text.split()) or _repeats(text):
            raise NoteError(UNREADABLE)
        return notes.join_words(text)

    async def _find_topics(self, post: Post) -> None:
        title = self.store.section_of(post).title
        if title:  # the person who posted it already named the topic
            self.store.save_topics(post, [title])
            return
        known = [t.name for t in self.store.topics({post.chat_id})]
        text = self.store.text_of(post, TOPIC_CHARS)
        talk = [p.caption[:300] for p in self.store.before(post)] if post.kind == "text" else []
        try:
            reply = await self.llm.generate_json(
                prompts.topics(known, post.name, text, talk), prompts.TOPICS_SCHEMA, 0, 300, "topics"
            )
        except AnswerCutOff:
            reply = {"is_course_material": True, "topics": []}
        if post.kind == "picture" and not reply["is_course_material"]:
            self.store.mark(post, "skipped", "Not course material")
            return
        names = list(dict.fromkeys(" ".join(n.split())[:60] for n in reply["topics"] if n.strip()))
        fresh = self.store.save_topics(post, names)
        if fresh:
            logger.info("New topics: %s", ", ".join(fresh))

    # ------------------------------------------------------- questions

    async def search(
        self, question: str, chats: set[int], hits: int = 8, space: int = notes.EXCERPT_CHARS, language: str = "", trace: dict | None = None
    ) -> tuple[list[Found], str]:
        """What to read for a question, and the language for the answer: the one of the question.

        `language` is the one the person chose. It counts when the question does not show its own.
        """
        names = self.store.topic_names(chats)
        listed = names if len(names) <= MAX_LISTED else await self._likely_topics(names, question, chats)
        try:
            plan = await self.llm.generate_json(
                prompts.plan_search(question, list(listed.values()), language), prompts.SEARCH_SCHEMA, 0, 400, "search words"
            )
        except AnswerCutOff:  # it repeats one word until the limit; the question alone still finds a lot
            plan = {"language": language or "English", "armenian": "", "english": "", "russian": "", "topics": []}
        plan["armenian"] = re.sub(r"(\w+)(?:\W+\1\b)+", r"\1", plan["armenian"])  # one word again and again
        numbers = list(listed)
        topics = [numbers[n - 1] for n in dict.fromkeys(plan["topics"]) if 1 <= n <= len(numbers)]
        words = " ".join((question, plan["armenian"], plan["english"], plan["russian"]))
        meanings = [question, plan["armenian"]] if plan["armenian"] else [question]
        vectors = await self.embedder.questions(meanings) if self.embedder else []
        found = self.store.search(words, chats, topics, vectors, self.model, hits, space)
        if trace is not None:
            trace |= {"search words": {k: plan[k] for k in ("armenian", "english", "russian")}, "topics": [names[n] for n in topics]}
            trace["excerpts"] = [
                {"number": n, "message": f.post.message_id, "chat": f.post.chat_id, "title": f.section, "place": f.place, "score": round(f.score, 3), "text": f.text}
                for n, f in enumerate(found, start=1)
            ]
        possible = possible_languages(question, language)
        return found, possible[0] if len(possible) == 1 else plan["language"]

    async def answer(self, question: str, chats: set[int], language: str = "") -> Answer:
        names = self.store.topic_names(chats)
        trace: dict = {}
        found, language = await self.search(question, chats, language=language, trace=trace)
        if not found:
            return Answer("", [], trace)
        reply = await self.llm.generate_json(
            prompts.answer(question, excerpts(found), language, contents(names), self._originals(found)),
            prompts.answer_schema(language == "Armenian"), 0, 900, "answer",
        )
        trace["model"] = reply
        used = [found[i - 1] for i in dict.fromkeys(reply["excerpts"]) if 1 <= i <= len(found)]
        from_list = 0 in reply["excerpts"] and bool(names)
        if not reply["found"] or not (used or from_list) or not reply["answer"].strip():
            closest = sorted((f for f in found if f.score), key=lambda f: -f.score)
            photos = [f for f in closest[3:] if f.post.described][:2]  # the answer may be on a page that only a person can read
            return Answer("", closest[:3] + photos, trace)
        return Answer(reply["answer"].strip(), used, trace)

    @property
    def model(self) -> str:
        return self.embedder.model if self.embedder else ""

    async def _likely_topics(self, names: dict[int, str], question: str, chats: set[int]) -> dict[int, str]:
        """In a big archive the model sees only the topics of the places a first search finds."""
        index = self.store.index(self.model)
        total = index.rank(question, chats, vectors=await self.embedder.questions([question]) if self.embedder else [])
        near = [t for i in sorted(total, key=lambda i: -total[i]) for t in index.pieces[i].topics]
        return {t: names[t] for t in list(dict.fromkeys(near))[:MAX_LISTED] if t in names}

    def _originals(self, found: list[Found]) -> list[tuple[int, bytes]]:
        """The original pictures of the best places, because their text can contain reading mistakes."""
        best = sorted((n for n, f in enumerate(found, start=1) if f.score and f.has_picture), key=lambda n: -found[n - 1].score)
        return [(n, notes.original_picture(found[n - 1])) for n in sorted(best[:LOOK_AT])]


def is_armenian(text: str) -> bool:
    """The alphabet decides, so an Armenian question with English terms stays Armenian."""
    return any("\u0531" <= c <= "\u0587" for c in text)


def possible_languages(text: str, chosen: str = "") -> list[str]:
    """What a message can be written in, by its letters. Latin letters can also be Armenian: "inch e"."""
    if is_armenian(text):
        return ["Armenian"]
    if re.search("[А-Яа-я]", text):
        return ["Russian"]
    words = re.findall(r"[^\W\d_]{2,}", text)
    if chosen and len(words) < 2 and all(len(w) == 2 for w in words):
        return [chosen]  # only a formula, like "E = mc2"
    return list(dict.fromkeys(["English", "Armenian", chosen or "English"]))


def contents(names: dict[int, str], limit: int = 3000) -> str:
    lines, size = [f"{len(names)} topics in all:"], 0
    for number, name in enumerate(names.values()):
        size += len(name) + 3
        if size > limit:
            return "\n".join([*lines, f"- and {len(names) - number} more"])
        lines.append(f"- {name}")
    return "\n".join(lines)


def _repeats(text: str) -> bool:
    """The model writes the same words again and again when it cannot read a picture.

    In 100 real pictures of notes at least 78% of the three-word groups were different, in a loop 3%.
    """
    words = text.split()
    groups = [tuple(words[i : i + 3]) for i in range(len(words) - 2)]
    return len(groups) >= 40 and len(set(groups)) < 0.4 * len(groups)


def excerpts(found: list[Found]) -> str:
    """Numbered pieces in the order of the notes, with the title above each section."""
    blocks, title = [], None
    for number, f in enumerate(found, start=1):
        if f.section and f.section != title:
            blocks.append(f"=== {f.section} ===")
        title = f.section
        where = ", ".join(x for x in (f.post.name, f.place, f.post.date[:10]) if x)
        answers = f', this is the reply to "{" ".join(f.replies_to.split())}"' if f.replies_to else ""
        blocks.append(f"[{number}] {where}{answers}\n{f.text}")
    return "\n\n".join(blocks)
