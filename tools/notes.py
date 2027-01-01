"""Tool 5: a lasting store of course notes, filled from Telegram groups and channels.

Everything is in one SQLite file, data/notes/notes.db, so the notes survive a restart.
A post goes through these states:

    new      saved, not read yet
    read     its text can be searched
    done     its topics are known too
    picture  needs a model that can see; tried again when one is running
    unclear  a picture without readable text; described when the posts around it are read
    skipped  the model says it is chatter, a duplicate, or a file type without text
    failed   could not be read; the reason is kept

A chat is treated as a book. Messages, pictures and files are all text, in the order in which
they were sent. A title message or a forum topic starts a chapter; a pause does not. Each piece
of text knows its chapter and the post it comes from, so the original can always be shown.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from textwrap import shorten

import pymupdf

from tools.slides import SlideError, parse_slides
from tools.note_search import NoteIndex, Piece

MAX_NOTE_PAGES = 500
CHUNK_CHARS = 900
EXCERPT_CHARS = 12000  # how much text one answer is based on
CONTEXT_CHARS = 200  # how much of the message before belongs to a short one
SHORT_TEXT = 150
PICTURE_TYPES = {".jpg", ".jpeg", ".png", ".webp"}
TEXT_TYPES = {".txt", ".md", ".tex", ".csv", ".py"}
OPEN_TYPES = {".docx", ".epub", ".html"}  # PyMuPDF reads these like a PDF

SCHEMA = """
CREATE TABLE IF NOT EXISTS posts (
    id INTEGER PRIMARY KEY, chat_id INTEGER, message_id INTEGER, date TEXT,
    kind TEXT, name TEXT, caption TEXT, file_id TEXT, file_key TEXT, path TEXT, sha TEXT,
    status TEXT DEFAULT 'new', reason TEXT DEFAULT '', is_title INTEGER DEFAULT 0, reply_to INTEGER DEFAULT 0,
    thread TEXT DEFAULT '', described INTEGER DEFAULT 0, UNIQUE (chat_id, message_id));
CREATE TABLE IF NOT EXISTS chunks (post_id INTEGER, place TEXT, text TEXT);
CREATE TABLE IF NOT EXISTS topics (
    id INTEGER PRIMARY KEY, chat_id INTEGER, name TEXT, first_seen TEXT, UNIQUE (chat_id, name));
