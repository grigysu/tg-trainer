"""The notes channel: collecting posts, topics, answers, and who may read them."""

import asyncio
import json
import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from telegram import Update
from telegram.error import TimedOut

import bot
from agents.librarian import Answer, Librarian
from config import load_settings
from helpers import LECTURE, FakeLLM, make_pdf
from llm_backend import AnswerCutOff, LLMError
from test_bot import Chat, FakeTelegram
from tools.notes import NoteStore, join_words, split

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from import_chat import import_export  # noqa: E402

CHANNEL = -1001234567890
LONG = "Fine-tuning updates all weights of a trained network with a small learning rate, so old knowledge is kept."


class NotesLLM(FakeLLM):
    """Names topics by simple rules and answers with the first excerpt."""

    sees = False

    async def can_see(self):
        return self.sees

    async def generate(self, messages, temperature=0.3, max_tokens=1000, schema=None, label=""):
        self.labels.append(label)
        return "Handwritten: the loss is the mean of squared errors."

    async def generate_json(self, messages, schema, temperature=0.3, max_tokens=1000, label=""):
        text = messages[1]["content"]
        if label == "sift":
            self.labels.append(label)
            listed = [x.split(". ", 1) for x in text.split("\nMESSAGES\n")[1].splitlines()]
            role = lambda x: "chatter" if "thanks" in x or "see you" in x else "title" if x[1:2] == ")" else "note"
            return {"messages": [{"id": int(n), "role": role(x)} for n, x in listed]}
        if label == "topics":
            self.labels.append(label)
            post = text.split("FILE NAME")[1].split("MESSAGES AROUND")[0].lower()
            names = ["Transfer learning"] if "fine-tuning" in post else ["Loss functions"] if "loss" in post else ["Other"]
            return {"is_course_material": "selfie" not in post, "topics": names}
        if label == "search words":
            return {"language": "English", "english": "fine-tuning weights", "armenian": "քաշեր", "russian": "веса", "topics": [1]}
        if label == "describe":
            return {"is_course_material": "Post about nothing" not in str(messages), "kind": "handwriting", "about": "Notes on a charged sphere.", "words": ["գունդ"]}
        if label == "answer":
            self.prompt = messages[1]["content"]
            return self.answers.get("answer", {"found": True, "answer": "It updates <all> weights.", "excerpts": [1, 99]})
        return await super().generate_json(messages, schema, temperature, max_tokens, label)


