"""The whole chat, with a fake Telegram server: real handlers, real states, no network."""

import asyncio
import json
from email import message_from_bytes, policy

import pytest
from telegram import Update
from telegram.ext import Application
from telegram.request import BaseRequest

import bot
import tools.email as mail
import tools.run_log as run_log
from agents import orchestrator
from agents.state import State
from config import load_settings
from helpers import LECTURE, FakeLLM, make_pdf
from tools.web_search import Resource

CHAT = {"id": 7, "type": "private"}


class FakeTelegram(BaseRequest):
    """Records every message the bot sends and serves one uploaded file."""

    def __init__(self):
        self.sent: list[dict] = []
        self.edited: list[str] = []
        self.members: set[int] = set()  # people in the chats with notes
        self.absent: set[tuple[int, int]] = set()  # (chat, person) for a single chat
        self.boards: list[dict] = []  # edited messages with their buttons
        self.file = b""
        self.files: dict[str, bytes] = {}  # file ID -> content, when a test needs several
        self.deleted: set[int] = set()  # messages that are gone from their chat
        self.no_copies = False  # a chat that forbids copying
        self.broken: dict[str, Exception] = {}  # method -> the error of its next call

    read_timeout = 5

    async def initialize(self):
        pass

    async def shutdown(self):
        pass

    async def do_request(self, url, method, request_data=None, **_):
        name = url.rsplit("/", 1)[-1]
        if "/file/" in url:
            return 200, self.files.get(name, self.file)
        data = request_data.json_parameters if request_data else {}
        if name in self.broken:
            raise self.broken.pop(name)
        result = True
        if name == "getMe":
            result = {"id": 1, "is_bot": True, "first_name": "bot", "username": "bot"}
        elif name == "getFile":
            result = {"file_id": "f", "file_unique_id": "f", "file_path": f"docs/{data['file_id']}"}
        elif name in {"sendMessage", "sendDocument", "sendPhoto", "editMessageText", "editMessageReplyMarkup"}:
            if name in {"sendMessage", "sendDocument", "sendPhoto"}:
                self.sent.append({"kind": name, **data})
            if name == "editMessageText":
                self.edited.append(data["text"])
                self.boards.append(json.loads(data.get("reply_markup", "{}")))
            result = {"message_id": len(self.sent), "date": 0, "chat": CHAT, "text": data.get("text", "")}
        elif name == "copyMessages":
            numbers = json.loads(data["message_ids"])
            assert numbers == sorted(set(numbers)) and int(data["from_chat_id"]) < 0
            if self.no_copies:
                return 400, json.dumps({"ok": False, "error_code": 400, "description": "Message can't be copied"}).encode()
            left = [n for n in numbers if n not in self.deleted]
            self.sent.append({"kind": name, **data, "copied": left})
            result = [{"message_id": n} for n in left]
        elif name == "sendMediaGroup":
            media = json.loads(data["media"])
            assert 2 <= len(media) <= 10
            self.sent.append({"kind": name, **data, "media": media})
            result = [{"message_id": len(self.sent), "date": 0, "chat": CHAT}]
        elif name == "sendPoll":
            poll = f"poll{len(self.sent)}"
            self.sent.append({"kind": name, **data, "poll_id": poll})
            options = [{"text": o["text"], "voter_count": 0, "persistent_id": str(n)} for n, o in enumerate(json.loads(data["options"]))]
            details = dict.fromkeys(("is_closed", "is_anonymous", "allows_multiple_answers", "allows_revoting", "members_only"), False)
            result = {"message_id": len(self.sent), "date": 0, "chat": CHAT, "poll": {
                "id": poll, "question": data["question"], "options": options, "total_voter_count": 0, "type": "quiz", **details,
            }}
        elif name == "deleteMessages":
            self.sent.append({"kind": name, **data})
        elif name == "getChatMember":
            person = int(data["user_id"])
            here = person in self.members and (int(data["chat_id"]), person) not in self.absent
            status = "member" if here else "left"
            result = {"status": status, "user": {"id": person, "is_bot": False, "first_name": "Test"}}
        elif name == "answerCallbackQuery" and data.get("text"):
            self.sent.append({"kind": name, **data})  # the pop-up over a button
        return 200, json.dumps({"ok": True, "result": result}).encode()