CREATE TABLE IF NOT EXISTS chats (chat_id INTEGER PRIMARY KEY, title TEXT);
CREATE TABLE IF NOT EXISTS hidden (user_id INTEGER, chat_id INTEGER, UNIQUE (user_id, chat_id));
CREATE TABLE IF NOT EXISTS vectors (key TEXT PRIMARY KEY, vector BLOB);
CREATE TABLE IF NOT EXISTS post_topics (post_id INTEGER, topic_id INTEGER, UNIQUE (post_id, topic_id));
"""


class NoteError(Exception):
    """The file cannot be used; the message is safe to show to the user."""


class NeedsEyes(Exception):
    """The file has pictures instead of text."""


@dataclass
class Post:
    id: int
    chat_id: int
    message_id: int
    date: str
    kind: str  # text, file or picture
    name: str
    caption: str
    file_id: str
    file_key: str
    path: str
    sha: str
    status: str
    reason: str
    is_title: int
    reply_to: int  # message number, or 0
    thread: str  # "12|Homework" in a group with forum topics
    described: int  # 1 when the text only describes a picture that nobody could read

    @property
    def link(self) -> str:
        """A link that opens the post for members of the chat.

        Small groups have no links. Neither have messages from before a group became a supergroup;
        Telegram Desktop exports those with negative numbers.
        """
        chat = str(self.chat_id)
        return f"https://t.me/c/{chat[4:]}/{self.message_id}" if chat.startswith("-100") and self.message_id > 0 else ""

    @property
    def can_copy(self) -> bool:
        """Imported posts and posts from before an upgrade have negative numbers, which bots cannot use."""
        return self.message_id > 0

    @property
    def title(self) -> str:
        if self.name or not self.caption:
            return self.name or {"picture": "picture"}.get(self.kind, f"post {self.message_id}")
        return shorten(self.caption.splitlines()[0], 60, placeholder="…")


@dataclass
class Section:
    """A chapter: a title with the posts below it, or the posts before the first title."""

    title: str
    posts: list[Post]


@dataclass
class Found:
    post: Post
    place: str  # "page 4", "picture 2", or "" for a message
    text: str
    section: str  # the title above it, or ""
    score: float = 0.0  # how well it fits the question; 0 when it was only added for the context
    replies_to: str = ""  # the start of the message it answers

    @property
    def page(self) -> int:
        """Page number in a PDF, or 0."""
        is_page = self.post.name.lower().endswith(".pdf") and self.place.startswith("page ")
        return int(self.place[5:]) if is_page else 0

    @property
    def has_picture(self) -> bool:
        return bool(self.post.path) and (self.post.kind == "picture" or self.page > 0)


@dataclass
class ChatInfo:
    chat_id: int
    title: str
    kinds: dict[str, int]  # how many pictures, files and messages can be searched
    topics: list[str]
    last: str  # date of the newest note
    hidden: bool
    posts: int = 0  # everything that was collected, also small talk and what is not read yet
    newest: str = ""  # date of the newest of them
    failed: int = 0  # could not be read


@dataclass
class Topic:
    name: str
    posts: int
    is_new: bool


class NoteStore:
    def __init__(self, folder: Path):
        self.files = folder / "files"
        self.files.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(folder / "notes.db", timeout=20)
        self._db.executescript(SCHEMA)
        columns = {row[1] for row in self._db.execute("PRAGMA table_info(posts)")}
        for name, kind in {"is_title": "INTEGER DEFAULT 0", "reply_to": "INTEGER DEFAULT 0", "thread": "TEXT DEFAULT ''", "described": "INTEGER DEFAULT 0"}.items():
            if name not in columns:  # a file from an earlier version
                self._db.execute(f"ALTER TABLE posts ADD COLUMN {name} {kind}")
        self._index: NoteIndex | None = None

    def close(self) -> None:
        self._db.close()

    # -------------------------------------------------------------- groups

    def watch(self, chat_id: int, title: str) -> None:
        with self._db:
            self._db.execute("INSERT OR REPLACE INTO chats VALUES (?,?)", (chat_id, title))

    def unwatch(self, chat_id: int) -> None:
        """Stop collecting. The notes stay, in case the bot is added again."""
        with self._db:
            self._db.execute("DELETE FROM chats WHERE chat_id = ?", (chat_id,))

    def watched(self) -> set[int]:
        return {row[0] for row in self._db.execute("SELECT chat_id FROM chats")}

    def hidden(self, user_id: int) -> set[int]:
        """Chats this person switched off. They are still collected, but not used for the answers."""
        return {row[0] for row in self._db.execute("SELECT chat_id FROM hidden WHERE user_id = ?", (user_id,))}

    def switch(self, user_id: int, chat_id: int) -> None:
        """Switch a chat off for one person, or on again."""
        with self._db:
            gone = self._db.execute("DELETE FROM hidden WHERE user_id = ? AND chat_id = ?", (user_id, chat_id)).rowcount
            if not gone:
                self._db.execute("INSERT INTO hidden VALUES (?,?)", (user_id, chat_id))

    def title(self, chat_id: int) -> str:
        row = self._db.execute("SELECT title FROM chats WHERE chat_id = ?", (chat_id,)).fetchone()
        return row[0] if row else ""

    def chat_info(self, chat_id: int, user_id: int) -> ChatInfo:
        rows = self._db.execute(
            "SELECT kind, COUNT(*), MAX(date) FROM posts WHERE chat_id = ? AND status IN ('read', 'done') GROUP BY kind", (chat_id,)
        ).fetchall()
        topics = [t.name for t in self.topics({chat_id})]
        last = max((date for _, _, date in rows), default="")
        posts, newest = self._db.execute("SELECT COUNT(*), MAX(date) FROM posts WHERE chat_id = ?", (chat_id,)).fetchone()
        return ChatInfo(
            chat_id, self.title(chat_id) or str(chat_id), {k: n for k, n, _ in rows}, topics, last, chat_id in self.hidden(user_id),
            posts, newest or "", self.counts({chat_id}).get("failed", 0),
        )

    def move_chat(self, old: int, new: int, title: str) -> None:
        """A group became a supergroup: it has a new ID and counts its messages from 1 again.

        The old messages get the same negative numbers as in an export of Telegram Desktop.
        """
        with self._db:
            self._db.execute(
                "UPDATE posts SET chat_id = ?, message_id = message_id - 1000000000 WHERE chat_id = ?", (new, old)
            )
            self._db.execute("UPDATE topics SET chat_id = ? WHERE chat_id = ?", (new, old))
            self._db.execute("UPDATE OR IGNORE hidden SET chat_id = ? WHERE chat_id = ?", (new, old))
        self._index = None
        self.unwatch(old)
        self.watch(new, title)

    # ------------------------------------------------------------- filling

    def add(
        self, chat_id: int, message_id: int, date: str, kind: str, name: str = "", caption: str = "",
        file_id: str = "", file_key: str = "", path: str = "", sha: str = "", status: str = "new", reason: str = "",
        reply_to: int = 0, thread: str = "",
    ) -> bool:
        """Save a post. An edited post is read again; an unchanged one is left alone.

        It then gets a new number, which was never used before. The old text may be with the model at this moment,
        and must not end up under the edited post.
        """
        number = self._db.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM posts").fetchone()[0]
        old = self._post("chat_id = ? AND message_id = ?", chat_id, message_id)
        if old:
            same_file = not (file_key or sha) or file_key == old.file_key or (sha and sha == old.sha)
            if same_file and caption == old.caption:
                return False
            self._forget(old.id)
        with self._db:
            self._db.execute(
                "INSERT INTO posts (id, chat_id, message_id, date, kind, name, caption, file_id, file_key, path, sha, status, reason,"
                " reply_to, thread) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (number, chat_id, message_id, date, kind, name, caption, file_id, file_key, path, sha, status, reason, reply_to, thread),
            )
        return True

    def save_file(self, post: Post, content: bytes) -> None:
        """Keep the file under its checksum, never under the sender's file name."""
        sha = hashlib.sha256(content).hexdigest()
        path = self.files / sha[:20]
        path.write_bytes(content)
        with self._db:
            self._db.execute("UPDATE posts SET path = ?, sha = ? WHERE id = ?", (str(path), sha, post.id))
        post.path, post.sha = str(path), sha

    def save_text(self, post: Post, parts: list[tuple[str, str]]) -> None:
        if self.post(post.id) is None:
            return  # it was edited while the model read it, and is read again
        rows = [(post.id, place, chunk) for place, text in parts for chunk in split(text, repeat_heading=post.kind == "file")]
        with self._db:
            self._db.execute("DELETE FROM chunks WHERE post_id = ?", (post.id,))
            self._db.executemany("INSERT INTO chunks VALUES (?,?,?)", rows)
            self._db.execute("UPDATE posts SET status = 'read', reason = '' WHERE id = ?", (post.id,))
        post.status, self._index = "read", None

    def copy_text(self, source: Post, post: Post) -> None:
        """The same file was sent again, so it is not read twice. Only the caption is its own."""
        rows = self._db.execute("SELECT place, text FROM chunks WHERE post_id = ? ORDER BY rowid", (source.id,)).fetchall()
        captions = set(split(source.caption, repeat_heading=source.kind == "file"))
        parts = [(place, text) for place, text in rows if place or text not in captions]
        self.save_text(post, [("", post.caption), *parts] if post.caption else parts)

    def typed(self, chats: set[int]) -> str:
        """Everything people wrote themselves. Text read from pictures is left out, because it has misread words."""
        rows = self._db.execute(f"SELECT caption FROM posts WHERE caption != '' AND chat_id IN ({_marks(chats)})", tuple(chats))
        return "\n".join(text for (text,) in rows)

    def thread(self, chat_id: int, number: int, name: str) -> str:
        """The forum topic of a post. Telegram gives its name only with some messages."""
        known = self._db.execute("SELECT thread FROM posts WHERE chat_id = ? AND thread LIKE ? LIMIT 1", (chat_id, f"{number}|%")).fetchone()
        if known and (known[0] != f"{number}|" or not name):
            return known[0]
        if known:  # the name was missing until now
            with self._db:
                self._db.execute("UPDATE posts SET thread = ? WHERE chat_id = ? AND thread = ?", (f"{number}|{name}", chat_id, f"{number}|"))
            self._index = None
        return f"{number}|{name}"

    def set_described(self, post: Post) -> None:
        with self._db:
            self._db.execute("UPDATE posts SET described = 1 WHERE id = ?", (post.id,))
        post.described, self._index = 1, None

    def set_title(self, post: Post) -> None:
        with self._db:
            self._db.execute("UPDATE posts SET is_title = 1 WHERE id = ?", (post.id,))
        post.is_title, self._index = 1, None

    def save_topics(self, post: Post, names: list[str]) -> list[str]:
        """Attach topics; returns the ones that did not exist before."""
        if self.post(post.id) is None:
            return []  # it was edited in the meantime
        known = {n.casefold(): i for i, n in self._db.execute("SELECT id, name FROM topics WHERE chat_id = ?", (post.chat_id,))}
        fresh = []
        with self._db:
            for name in names:
                topic = known.get(name.casefold())
                if topic is None:
                    row = self._db.execute(
                        "INSERT INTO topics (chat_id, name, first_seen) VALUES (?,?,?)", (post.chat_id, name, post.date)
                    )
                    topic = known[name.casefold()] = row.lastrowid
                    fresh.append(name)
                self._db.execute("INSERT OR IGNORE INTO post_topics VALUES (?,?)", (post.id, topic))
            self._db.execute("UPDATE posts SET status = 'done' WHERE id = ?", (post.id,))
        post.status = "done"
        return fresh

    def mark(self, post: Post, status: str, reason: str = "") -> None:
        with self._db:
            if status == "skipped":
                self._db.execute("DELETE FROM chunks WHERE post_id = ?", (post.id,))
        self._index = None
        with self._db:
            self._db.execute("UPDATE posts SET status = ?, reason = ? WHERE id = ?", (status, reason, post.id))
        post.status, post.reason = status, reason

    def _forget(self, post_id: int) -> None:
        with self._db:
            for table, column in (("posts", "id"), ("chunks", "post_id"), ("post_topics", "post_id")):
                self._db.execute(f"DELETE FROM {table} WHERE {column} = ?", (post_id,))
            self._db.execute("DELETE FROM topics WHERE id NOT IN (SELECT topic_id FROM post_topics)")
        self._index = None

    # ------------------------------------------------------------- reading

    def next_post(self, can_see: bool) -> Post | None:
        """The oldest post with work left, so topics grow in the order of the course."""
        waiting = "('new', 'read', 'picture')" if can_see else "('new', 'read')"
        order = " ORDER BY date, message_id"
        return self._post(f"status IN {waiting}{order}") or (can_see and self._post(f"status = 'unclear'{order}") or None)

    def new_texts(self, post: Post, limit: int) -> list[Post]:
        """This message and the unread ones after it."""
        return self._posts(
            f"chat_id = ? AND kind = 'text' AND status = 'new' ORDER BY date, message_id LIMIT {limit}", post.chat_id
        )

    def answered_by(self, post: Post) -> Post | None:
        """The message this one replies to."""
        return self._post("chat_id = ? AND message_id = ?", post.chat_id, post.reply_to) if post.reply_to else None

    def before(self, post: Post, count: int = 4) -> list[Post]:
        """The messages just before a post. Short answers need their question."""
        near = self._posts(
            "chat_id = ? AND kind = 'text' AND (date, message_id) < (?, ?) ORDER BY date DESC, message_id DESC"
            f" LIMIT {count}", post.chat_id, post.date, post.message_id,
        )
        return near[::-1]

    def sections(self, chat_id: int) -> list[Section]:
        """The chapters of a chat. Only its structure counts, never the time between two posts.

        A forum topic is a book of its own. In it, a title starts a new chapter.
        """
        books: dict[str, list[Post]] = {}
        for post in self._posts("chat_id = ? AND status IN ('read', 'done') ORDER BY date, message_id", chat_id):
            books.setdefault(post.thread, []).append(post)
        result: list[Section] = []
        for thread, posts in books.items():
            name = thread.partition("|")[2]
            chapters = [Section(name, [])]
            for post in posts:
                if post.is_title:
                    title = shorten(post.caption.splitlines()[0], 120, placeholder="…")
                    chapters.append(Section(f"{name}: {title}" if name else title, []))
                chapters[-1].posts.append(post)
            # Some people send the title last. It then has nothing below it, and pictures or files right above it.
            above, last = chapters[-2:] if len(chapters) == 2 else (None, None)
            if above and above.posts and not above.title and len(last.posts) == 1 and all(p.kind != "text" for p in above.posts):
                above.title = last.title
            result += [c for c in chapters if c.posts]
        return result

    def section_of(self, post: Post) -> Section:
        return next(s for s in self.sections(post.chat_id) if any(p.id == post.id for p in s.posts))

    def post(self, post_id: int) -> Post | None:
        return self._post("id = ?", post_id)

    def has(self, chat_id: int, message_id: int) -> bool:
        return self._post("chat_id = ? AND message_id = ?", chat_id, message_id) is not None

    def first_seen(self, chat_id: int) -> str:
        """The time of the first post the bot received itself, or an empty text."""
        return self._db.execute("SELECT MIN(date) FROM posts WHERE chat_id = ? AND message_id > 0", (chat_id,)).fetchone()[0] or ""

    def twin(self, post: Post) -> Post | None:
        """An earlier post with the same file."""
        return post.sha and self._post(
            "chat_id = ? AND sha = ? AND id != ? AND status IN ('read', 'done')", post.chat_id, post.sha, post.id
        )

    def topics(self, chats: set[int], in_order: bool = False) -> list[Topic]:
        """Topics of these chats, biggest first or in the order of the course. A topic is new for 7 days."""
        order = "t.first_seen, t.id" if in_order else "COUNT(*) DESC, t.name"
        week_ago = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
        rows = self._db.execute(
            f"SELECT t.name, COUNT(*), MIN(t.first_seen) FROM topics t JOIN post_topics p ON p.topic_id = t.id"
            f" WHERE t.chat_id IN ({_marks(chats)}) GROUP BY t.id ORDER BY {order}", tuple(chats),
        )
        return [Topic(name, count, seen > week_ago) for name, count, seen in rows]

    def topic_names(self, chats: set[int]) -> dict[int, str]:
        """The table of contents, in the order in which the topics came up."""
        return dict(self._db.execute(f"SELECT id, name FROM topics WHERE chat_id IN ({_marks(chats)}) ORDER BY first_seen, id", tuple(chats)))

    def around(self, post: Post, chars: int = 1200) -> tuple[str, str, str]:
        """Chapter title, text above and text below a post."""
        pieces = [p for p in self._pieces() if p.found.post.chat_id == post.chat_id]
        section = self.section_with(post)
        inside = {p.id for p in section.posts if not p.described}  # or one description is copied into the next
        texts = [(p.found.post, p.found.text) for p in pieces if p.found.post.id in inside]
        key = (post.date, post.message_id)
        above = "\n".join(t for p, t in texts if (p.date, p.message_id) < key)
        below = "\n".join(t for p, t in texts if (p.date, p.message_id) > key)
        return section.title, above[-chars:], below[:chars]

    def section_with(self, post: Post) -> Section:
        """The chapter a post would be in; it may not have a text yet."""
        before = None
        for section in self.sections(post.chat_id):
            if any(p.thread == post.thread and (p.date, p.message_id) <= (post.date, post.message_id) for p in section.posts):
                before = section
        return before or Section("", [])

    def counts(self, chats: set[int]) -> dict[str, int]:
        return dict(self._db.execute(
            f"SELECT status, COUNT(*) FROM posts WHERE chat_id IN ({_marks(chats)}) GROUP BY status", tuple(chats)
        ))

    def failures(self, chats: set[int], limit: int = 5) -> list[Post]:
        return self._posts(f"chat_id IN ({_marks(chats)}) AND status = 'failed' ORDER BY id DESC LIMIT {limit}", *chats)

    def text_of(self, post: Post, limit: int) -> str:
        rows = self._db.execute("SELECT place, text FROM chunks WHERE post_id = ?", (post.id,)).fetchall()
        firsts = " | ".join(dict.fromkeys(text.splitlines()[0][:80] for _, text in rows if text))
        body = "\n\n".join(text for _, text in rows)
        return f"HEADINGS: {firsts[: limit // 3]}\n\nTEXT:\n{body[: limit - limit // 3]}"

    # ---------------------------------------------------------- searching

    def index(self, model: str = "") -> NoteIndex:
        """Built again after every change; the slow parts are remembered."""
        if self._index is None or self._index.model != model:
            self._index = NoteIndex(self._pieces(), dict(self._db.execute("SELECT key, vector FROM vectors")), model)
        return self._index

    def search(
        self, words: str, chats: set[int], topics: list[int] = (), vectors: list = (), model: str = "",
        hits: int = 8, space: int = EXCERPT_CHARS,
    ) -> list[Found]:
        """What to read for a question. `words` is the question with more search words, also in other languages."""
        index = self.index(model)
        return index.read_around(index.rank(words, chats, topics, vectors), hits, space)

    def save_vectors(self, keys: list[str], vectors) -> None:
        with self._db:
            self._db.executemany("INSERT OR REPLACE INTO vectors VALUES (?,?)", [(k, v.tobytes()) for k, v in zip(keys, vectors)])
        self._index = None

    def clean_vectors(self, model: str) -> None:
        """Forget vectors of texts that changed or are gone."""
        used = set(self.index(model).keys)
        old = [(k,) for (k,) in self._db.execute("SELECT key FROM vectors") if k not in used]
        with self._db:
            self._db.executemany("DELETE FROM vectors WHERE key = ?", old)

    def _pieces(self) -> list[Piece]:
        """The chats as books: chapter after chapter, post after post, cut into pieces."""
        chunks: dict[int, list[tuple[str, str]]] = {}
        for post_id, place, text in self._db.execute("SELECT post_id, place, text FROM chunks ORDER BY rowid"):
            chunks.setdefault(post_id, []).append((place, text))
        topics: dict[int, list[int]] = {}
        for post_id, topic_id in self._db.execute("SELECT post_id, topic_id FROM post_topics"):
            topics.setdefault(post_id, []).append(topic_id)
        pieces: list[Piece] = []
        for (chat_id,) in self._db.execute("SELECT DISTINCT chat_id FROM posts").fetchall():
            first: dict[int, int] = {}  # message number -> its first piece
            for number, section in enumerate(self.sections(chat_id)):
                pictures, last = 0, ""
                for post in section.posts:
                    pictures += post.kind == "picture"
                    asked = first.get(post.reply_to, -1)
                    question = pieces[asked].found.text[:CONTEXT_CHARS] if asked >= 0 else ""
                    for place, text in chunks.get(post.id, []):
                        context = [section.title if not post.is_title else "", post.name]
                        if question:
                            context.append(question)
                        elif len(text) < SHORT_TEXT and post.kind == "text" and not post.is_title:
                            context.append(last[-CONTEXT_CHARS:])  # "0.5" means nothing without its question
                        place = place or (f"picture {pictures}" if post.kind == "picture" else "")
                        first.setdefault(post.message_id, len(pieces))
                        pieces.append(Piece(
                            Found(post, place, text, section.title, replies_to=question), (chat_id, number), "\n".join(x for x in context if x),
                            tuple(topics.get(post.id, ())), asked,
                        ))
                        last = text
        return pieces

    def _post(self, where: str, *values) -> Post | None:
        return next(iter(self._posts(where + " LIMIT 1", *values)), None)

    def _posts(self, where: str, *values) -> list[Post]:
        rows = self._db.execute(
            "SELECT id, chat_id, message_id, date, kind, name, caption, file_id, file_key, path, sha, status, reason, is_title,"
            f" reply_to, thread, described FROM posts WHERE {where}", values,
        )
        posts = [Post(*row) for row in rows]
        for post in posts:
            if post.path:  # only the name counts, so the project folder can be moved
                post.path = str(self.files / re.split(r"[\\/]", post.path)[-1])
        return posts


