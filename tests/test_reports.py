"""Reports about wrong answers, and sources that open the message they come from."""

import json
import subprocess
import sys

from agents.state import State
from test_bot import chat, slides  # noqa: F401
from test_notes import CHANNEL, GROUP, LONG, move_bot, setup  # noqa: F401
from test_quiz import quiz  # noqa: F401
from tools.reports import KEPT, Reports


def saved(tmp_path) -> list[dict]:
    return Reports(tmp_path / "reports").read()


def button(server, word: str) -> dict:
    """The newest button with this word in an edited or a sent message."""
    boards = [*[json.loads(m["reply_markup"]) for m in server.sent if m.get("reply_markup")], *[b for b in server.boards if b]]
    return next(b for board in reversed(boards) for row in board["inline_keyboard"] for b in row if word in b["text"])


async def ask(setup) -> str:  # noqa: F811
    await setup.post(text=LONG)
    await setup.read_all()
    await setup.member.text("what does fine-tuning change?")
    return button(setup.server, "Report a mistake")["callback_data"]


async def test_report_about_an_answer(setup, tmp_path):  # noqa: F811
    key = await ask(setup)
    assert saved(tmp_path) == []  # nothing is written before a person reports it
    assert "What is wrong?" in await setup.member.press(key)
    assert "Report 1 is saved" in await setup.member.text("It updates only some weights")
    one = saved(tmp_path)[0]
    assert one["comment"] == "It updates only some weights" and "person" not in one
    assert one["shown"]["question"] == "what does fine-tuning change?" and "updates <all> weights" in one["shown"]["answer"]
    assert one["shown"]["search words"]["armenian"] == "քաշեր" and one["shown"]["excerpts"][0]["text"] == LONG and one["shown"]["model"]["found"]
    assert "reported this already" in await setup.member.press(key)
    await setup.member.text("what does fine-tuning change?")  # the next text is a question again
    assert "It updates" in setup.server.edited[-1] and len(saved(tmp_path)) == 1


async def test_report_without_words_or_not_at_all(setup, tmp_path):  # noqa: F811
    key = await ask(setup)
    await setup.member.press(key)
    assert "Nothing was saved" in await setup.member.press("report:cancel") and saved(tmp_path) == []
    await setup.member.press(key)
    await setup.member.text("/notes")  # another command ends it, too
    await setup.member.text("what does fine-tuning change?")
    assert saved(tmp_path) == []
    await setup.member.press(key)
    assert "Report 1 is saved" in await setup.member.press("report:plain")
    assert saved(tmp_path)[0]["comment"] == "" and saved(tmp_path)[0]["shown"]["kind"] == "answer"


async def test_only_the_own_answer_can_be_reported(setup, tmp_path):  # noqa: F811
    key = await ask(setup)
    assert "too old" in await setup.stranger.press(key)
    await setup.stranger.text("/report The bot is slow")
    assert saved(tmp_path)[0]["comment"] == "The bot is slow" and saved(tmp_path)[0]["shown"] == {}


async def test_a_report_is_a_file_and_goes_to_nobody(setup, tmp_path):  # noqa: F811
    await ask(setup)
    await setup.member.text("/report Not all of them")  # the command is about the last answer
    await setup.member.text("/report And the bot is slow")
    assert [f.name for f in sorted((tmp_path / "reports").iterdir())] == ["001.json", "002.json"]
    assert saved(tmp_path)[0]["shown"]["kind"] == "answer" and saved(tmp_path)[1]["shown"] == {}
    assert {str(m["chat_id"]) for m in setup.server.sent} == {"7"}  # only the person who wrote gets a reply


async def test_report_about_a_quiz_question(quiz, tmp_path):  # noqa: F811
    await quiz.chat.text("/quiz 2")
    await quiz.press("Everything")
    await quiz.answer(right=False)
    await quiz.press("Report a mistake")
    await quiz.chat.text("Two answers are right")  # not a question about the quiz
    one = saved(tmp_path)[0]
    assert one["shown"]["kind"] == "quiz" and "mistake" in one["shown"]["chosen"] and one["shown"]["excerpts"][0]["text"]
    await quiz.press("Next") if "Next ▶" in quiz.buttons() else None


async def test_report_about_a_lesson_plan(chat, slides, tmp_path):  # noqa: F811
    await chat.upload(slides, "lecture.pdf")
    await chat.text("/plan 45 | students | English | a@b.com")
    await chat.text("/report The example is wrong")
    one = saved(tmp_path)[0]
    assert one["lesson"]["title"] and one["log"] and "a@b.com" not in json.dumps(one)
    assert chat.session.state is State.PREVIEW


def test_only_the_last_answers_are_remembered(tmp_path):
    reports = Reports(tmp_path / "reports")
    keys = [reports.remember(7, {"question": str(n)}) for n in range(KEPT + 1)]
    assert not reports.knows(7, keys[0]) and reports.knows(7, keys[-1]) and not reports.knows(8, keys[-1])
    assert reports.latest(7) == keys[-1] and reports.latest(8) == ""


def test_the_script_shows_reports():
    out = subprocess.run([sys.executable, "scripts/show_reports.py", "999"], capture_output=True, text=True, encoding="utf-8")
    assert out.returncode == 0


async def test_sources_open_the_message(setup):  # noqa: F811
    await ask(setup)
    reply = setup.server.edited[-1]
    assert "• ML notes: <a href=\"https://t.me/c/1234567890/1\">" in reply
    await setup.member.press(button(setup.server, "originals")["callback_data"])
    link = button(setup.server, "↗")
    assert link["url"] == "https://t.me/c/1234567890/1"
    await setup.member.press(f"notes:{CHANNEL}")
    assert "small groups" not in setup.server.edited[-1]


async def test_a_small_group_says_when_instead(setup):  # noqa: F811
    await move_bot(setup, 7, "member")
    await setup.post(chat=GROUP, kind="message", text=LONG)
    await setup.read_all()
    await setup.member.text("what does fine-tuning change?")
    reply = setup.server.edited[-1]
    assert "Test &lt;data&gt;: " in reply and "t.me" not in reply and reply.rstrip(")")[-5:].count(":") == 1  # the time of the message
    await setup.member.press(f"notes:{GROUP}")
    assert "small groups" in setup.server.edited[-1]