@pytest.fixture
async def setup(tmp_path, monkeypatch):
    for name, value in {
        "TELEGRAM_BOT_TOKEN": "1:TEST", "ALLOWED_TELEGRAM_IDS": "*", "MAX_USERS": "1", "SEAT_MINUTES": "10",
        "NOTES_CHAT_IDS": str(CHANNEL), "NOTES_OWNER_IDS": "7", "EMAIL_DRY_RUN": "true", "EMBED_BASE_URL": "",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(bot, "DATA_DIR", tmp_path)
    monkeypatch.setattr("tools.run_log.DATA_DIR", tmp_path)
    server = FakeTelegram()
    server.members = {7}
    app = bot.build_app(load_settings(), NotesLLM(), server)
    await app.initialize()
    yield Channel(app, server)
    await app.shutdown()
    app.bot_data["librarian"].store.close()


class Channel:
    def __init__(self, app, server):
        self.app, self.server, self.count = app, server, 0
        self.member, self.stranger = Chat(app, server, 7), Chat(app, server, 8)
        self.librarian: Librarian = app.bot_data["librarian"]
        self.store: NoteStore = self.librarian.store

    async def post(self, kind="channel_post", chat=CHANNEL, number=None, **parts) -> None:
        self.count += 1
        message = {
            "message_id": number or self.count, "date": 1790000000 + self.count,
            "chat": {"id": chat, "type": "channel", "title": "ML notes" if chat == CHANNEL else "Test <data>"}, **parts,
        }
        await self.app.process_update(Update.de_json({"update_id": 5000 + self.count, kind: message}, self.app.bot))

    async def file(self, content: bytes, name: str, **extra):
        key = f"file{self.count}"
        self.server.files[key] = content
        await self.post(document={"file_id": key, "file_unique_id": key, "file_name": name, "file_size": len(content), **extra})

    async def read_all(self) -> dict:
        for _ in range(100):
            if not await self.librarian.step():
                return self.store.counts({CHANNEL})
        raise AssertionError("the reader never finishes")


@pytest.fixture
def slides(tmp_path):
    return make_pdf(tmp_path / "lecture.pdf", LECTURE).read_bytes()


async def test_posts_become_topics_and_answers(setup, slides):
    await setup.file(slides, "lecture 9.pdf")
    await setup.post(text=LONG)
    await setup.post(text="ok, thanks!")
    await setup.post(text="p = 0.5")  # short, but the model keeps it
    await setup.post(text="Hello everyone, see you tomorrow in the big hall at half past ten, bring your laptops")
    assert await setup.read_all() == {"done": 3, "skipped": 2}
    assert setup.app.bot_data["llm"].labels.count("sift") == 1  # one request for all waiting messages
    assert not any(int(m["chat_id"]) == CHANNEL for m in setup.server.sent)  # the bot never writes in the channel

    overview = await setup.member.text("/notes")
    assert "I have read everything" in overview and "3 notes from 5 messages" in overview and "last message: " in overview
    assert "Transfer learning" not in overview  # short; the titles open with a button
    await setup.member.press(f"notes:{CHANNEL}")
    assert "Transfer learning (2)" in setup.server.edited[-1] and "Back" in setup.server.boards[-1]["inline_keyboard"][0][0]["text"]
    await setup.member.press("notes:")
    assert setup.server.edited[-1] == overview
    await setup.member.text("/ask what does fine-tuning change?")
    reply = setup.server.edited[-1]
    assert "It updates &lt;all&gt; weights." in reply and "https://t.me/c/1234567890/" in reply
    assert "sources" in setup.member.session.log.events[-1]["detail"]


async def test_only_members_read_the_notes(setup, slides):
    await setup.file(slides, "lecture.pdf")
    await setup.read_all()
    assert "I have no notes for you" in await setup.stranger.text("/notes")
    await setup.stranger.press(f"notes:{CHANNEL}")  # a button from somebody else shows nothing either
    assert "I have no notes for you" in setup.server.edited[-1]
    assert "I have no notes for you" in await setup.stranger.text("/ask what is fine-tuning?")
    assert "answer" not in setup.app.bot_data["llm"].labels
    assert "Write your question" in await setup.member.text("/ask")  # the stranger does not hold the seat


async def test_unlisted_channels_are_not_read(setup):
    setup.server.absent = {(-1009999999999, 7)}
    await setup.post(chat=-1009999999999, text=LONG)
    assert setup.store.counts({CHANNEL, -1009999999999}) == {}


async def test_answer_without_a_real_source_is_not_shown(setup, slides):
    await setup.file(slides, "lecture.pdf")
    await setup.read_all()
    for bad in ({"found": True, "answer": "Invented.", "excerpts": [99]}, {"found": False, "answer": "Missing.", "excerpts": [1]}):
        setup.app.bot_data["llm"].answers["answer"] = bad
        await setup.member.text("/ask what is fine-tuning?")
        assert "do not answer this" in setup.server.edited[-1] and "Invented" not in setup.server.edited[-1]


async def test_bad_files_do_not_stop_the_reader(setup, slides):
    await setup.file(b"%PDF broken", "broken.pdf")
    await setup.file(b"x", "film.mp4")
    await setup.file(b"x", "book.pdf", file_size=30_000_000)
    await setup.file(slides, "lecture.pdf")
    await setup.file(slides, "lecture copy.pdf")
    assert await setup.read_all() == {"failed": 2, "skipped": 2, "done": 1}
    assert "could not read: 2" in await setup.member.text("/notes")
    await setup.member.press(f"notes:{CHANNEL}")
    assert "looks damaged" in setup.server.edited[-1]


async def test_pictures_wait_for_a_model_that_can_see(setup, tmp_path):
    photo = [{"file_id": "p", "file_unique_id": "p", "width": 9, "height": 9}]
    setup.server.files["p"] = b"\xff\xd8jpeg"
    await setup.post(photo=photo, caption="Board")
    scan = make_pdf(tmp_path / "scan.pdf", [[], []], footer=False).read_bytes()
    await setup.file(scan, "scan.pdf")
    assert await setup.read_all() == {"picture": 2}
    assert "can't read yet: 2" in await setup.member.text("/notes")
    setup.app.bot_data["llm"].sees = True
    assert await setup.read_all() == {"done": 2}
    assert setup.app.bot_data["llm"].labels.count("read picture") == 3  # one photo and two scanned pages
    places = {f.place for f in setup.store.search("squared errors", {CHANNEL})}
    assert places == {"picture 1", "page 1", "page 2"}


async def test_edited_post_replaces_the_old_text(setup):
    await setup.post(text=LONG, number=50)
    await setup.read_all()
    await setup.post(kind="edited_channel_post", text=LONG, number=50)  # nothing changed
    assert setup.store.next_post(False) is None
    await setup.post(kind="edited_channel_post", text="The loss function measures how far the prediction is from the target.", number=50)
    await setup.read_all()
    assert [t.name for t in setup.store.topics({CHANNEL})] == ["Loss functions"]
    assert setup.store.search("fine-tuning knowledge", {CHANNEL}) == []


async def test_model_is_off_then_on_again(setup):
    llm = setup.app.bot_data["llm"]
    llm.ready = False
    await setup.post(text=LONG)
    assert await setup.read_all() == {"new": 1}
    llm.ready = True
    assert await setup.read_all() == {"done": 1}


async def test_notes_survive_a_restart(setup, tmp_path):
    await setup.post(text=LONG)
    await setup.read_all()
    again = NoteStore(tmp_path / "notes")
    assert again.search("learning rate", {CHANNEL})[0].post.message_id == 1
    again.close()


def test_long_text_is_split_between_sentences():
    pieces = split("Heading\n" + "A sentence about gradients. " * 120)
    assert len(pieces) > 3 and all(p.startswith("Heading") and len(p) < 1500 for p in pieces)
    assert all(p.rstrip().endswith(".") for p in pieces)


async def test_older_posts_come_from_an_export(setup, slides, tmp_path):
    folder = tmp_path / "export"
    (folder / "files").mkdir(parents=True)
    (folder / "files" / "l1.pdf").write_bytes(slides)
    (tmp_path / "secret.txt").write_text("outside of the export")
    base = {"type": "message", "date_unixtime": "1780000000", "text": ""}
    messages = [
        {"id": 1, "type": "service", "action": "create_channel"},
        {**base, "id": 2, "file": "files/l1.pdf", "file_name": "Lecture 1.pdf"},
        {**base, "id": 3, "text": ["Remember: ", {"type": "bold", "text": LONG}]},
        {**base, "id": -999999990, "date_unixtime": "1700000000", "text": "Before the upgrade to a supergroup: " + LONG},
        {**base, "id": 4, "text": "ok thanks"},
        {**base, "id": 7, "text": ""},
        {**base, "id": 5, "file": "(File not included. Change data exporting settings to download.)", "file_name": "big.pdf"},
        {**base, "id": 6, "file": "../secret.txt", "file_name": "secret.txt"},
    ]
    export = {"name": "ML notes", "type": "private_channel", "id": 1234567890, "messages": messages}
    (folder / "result.json").write_text(json.dumps(export), encoding="utf-8")
    first = import_export(folder, setup.store, frozenset({CHANNEL}))
    assert first == {"added": 4, "nothing to read": 1, "file not in the export": 2}
    assert import_export(folder, setup.store, frozenset({CHANNEL}))["already there"] == 4
    assert await setup.read_all() == {"done": 3, "skipped": 1}
    links = {f.post.message_id: f.post.link for f in setup.store.search("learning rate", {CHANNEL})}
    assert links[-999999990] == "" and links[3].endswith("/3")
    assert setup.store.topics({CHANNEL})[0].is_new is False  # old posts are not news
    with pytest.raises(SystemExit):
        import_export(folder, setup.store, frozenset({-5}))


GROUP = -5000000001


async def test_import_into_a_small_group(setup, tmp_path):
    """There the export counts messages differently from the bot, so equal numbers mean nothing."""
    setup.store.watch(GROUP, "Small")
    await setup.post(chat=GROUP, kind="message", text="The bot saw this itself.", number=5)
    seen = int(1790000000 + setup.count)
    old, same = {"id": 5, "date_unixtime": str(seen - 900), "text": "Older."}, {"id": 9, "date_unixtime": str(seen), "text": "The bot saw this itself."}
    messages = [{"type": "message", **m} for m in (old, same)]
    (tmp_path / "result.json").write_text(json.dumps({"id": -GROUP, "type": "private_group", "messages": messages}), encoding="utf-8")
    assert import_export(tmp_path, setup.store, {GROUP}) == {"added": 1, "already there": 1}
    assert import_export(tmp_path, setup.store, {GROUP}) == {"already there": 2}
    assert [(p.caption, p.can_copy) for p in setup.store._posts("chat_id = ? ORDER BY date", GROUP)] == [("Older.", False), ("The bot saw this itself.", True)]


async def move_bot(setup, person: int, role: str, chat: int = GROUP):
    setup.count += 1
    robot = {"id": 1, "is_bot": True, "first_name": "bot"}
    rights = [
        "can_be_edited", "is_anonymous", "can_manage_chat", "can_delete_messages", "can_manage_video_chats", "can_restrict_members",
        "can_promote_members", "can_change_info", "can_invite_users", "can_post_stories", "can_edit_stories", "can_delete_stories",
    ]
    details = dict.fromkeys(rights, False) if role == "administrator" else {}
    change = {
        "chat": {"id": chat, "type": "group", "title": "Test <data>"}, "date": 1790000000,
        "from": {"id": person, "is_bot": False, "first_name": "Test"},
        "old_chat_member": {"status": "left", "user": robot}, "new_chat_member": {"status": role, "user": robot, **details},
    }
    await setup.app.process_update(Update.de_json({"update_id": 9000 + setup.count, "my_chat_member": change}, setup.app.bot))


async def test_group_of_the_owner_is_collected_at_once(setup):
    await move_bot(setup, 7, "member")
    assert int(setup.server.sent[-1]["chat_id"]) == 7 and "Test &lt;data&gt;" in setup.server.sent[-1]["text"]
    await setup.post(chat=GROUP, kind="message", text=LONG)
    await setup.read_all()
    assert setup.store.counts({GROUP}) == {"done": 1}
    assert "1 notes from 1 messages" in await setup.member.text("/notes")
    await move_bot(setup, 7, "administrator")  # a new role is not a new group
    assert "collect notes" not in setup.server.sent[-1]["text"]
    await move_bot(setup, 7, "left")
    await setup.post(chat=GROUP, kind="message", text=LONG)
    assert setup.store.counts({GROUP}) == {"done": 1}


async def test_group_of_a_stranger_is_not_collected(setup):
    setup.server.absent = {(GROUP, 7)}
    await move_bot(setup, 8, "member")
    await setup.post(chat=GROUP, kind="message", text=LONG)
    assert setup.store.counts({GROUP}) == {} and setup.server.sent == []


async def test_notes_move_when_a_group_becomes_a_supergroup(setup):
    await move_bot(setup, 7, "member")
    await setup.post(chat=GROUP, kind="message", number=5, text=LONG)
    await setup.read_all()
    new = -1005555555555
    await setup.post(chat=GROUP, kind="message", migrate_to_chat_id=new)
    await setup.post(chat=new, kind="message", number=5, text="The loss function measures how far the prediction is from the target.")
    await setup.read_all()
    assert setup.store.counts({new}) == {"done": 2} and setup.store.counts({GROUP}) == {}
    assert {x.name for x in setup.store.topics({new})} == {"Transfer learning", "Loss functions"}


async def test_short_answer_is_found_through_its_question(setup):
    await setup.post(text="What dropout rate did the teacher recommend?")
    await setup.post(text="0.5")
    await setup.post(text=LONG, date=1790009000)  # hours later, another conversation
    await setup.read_all()
    found = setup.store.search("dropout teacher", {CHANNEL})
    assert [f.text for f in found][:2] == ["What dropout rate did the teacher recommend?", "0.5"]
    assert found[1].score  # "0.5" is found itself, because it is stored with the question before it


async def test_question_is_kept_when_its_answer_is(setup):
    await setup.post(text="Hi all, thanks! When is the test?", number=60)  # the fake model calls this chatter
    asked = {"message_id": 60, "date": 1790000000, "chat": {"id": CHANNEL, "type": "channel"}}
    await setup.post(text="14 November, room 305", reply_to_message=asked)
    assert await setup.read_all() == {"done": 2}
    assert setup.store.search("when is the test", {CHANNEL})[0].post.message_id == 60


async def test_message_the_model_forgets_is_kept(setup):
    llm, usual = setup.app.bot_data["llm"], setup.app.bot_data["llm"].generate_json

    async def forgets(messages, schema, *args, **more):
        return {"messages": [{"id": 1, "role": "chatter"}]} if "sift" in args else await usual(messages, schema, *args, **more)

    llm.generate_json = forgets
    await setup.post(text="hello")
    await setup.post(text="Softmax turns scores into probabilities.")
    assert await setup.read_all() == {"skipped": 1, "done": 1}


async def test_picture_without_course_content_is_skipped(setup):
    setup.app.bot_data["llm"].sees = True
    setup.server.files["p"] = b"\xff\xd8jpeg"
    await setup.post(photo=[{"file_id": "p", "file_unique_id": "p", "width": 9, "height": 9}], caption="our selfie")
    assert await setup.read_all() == {"skipped": 1}


async def picture(setup, text: str = "", **more):
    """A photo; the fake model reads the same sentence from each one."""
    setup.app.bot_data["llm"].sees = True
    key = f"photo{setup.count}"
    setup.server.files[key] = b"\xff\xd8" + key.encode()
    await setup.post(photo=[{"file_id": key, "file_unique_id": key, "width": 9, "height": 9}], **({"caption": text} if text else {}), **more)


async def test_same_picture_below_two_titles(setup):
    """It belongs to both, but is read only once. A second copy below the same title is skipped."""
    llm = setup.app.bot_data["llm"]
    llm.sees = True
    setup.server.files["page"] = b"\xff\xd8page"

    async def page(caption: str = ""):
        more = {"caption": caption} if caption else {}
        await setup.post(photo=[{"file_id": "page", "file_unique_id": "page", "width": 9, "height": 9}], **more)

    await setup.post(text="1) Reference frames")
    await page("Page 5")
    await page()
    await setup.post(text="2) Loss functions")
    await page()
    await page("The exam uses this one")
    assert await setup.read_all() == {"done": 5, "skipped": 1}
    chapters = {s.title: [p.message_id for p in s.posts] for s in setup.store.sections(CHANNEL)}
    assert chapters == {"1) Reference frames": [1, 2], "2) Loss functions": [4, 5, 6]}
    texts = {n: [t for (t,) in setup.store._db.execute("SELECT text FROM chunks JOIN posts ON posts.id = post_id WHERE message_id = ?", (n,))] for n in (2, 5, 6)}
    read = "Handwritten: the loss is the mean of squared errors."
    assert texts == {2: ["Page 5", read], 5: [read], 6: ["The exam uses this one", read]}


async def test_unreadable_picture_does_not_block_the_others(setup):
    llm = setup.app.bot_data["llm"]
    full_page = " ".join(f"word{i}" for i in range(500))
    replies = [AnswerCutOff("E = mv " + "* (1 - (d^2 / L^2)) = - (h^2 / 8m) [unclear] " * 60), "[unclear] a [unclear]", AnswerCutOff(full_page), "The loss is small."]

    async def look(*args, **more):
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    llm.generate = look
    for _ in range(4):
        await picture(setup)
    assert await setup.read_all() == {"done": 4}
    assert not setup.store.search("unclear", {CHANNEL})
    found = setup.store.search("charged sphere", {CHANNEL})
    assert [f.post.described for f in found if f.score] == [1, 1] and "only a description" in found[0].text
    assert setup.store.search("word499", {CHANNEL})  # a full page that was cut off is still used


async def test_unreadable_picture_is_linked_to_its_chapter(setup):
    llm = setup.app.bot_data["llm"]
    replies = ["The field of a sphere.", "[unclear] a [unclear]", "The field of a cylinder.", "[unclear]"]
    llm.generate = lambda *args, **more: asyncio.sleep(0, replies.pop(0))
    seen = []
    usual = llm.generate_json

    async def watch(messages, schema, *args, **more):
        if args[-1] == "describe":
            seen.append(messages[1]["content"][1]["text"])
        return await usual(messages, schema, *args, **more)

    llm.generate_json = watch
    await setup.post(text="1) Gauss law")
    for text in ("", "", "", "Post about nothing"):
        await picture(setup, text)
    assert await setup.read_all() == {"done": 5}  # a photo with a caption is never thrown away
    assert "CHAPTER: 1) Gauss law" in seen[0]
    assert "POST ABOVE: 1) Gauss law\nThe field of a sphere." in seen[0] and "POST BELOW: The field of a cylinder." in seen[0]
    assert {t.name: t.posts for t in setup.store.topics({CHANNEL})} == {"1) Gauss law": 5}


async def test_endless_answers_do_not_block_the_posts(setup):
    llm = setup.app.bot_data["llm"]
    usual = llm.generate_json

    async def endless(messages, schema, *args, **more):
        if args[-1] in {"sift", "topics"}:
            raise AnswerCutOff("")
        return await usual(messages, schema, *args, **more)

    llm.generate_json = endless
    await setup.post(text=LONG)
    assert await setup.read_all() == {"done": 1}


async def test_title_belongs_to_the_pictures_below_it(setup):
    await setup.post(text="1) Reference frames")
    await picture(setup)
    await picture(setup)
    await setup.post(text="1) Harmonic oscillator")
    await picture(setup)
    assert await setup.read_all() == {"done": 5}
    assert {(t.name, t.posts) for t in setup.store.topics({CHANNEL})} == {("1) Reference frames", 3), ("1) Harmonic oscillator", 2)}
    found = setup.store.search("reference frames", {CHANNEL}, hits=3)
    assert [(f.section, f.place) for f in found] == [("1) Reference frames", p) for p in ("", "picture 1", "picture 2")]


def chapters(setup, chat=CHANNEL):
    return [(s.title, len(s.posts)) for s in setup.store.sections(chat)]


async def test_a_pause_does_not_end_a_chapter(setup):
    await setup.post(text="1) Entropy")
    await picture(setup)
    await picture(setup, date=1790500000)  # days later
    await setup.read_all()
    assert chapters(setup) == [("1) Entropy", 3)]


async def test_title_that_is_sent_last(setup):
    await picture(setup)
    await picture(setup)
    await setup.post(text="1) Entropy")
    await setup.read_all()
    assert chapters(setup) == [("1) Entropy", 2), ("1) Entropy", 1)]
    await picture(setup)  # now the title has a picture below it
    await setup.read_all()
    assert chapters(setup) == [("", 2), ("1) Entropy", 2)]


async def test_forum_topics_are_separate_books(setup):
    created = {"message_id": 500, "date": 1790000000, "chat": {"id": GROUP, "type": "supergroup"}, "forum_topic_created": {"name": "Physics", "icon_color": 1}}
    inside = {"chat": GROUP, "kind": "message", "is_topic_message": True}
    await move_bot(setup, 7, "member")
    await setup.post(**inside, message_thread_id=500, text="Fine-tuning changes the weights.")  # the name is not known yet
    await setup.post(**inside, message_thread_id=600, text="The loss is an average.")
    await setup.post(**inside, message_thread_id=500, reply_to_message=created, text="It needs a small learning rate.")
    await setup.read_all()
    assert chapters(setup, GROUP) == [("Physics", 2), ("", 1)]


async def test_reply_is_read_with_the_message_it_answers(setup):
    question = await setup.post(text="Which optimizer should we use for the project?", number=70)
    for i in range(40):
        await setup.post(text=f"Lecture {i} covers convolution number {i} and nothing else, please read the chapter before the class starts.")
    asked = {"message_id": 70, "date": 1790000000, "chat": {"id": CHANNEL, "type": "channel"}}
    await setup.post(text="AdamW", reply_to_message=asked)
    await setup.read_all()
    texts = [f.text for f in setup.store.search("AdamW", {CHANNEL}, hits=1)]
    assert question is None and "Which optimizer should we use for the project?" in texts and "AdamW" in texts


class FakeEmbedder:
    """Two meanings: about light, and everything else."""

    model, on = "fake", True

    async def is_ready(self):
        return self.on

    async def _vectors(self, texts):
        return np.array([[1, 0] if "light" in t or "լույս" in t else [0, 1] for t in texts], dtype=np.float32)

    async def passages(self, texts):
        return await self._vectors(texts)

    async def questions(self, texts):
        return list(await self._vectors(texts)) if self.on else []

    async def close(self):
        pass


async def test_search_by_meaning(setup):
    setup.librarian.embedder = embedder = FakeEmbedder()
    await setup.post(text="Photons of light are absorbed by the leaf.", number=80)
    await setup.post(text=LONG)
    await setup.read_all()
    ask = lambda: setup.librarian.answer("ինչու է լույսը պետք", {CHANNEL})
    setup.app.bot_data["llm"].answers["answer"] = {"found": True, "answer": "Պատասխան", "excerpts": [1]}
    assert (await ask()).sources[0].post.message_id == 80  # no word is the same
    rows = lambda: setup.store._db.execute("SELECT COUNT(*) FROM vectors").fetchone()[0]
    assert rows() == 2
    await setup.post(kind="edited_channel_post", text="Sound is absorbed by the wall.", number=80)
    await setup.read_all()
    assert rows() == 2  # the vector of the old text is gone
    embedder.on = False
    assert (await setup.librarian.answer("what is fine-tuning?", {CHANNEL})).text  # words still work


async def test_every_good_place_reaches_the_prompt(setup):
    """A long chapter around the first hit must not push the others out."""
    for i in range(6):
        await setup.post(text=f"1) Chapter {i}")
        for j in range(12):
            extra = " entropy" if j == 6 else ""
            await setup.post(text=f"Part {j} of chapter {i} explains something else in many words. " * 8 + extra)
    await setup.read_all()
    found = setup.store.search("entropy", {CHANNEL})
    assert len({f.section for f in found if "entropy" in f.text}) == 6
    assert sum(len(f.text) for f in found) <= 12000 and len(found) > 6


async def test_question_about_the_contents(setup):
    await setup.post(text=LONG)
    await setup.read_all()
    setup.app.bot_data["llm"].answers["answer"] = {"found": True, "answer": "One topic: transfer learning.", "excerpts": [0]}
    await setup.member.text("what is in my notes?")
    assert "One topic" in setup.server.edited[-1] and "/notes" in setup.server.edited[-1]
    assert "1 topics in all" in setup.app.bot_data["llm"].prompt


async def test_plain_question_and_its_originals(setup, tmp_path):
    await setup.post(text="1) Reference frames")
    await picture(setup)
    await setup.read_all()
    setup.app.bot_data["llm"].answers["answer"] = {"found": True, "answer": "Mean of squares.", "excerpts": [2]}
    await setup.member.text("what is the loss?")  # no command
    assert "Mean of squares." in setup.server.edited[-1] and "1) Reference frames: " in setup.server.edited[-1]
    button = setup.server.boards[-1]["inline_keyboard"][0][0]
    before = len(setup.server.sent)
    await setup.member.press(button["callback_data"])
    line, copy = setup.server.sent[before:]  # one line, then the title and its picture as they were sent, without labels
    assert "Sources" in line["text"]
    assert copy["kind"] == "copyMessages" and copy["copied"] == [1, 2] and "caption" not in copy
    assert "original" in button["text"].lower()
    setup.server.members = set()  # the person left the chat
    assert "not in that chat any more" in await setup.member.press(button["callback_data"])
    assert [m["kind"] for m in setup.server.sent[before + 2 :]] == ["sendMessage"]


async def test_questions_wait_in_line(setup):
    """Two are answered at a time, the others see their place and are answered in order."""
    setup.server.members = {7, 8, 9, 10}
    await setup.post(text=LONG)
    await setup.read_all()
    gate, order = asyncio.Semaphore(0), []

    async def slow(question, chats, language):
        order.append(question)
        await gate.acquire()
        return Answer(f"Answer to {question}", [])

    setup.librarian.answer = slow
    people = [Chat(setup.app, setup.server, n) for n in (7, 8, 9, 10)]
    for person in people:
        person.patience = 5  # these answers come only when the gate opens
    shown = [await person.text(f"question {n}") for n, person in enumerate(people)]
    assert ["number" in text for text in shown] == [False, False, True, True]
    assert "number 1 in line" in shown[2] and "number 2 in line" in shown[3] and order == ["question 0", "question 1"]
    for n in range(3):
        await people[3].text(f"more {n}")
    assert "already have 3 questions" in setup.server.sent[-1]["text"]
    assert not setup.app.bot_data.get("seats")  # questions take no seat of the lesson plans
    gate.release()
    await asyncio.sleep(0.5)
    news = " ".join(setup.server.edited)
    assert "Answer to question" in news and all(f"number {n} in line" in news for n in (1, 2, 3)) and "number 4" not in news
    for _ in range(9):
        gate.release()
    await asyncio.sleep(0.5)
    assert order == ["question 0", "question 1", "question 2", "question 3", "more 0", "more 1"]
    line = setup.app.bot_data["line"]
    assert line.free == line.places and not line.waiting


async def test_question_works_when_all_seats_are_taken(setup, slides):
    setup.server.members = {7, 8}
    await setup.post(text=LONG)
    await setup.read_all()
    await setup.stranger.upload(slides, "slides.pdf")  # the only seat of this test
    assert "try again" in await setup.member.text("/plan")
    await setup.member.text("what does fine-tuning change?")
    assert "It updates" in setup.server.edited[-1]


async def test_question_works_when_the_search_words_fail(setup):
    """Sometimes the model repeats one word until the limit. The question alone still finds the place."""
    await setup.post(text=LONG)
    await setup.read_all()
    llm = setup.app.bot_data["llm"]
    real = llm.generate_json

    async def looping(messages, schema, temperature=0.3, max_tokens=1000, label=""):
        if label == "search words":
            raise AnswerCutOff("radius radius radius")
        return await real(messages, schema, temperature, max_tokens, label)

    llm.generate_json = looping
    await setup.member.text("what does fine-tuning change?")
    assert "It updates" in setup.server.edited[-1]


async def test_failed_question_frees_the_line(setup):
    await setup.post(text=LONG)
    await setup.read_all()

    async def broken(question, chats, language):
        raise LLMError("The local model took too long to answer.")

    setup.librarian.answer = broken
    for _ in range(4):
        await setup.member.text("what is it?")
        assert "does not answer right now" in setup.server.edited[-1]
    assert setup.app.bot_data["line"].free == setup.app.bot_data["line"].places


async def test_originals_of_a_page_and_a_message(setup, slides):
    await setup.file(slides, "lecture.pdf")
    await setup.post(text="The exam is on <Monday>.", number=90)
    await setup.read_all()
    page = next(f for f in setup.store.search("fine-tuning", {CHANNEL}) if f.page)
    message = setup.store._post("message_id = 90")
    before = len(setup.server.sent)
    await setup.member.press(f"src:{page.post.id}.{page.page},{message.id}.0")
    _, file, photo, text = setup.server.sent[before:]  # the line, the file, then the page the answer uses
    assert file["copied"] == [1] and photo["kind"] == "sendPhoto" and text["copied"] == [90]
    assert not photo.get("caption")
    assert "I can't show these posts" in await setup.stranger.press(f"src:{message.id}")  # not a member of the chat


async def album(setup) -> str:
    """A title with three pictures below it. Returns the button data for all of them."""
    await setup.post(text="1) Reference frames")
    for _ in range(3):
        await picture(setup)
    await setup.read_all()
    return "src:" + ",".join(str(p.id) for p in setup.store._posts("kind = 'picture' ORDER BY id DESC"))  # best first, not in order


@pytest.mark.parametrize("problem", ["forbidden", "deleted", "imported"])
async def test_saved_files_replace_what_cannot_be_copied(setup, problem):
    data = await album(setup)
    setup.server.no_copies = problem == "forbidden"
    setup.server.deleted = {3} if problem == "deleted" else set()
    if problem == "imported":
        setup.store._db.execute("UPDATE posts SET message_id = message_id - 1000000000")
    before = len(setup.server.sent)
    await setup.member.press(data)
    line, *sent = setup.server.sent[before:]
    assert "Sources" in line["text"]
    if problem == "deleted":  # the incomplete copy is taken back first
        assert [m["kind"] for m in sent[:2]] == ["copyMessages", "deleteMessages"]
        assert json.loads(sent[1]["message_ids"]) == [1, 2, 4]
        sent = sent[2:]
    title, pictures = sent
    assert title["text"] == "1) Reference frames" and pictures["kind"] == "sendMediaGroup"
    assert len(pictures["media"]) == 3 and not any(m.get("caption") for m in pictures["media"])


async def test_lost_connection_while_showing_the_originals(setup):
    data = await album(setup)
    before = len(setup.server.sent)
    setup.server.broken = {"answerCallbackQuery": TimedOut()}  # what happened on 30 December: nothing depends on it
    await setup.member.press(data)
    assert [m["kind"] for m in setup.server.sent[before:]] == ["sendMessage", "copyMessages"]
    setup.server.broken = {"copyMessages": TimedOut()}
    assert "Telegram did not answer in time" in await setup.member.press(data)
    setup.server.broken = {"getChatMember": TimedOut()}  # not the same as "you are not in this chat"
    assert "Telegram did not answer in time" in await setup.member.press(data)
    assert "did not answer in time" in await setup.member.text("/status")


def test_as_many_sources_as_a_button_can_hold():
    found = [SimpleNamespace(post=SimpleNamespace(id=1000 + n), page=n % 2) for n in range(40)]
    data = bot.originals_data(found + found)
    assert data.startswith("src:1000,1001.1,1002,") and 55 < len(data) <= 64 and len(data.split(",")) == 10


async def test_two_people_share_what_is_collected(setup, monkeypatch):
    """F and S each use three chats, two are the same: four chats are stored, each once."""
    first, second, common = [-100201], [-100202], [-100203, -100204]
    settings = replace(setup.app.bot_data["settings"], notes_from_everyone=True, notes_owners=frozenset(), notes_chats=frozenset())
    setup.app.bot_data["settings"] = settings
    setup.server.members = {7, 8}
    setup.server.absent = {(-100201, 8), (-100202, 7)}
    for person, chats in ((7, first + common), (8, second)):
        for chat in chats:
            await move_bot(setup, person, "member", chat)
            await setup.post(chat=chat, kind="message", text=f"Fine-tuning is used in chat {chat}.")
    await setup.read_all()
    everything = {*first, *second, *common}
    assert setup.store.watched() == everything and setup.store.counts(everything) == {"done": 4}
    context = SimpleNamespace(bot_data=setup.app.bot_data, bot=setup.app.bot)
    assert set(await bot.shared_chats(context, 7)) == {*first, *common}
    assert set(await bot.shared_chats(context, 8)) == {*second, *common}
    read = len(setup.app.bot_data["llm"].labels)
    setup.server.absent.remove((-100201, 8))  # S joins the chat of F: nothing is read again
    assert set(await bot.shared_chats(context, 8)) == everything
    assert (await setup.stranger.text("/notes")).count("1 notes from") == 4
    assert len(setup.app.bot_data["llm"].labels) == read
    setup.server.absent.add((-100203, 8))  # S leaves a chat: its notes are closed at once
    assert (await setup.stranger.text("/notes")).count("1 notes from") == 3
    assert (await setup.member.text("/notes")).count("1 notes from") == 3


async def test_chats_are_switched_for_one_person(setup):
    setup.server.members = {7, 8}
    await setup.post(text=LONG)
    await setup.read_all()
    assert "messages: 1" in await setup.member.text("/chats") and "Transfer learning" in await setup.member.text("/chats")
    await setup.member.press(f"chat:{CHANNEL}")
    assert "⬜" in setup.server.edited[-1] and "⬜" in setup.server.boards[-1]["inline_keyboard"][0][0]["text"]
    assert "switched off" in await setup.member.text("/ask what is fine-tuning?")
    assert "switched off" in await setup.member.text("/notes") and "switched off" not in await setup.stranger.text("/notes")  # another member still has it
    await setup.post(text="Freezing the backbone saves time.")
    await setup.read_all()
    await setup.member.press(f"chat:{CHANNEL}")
    assert "✅" in setup.server.edited[-1] and "messages: 2" in setup.server.edited[-1]  # nothing was missed


async def test_nobody_switches_a_chat_they_are_not_in(setup):
    await setup.stranger.press(f"chat:{CHANNEL}")
    assert setup.store.hidden(8) == set() and "no chats with notes" in setup.server.edited[-1]


async def test_chat_where_a_classmate_added_the_bot(setup):
    await move_bot(setup, 8, "member")  # the owner, person 7, is in this group too
    assert "where you are too" in setup.server.sent[-1]["text"] and int(setup.server.sent[-1]["chat_id"]) == 7
    await setup.post(chat=GROUP, kind="message", text=LONG)
    assert setup.store.counts({GROUP}) == {"new": 1}


async def test_owner_joins_a_chat_later(setup):
    setup.server.absent = {(GROUP, 7)}
    await move_bot(setup, 8, "member")
    await setup.post(chat=GROUP, kind="message", text=LONG)
    setup.server.absent = set()
    setup.app.bot_data["checked"][GROUP] -= 700
    await setup.post(chat=GROUP, kind="message", text=LONG)
    assert setup.store.counts({GROUP}) == {"new": 1}


def test_words_split_at_the_end_of_a_line_are_joined():
    assert join_words("под системой пони-\nмают систему\n- item\nx = 5 -\n3") == "под системой понимают систему\n- item\nx = 5 -\n3"