def _marks(values: set) -> str:
    return ",".join("?" * len(values))


# ----------------------------------------------------------- reading files


def sort_post(text: str, name: str, is_photo: bool, problem: str = "") -> dict | None:
    """What to do with a post, as values for `NoteStore.add`. None means there is nothing to read.

    With a `problem`, the file itself cannot be used. The words written under it still count, like a deadline.

    Every message with text is saved. Whether it is chatter is decided by the model, not by its length.
    """
    end = Path(name.lower()).suffix
    if problem:
        return {"kind": "text"} if text else {"kind": "file", "status": "failed", "reason": problem}
    if is_photo or end in PICTURE_TYPES:
        return {"kind": "picture"}
    if end in {".pdf", ".pptx", ".ipynb"} | TEXT_TYPES | OPEN_TYPES:
        return {"kind": "file"}
    if text and not text.startswith("/"):
        return {"kind": "text"}  # also the words under a file of another type
    return {"kind": "file", "status": "skipped", "reason": "This file type has no text I can read"} if name else None


def read_file(path: str, name: str) -> tuple[list[tuple[str, str]], list[int]]:
    """Text of a file as (place, text) pairs, and the page numbers that are only pictures."""
    end = Path(name.lower()).suffix
    if end in {".pdf", ".pptx"}:
        try:
            deck = parse_slides(path, name, MAX_NOTE_PAGES)
        except SlideError as exc:
            if "almost no text" in str(exc):
                raise NeedsEyes from exc
            raise NoteError(str(exc)) from exc
        word = "page" if end == ".pdf" else "slide"
        parts = [(f"{word} {s.pages[-1]}", s.text) for s in deck.slides if s.text]
        return parts, [s.pages[-1] for s in deck.slides if s.image_only and end == ".pdf"]
    try:
        if end == ".ipynb":
            cells = json.loads(Path(path).read_text(encoding="utf-8"))["cells"]
            parts = [(f"cell {i}", "".join(c["source"])) for i, c in enumerate(cells, start=1)]
        elif end in OPEN_TYPES:
            with pymupdf.open(path, filetype=end[1:]) as doc:
                parts = [("", "\n".join(page.get_text() for page in doc))]
        else:
            parts = [("", Path(path).read_text(encoding="utf-8", errors="replace"))]
    except Exception as exc:  # damaged files raise many types
        raise NoteError("The file could not be opened. It looks damaged.") from exc
    parts = [(place, text.strip()) for place, text in parts if text.strip()]
    if not parts:
        raise NoteError("There is no text in this file.")
    return parts, []