class Chat:
    patience = 500  # how often to look whether a question is answered

    def __init__(self, app: Application, server: FakeTelegram, person: int = 7):
        self.app, self.server, self.count, self.person = app, server, 0, person
        self.user = {"id": person, "is_bot": False, "first_name": "Test"}
        self.chat = {"id": person, "type": "private"}

    @property
    def session(self):
        return self.app.bot_data["sessions"][self.person]

    async def _send(self, **update) -> str:
        """Deliver one update, wait for the background work, return the bot's new texts."""
        self.count += 1
        before = len(self.server.sent)
        await self.app.process_update(Update.de_json({"update_id": self.count, **update}, self.app.bot))
        for _ in range(200):
            await asyncio.sleep(0.01)
            if self.person not in self.app.bot_data.get("sessions", {}) or self.session.state is not State.RUNNING:
                break
        await asyncio.sleep(0.05)
        for _ in range(self.patience):  # a question about notes is answered in the background
            quiz = self.app.bot_data["quiz"] and self.app.bot_data["quiz"].quizzes.get(self.person)
            if not self.app.bot_data["line"].is_busy and not (quiz and (quiz.waiting or quiz.helping)):
                break
            await asyncio.sleep(0.01)
        return "\n".join(m.get("text", "") for m in self.server.sent[before:])

    def _message(self, **parts) -> dict:
        return {"message": {"message_id": 1000 + self.count, "date": 0, "chat": self.chat, "from": self.user, **parts}}

    async def text(self, text: str, reply_to: int = 0) -> str:
        parts = {"text": text}
        if reply_to:
            parts["reply_to_message"] = {"message_id": reply_to, "date": 0, "chat": self.chat}
        if text.startswith("/"):
            parts["entities"] = [{"type": "bot_command", "offset": 0, "length": len(text.split()[0])}]
        return await self._send(**self._message(**parts))

    async def upload(self, content: bytes, name: str) -> str:
        self.server.file = content
        document = {"file_id": "f", "file_unique_id": "f", "file_name": name, "file_size": len(content)}
        return await self._send(**self._message(document=document))

    async def press(self, action: str, version: int | None = None) -> str:
        data = action if ":" in action else f"{action}:{version or self.session.version}"
        message = {"message_id": 1, "date": 0, "chat": self.chat, "text": "x"}
        return await self._send(
            callback_query={"id": "1", "from": self.user, "chat_instance": "1", "data": data, "message": message}
        )


@pytest.fixture
async def chat(tmp_path, monkeypatch):
    for name, value in {"TELEGRAM_BOT_TOKEN": "1:TEST", "ALLOWED_TELEGRAM_IDS": "7", "NOTES_CHAT_IDS": "", "NOTES_OWNER_IDS": "", "EMAIL_DRY_RUN": "true", "EMBED_BASE_URL": ""}.items():
        monkeypatch.setenv(name, value)
    for module in (bot, mail, run_log):
        monkeypatch.setattr(module, "DATA_DIR", tmp_path)

    async def found(queries):
        return [Resource(f"Page {i}", f"https://a.org/{i}", "snippet") for i in range(1, 5)]

    monkeypatch.setattr(orchestrator.web_search, "find_resources", found)
    server = FakeTelegram()
    app = bot.build_app(load_settings(), FakeLLM(), server)
    await app.initialize()
    yield Chat(app, server)
    await app.shutdown()


@pytest.fixture
def slides(tmp_path):
    return make_pdf(tmp_path / "lecture.pdf", LECTURE).read_bytes()


def outbox(tmp_path):
    folder = tmp_path / "outbox"
    return sorted(folder.iterdir()) if folder.exists() else []


async def test_guided_flow_from_upload_to_email(chat, slides, tmp_path):
    assert "Choose your language" in await chat.text("/start")
    assert "Send me your slides" in await chat.press("lang:en")
    assert "3 slides (4 pages)" in await chat.upload(slides, "lecture.pdf")
    assert "How long" in await chat.text("/plan")
    assert "one number" in await chat.text("soon")
    assert "audience" in await chat.text("45 minutes")
    assert "language" in await chat.text("3rd-year students")
    assert "email" in await chat.press("answer:language:en")
    preview = await chat.text("anna@example.com")
    assert "Timed plan" in preview and "Email preview" in preview and "anna@example.com" in preview
    assert chat.session.state is State.PREVIEW and outbox(tmp_path) == []

    assert "approve the preview first" in await chat.text("/send")
    assert outbox(tmp_path) == []
    assert "Approved" in await chat.press("approve")
    assert outbox(tmp_path) == []  # approval alone sends nothing
    assert "not sent" in await chat.text("/send")
    assert chat.session.state is State.SENT

    message = message_from_bytes(outbox(tmp_path)[0].read_bytes(), policy=policy.default)
    assert message["To"] == "anna@example.com"
    names = [a.get_filename() for a in message.iter_attachments()]
    assert names == ["lesson-plan-transfer-learning-basics.pdf", "lesson-plan-transfer-learning-basics.md"]
    assert "already sent" in await chat.text("/send")
    assert len(outbox(tmp_path)) == 1


async def test_one_line_plan_and_missing_email(chat, slides, tmp_path):
    await chat.upload(slides, "lecture.pdf")
    assert "Which email" in await chat.text("/plan 45 | students | English")
    assert "no address yet" in await chat.press("answer:email:later")
    assert "no email address yet" in await chat.press("approve")
    assert "does not look like" in await chat.text("not-an-address")
    assert "a@b.com" in await chat.text("a@b.com")
    assert chat.session.state is State.PREVIEW  # a new address needs a new approval
    await chat.press("approve")
    await chat.press("send")
    assert len(outbox(tmp_path)) == 1


async def test_a_change_cancels_the_approval(chat, slides, tmp_path):
    await chat.upload(slides, "lecture.pdf")
    await chat.text("/plan 45 | students | English | a@b.com")
    old = chat.session.version
    await chat.press("approve")
    assert "What should I change" in await chat.press("change")
    await chat.text("more time for the exercise")
    assert chat.session.state is State.PREVIEW
    assert "out of date" in await chat.press("approve", old)
    assert "approve the preview first" in await chat.text("/send")
    assert outbox(tmp_path) == []


async def test_new_recipient_needs_a_new_approval(chat, slides, tmp_path):
    await chat.upload(slides, "lecture.pdf")
    await chat.text("/plan 45 | students | English | a@b.com")
    await chat.press("approve")
    assert "other@b.com" in await chat.text("/send other@b.com")
    assert chat.session.state is State.PREVIEW and outbox(tmp_path) == []


async def test_bad_file_and_wrong_order(chat, slides):
    assert "slides first" in await chat.text("/plan")
    assert "no finished package" in await chat.text("/send")
    assert "not a PDF" in await chat.upload(b"hello", "notes.txt")
    status = await chat.text("/status")
    assert "waiting for slides" in status and "notes.txt" in status
    await chat.upload(slides, "lecture.pdf")
    assert "still have your earlier file" in await chat.upload(b"%PDF broken", "broken.pdf")


async def test_model_server_is_off(chat, slides):
    chat.app.bot_data["llm"].ready = False
    await chat.upload(slides, "lecture.pdf")
    assert "not running" in await chat.text("/plan 45 | students | English | a@b.com")
    assert chat.session.state is State.READY


async def test_research_with_a_topic(chat):
    assert "https://a.org/2" not in await chat.text("/research")  # no slides and no topic
    await chat.text("/research transfer learning")
    assert any(e["step"] == "Web research" and e["status"] == "done" for e in chat.session.log.events)


async def test_strangers_are_refused(chat):
    chat.app.bot_data["settings"] = bot.load_settings().__class__(
        **{**bot.load_settings().__dict__, "allowed_ids": frozenset({1})}
    )
    assert "This bot is private" in await chat.text("/start")
    assert "sessions" not in chat.app.bot_data