def page_picture(path: str, page: int) -> bytes:
    with pymupdf.open(path, filetype="pdf") as doc:
        return doc[page - 1].get_pixmap(dpi=130).tobytes("png")


def original_picture(found: Found) -> bytes:
    return page_picture(found.post.path, found.page) if found.page else Path(found.post.path).read_bytes()


def is_scan(found: Found) -> bool:
    """Its text was read from a picture, so words can be wrong. A PDF page with real text is no scan."""
    if not found.has_picture or not found.page:
        return found.has_picture
    with pymupdf.open(found.post.path, filetype="pdf") as doc:
        return len(doc[found.page - 1].get_text().strip()) < 50


def page_count(path: str) -> int:
    with pymupdf.open(path, filetype="pdf") as doc:
        return doc.page_count


def join_words(text: str) -> str:
    """Join words that a printed page splits at the end of a line, or the search cannot find them."""
    return re.sub(r"(?<=[^\W\d_])[-\u058a]\n(?=[^\W\d_])", "", text)


def split(text: str, repeat_heading: bool = True) -> list[str]:
    """Pieces of about 900 characters, cut between lines or sentences.

    Pages of a file start with a heading, which is repeated in every piece.
    """
    text = text.strip()
    if len(text) <= CHUNK_CHARS:
        return [text] if text else []
    lines = [x.strip() for line in text.splitlines() for x in _short_lines(line) if x.strip()]
    heading = lines[0] if repeat_heading and len(lines[0]) <= 100 else ""
    pieces, current = [], ""
    for line in lines:
        if current and len(current) + len(line) > CHUNK_CHARS:
            pieces.append(current)
            current = heading
        current = f"{current}\n{line}" if current else line
    return pieces + [current]


def _short_lines(line: str) -> list[str]:
    if len(line) <= CHUNK_CHARS // 2:
        return [line]
    parts = re.split(r"(?<=[.!?։:])\s+", line)
    return [p[i : i + CHUNK_CHARS // 2] for p in parts for i in range(0, len(p), CHUNK_CHARS // 2)]