@pytest.fixture
def public(chat):
    """The bot open to everyone with one seat, and a second person who wants to use it."""
    settings = bot.load_settings()
    chat.app.bot_data["settings"] = settings.__class__(
        **{**settings.__dict__, "allow_everyone": True, "allowed_ids": frozenset(), "max_users": 1, "seat_minutes": 10}
    )
    return chat, Chat(chat.app, chat.server, person=8)


async def test_public_bot_serves_one_person_at_a_time(public, slides):
    first, second = public
    assert "Choose your language" in await second.text("/start")  # reading about the bot takes no seat
    assert "Send me your slides" in await second.press("lang:en")
    assert "3 slides" in await first.upload(slides, "lecture.pdf")
    for reply in (await second.upload(slides, "lecture.pdf"), await second.text("/plan"), await second.text("/research loops")):
        assert "Someone else is using me" in reply
    assert "/plan" in await second.text("hello")  # a hint costs nothing
    assert "at the same time: 1" in await second.text("/help")
    assert "State:" in await second.text("/status")
    assert second.session.deck is None
    assert "How long" in await first.text("/plan")  # the first person is not disturbed


async def test_seat_is_free_after_sending_or_discarding(public, slides, tmp_path):
    first, second = public
    await first.upload(slides, "lecture.pdf")
    await first.text("/plan 45 | students | English | a@b.com")
    await first.press("approve")
    assert "Someone else" in await second.upload(slides, "lecture.pdf")
    await first.press("send")
    assert len(outbox(tmp_path)) == 1
    assert "3 slides" in await second.upload(slides, "lecture.pdf")
    assert "Someone else" in await first.text("/plan")
    await second.text("/plan 45 | students | English | b@b.com")
    await second.press("discard")
    assert "How long" in await first.text("/plan")


async def test_quiet_person_loses_the_seat_but_not_the_work(public, slides, tmp_path):
    first, second = public
    await first.upload(slides, "lecture.pdf")
    await first.text("/plan 45 | students | English | a@b.com")
    seats = first.app.bot_data["seats"]
    seats[7] -= 9 * 60
    assert "Someone else" in await second.text("/plan")
    seats[7] -= 2 * 60
    assert "3 slides" in await second.upload(slides, "lecture.pdf")
    assert "Someone else" in await first.press("approve")
    assert first.session.state is State.PREVIEW
    seats[8] -= 11 * 60
    assert "Approved" in await first.press("approve")  # the same button still works


async def test_working_bot_never_gives_the_seat_away(public, slides):
    first, second = public
    await first.upload(slides, "lecture.pdf")
    first.session.state = State.RUNNING
    first.app.bot_data["seats"][7] -= 3600
    assert "Someone else" in await second.upload(slides, "lecture.pdf")


async def test_quiet_time_starts_when_the_package_is_ready(public, slides):
    first, second = public
    await first.upload(slides, "lecture.pdf")
    build = first.app.bot_data["agent"].build

    async def slow_build(*args):
        first.app.bot_data["seats"][7] -= 3600  # as if the work took an hour
        return await build(*args)

    first.app.bot_data["agent"].build = slow_build
    await first.text("/plan 45 | students | English | a@b.com")
    assert first.session.state is State.PREVIEW
    assert "Someone else" in await second.upload(slides, "lecture.pdf")


async def test_three_people_at_a_time(public, slides):
    first, second = public
    settings = first.app.bot_data["settings"]
    first.app.bot_data["settings"] = settings.__class__(**{**settings.__dict__, "max_users": 3})
    third, fourth = (Chat(first.app, first.server, person=n) for n in (9, 10))
    for person in (first, second, third):
        assert "3 slides" in await person.upload(slides, "lecture.pdf")
    assert "3 other people are using me" in await fourth.upload(slides, "lecture.pdf")
    await first.text("/plan 45 | students | English | a@b.com")
    await first.press("discard")
    assert "3 slides" in await fourth.upload(slides, "lecture.pdf")


async def test_groups_are_ignored(public):
    first, _ = public
    first.chat = {"id": -5, "type": "group", "title": "Class"}
    assert await first.text("/start") == ""
    assert not first.app.bot_data.get("seats")
