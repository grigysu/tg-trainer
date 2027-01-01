"""Things that go wrong between Telegram, the files people send and the model. A review found most of them."""

import json
import shutil

import httpx
import numpy as np
import pytest
from telegram.error import BadRequest, RetryAfter, TimedOut

import bot
from agents.state import State
from test_bot import chat, slides  # noqa: F401
from test_notes import CHANNEL, GROUP, LONG, move_bot, picture, setup  # noqa: F401
from test_quiz import OTHER, TUNING, quiz  # noqa: F401
from tools import web_search
from tools.notes import NoteStore
from tools.slides import SlideError, parse_slides
from import_chat import import_export

ORDER = "/plan 45 | students | English | a@b.com"
SAME = BadRequest("Message is not modified: the new content is the same")


# --------------------------------------------------------------- lesson plans


@pytest.fixture
async def ready(chat, slides):  # noqa: F811
    await chat.upload(slides, "lecture.pdf")
    await chat.text(ORDER)
    assert chat.session.state is State.PREVIEW
    return chat


async def test_lost_messages_do_not_stop_the_work(chat, slides):  # noqa: F811
    await chat.upload(slides, "lecture.pdf")
    chat.server.broken = {"sendMessage": TimedOut()}  # the message with the progress
    await chat.text(ORDER)
    assert chat.session.state is State.PREVIEW
    chat.server.broken = {"sendDocument": TimedOut()}
    assert "the package is ready" in await chat.text(ORDER)
    assert chat.session.state is State.PREVIEW and "approve the preview" in await chat.text("/send")


async def test_a_double_tap_counts_once(ready, tmp_path):
    ready.server.broken = {"editMessageReplyMarkup": SAME}
    assert await ready.press("approve") == "" and ready.session.state is State.PREVIEW
    await ready.press("approve")
    ready.server.broken = {"editMessageReplyMarkup": SAME}
    assert await ready.press("send") == "" and not (tmp_path / "outbox").exists()


async def test_the_old_preview_still_works_after_a_new_plan(ready):
    await ready.text("/plan")
    assert "How long" in ready.server.sent[-1]["text"]
    assert "Approved" in await ready.press("approve")
    assert ready.session.state is State.APPROVED and ready.session.waiting_for is None


async def test_approving_ends_the_question_for_a_change(ready):
    await ready.press("change")
    await ready.text("/send")
    await ready.press("approve")
    await ready.text("thanks!")  # this is not a wish for the plan
    assert ready.session.state is State.APPROVED


async def test_the_send_button_after_send(ready):
    await ready.press("approve")
    await ready.text("/send")
    assert "already sent" in await ready.press("send")


async def test_a_change_drops_old_warnings(ready):
    package = ready.session.package
    package.content["segments"][2]["kind"] = "explanation"
    package.warnings = ["The plan has no example segment.", "Only 2 working links were found."]
    await ready.press("change")
    await ready.text("add an example")
    assert ready.session.package.warnings == ["Only 2 working links were found."]


async def test_uploaded_files_are_not_kept(chat, slides, tmp_path):  # noqa: F811
    await chat.upload(slides, "lecture.pdf")
    await chat.upload(b"%PDF broken", "broken.pdf")
    assert list((tmp_path / "uploads").iterdir()) == []


async def test_nothing_stays_without_a_reply(chat):  # noqa: F811
    photo = [{"file_id": "p", "file_unique_id": "p", "width": 9, "height": 9}]
    assert "/help" in await chat._send(**chat._message(photo=photo))
    assert "/help" in await chat.text("/unknown")
    for command in ("/quiz", "/chats", "/notes"):
        assert "does not collect notes" in await chat.text(command)
    assert not chat.app.bot_data.get("seats")


def test_powerpoint_with_groups_and_strange_shapes(tmp_path):
    from pptx import Presentation
    from pptx.util import Inches

    show = Presentation()
    page = show.slides.add_slide(show.slide_layouts[6])
    group = page.shapes.add_group_shape()
    group.shapes.add_textbox(0, 0, Inches(3), Inches(1)).text_frame.text = "Text inside a group of shapes, long enough to count as a slide with real text."
    strange = page.shapes.add_textbox(0, 0, Inches(3), Inches(1))
    strange.text_frame.text = "A shape without a form"
    strange._element.spPr.remove(strange._element.spPr.prstGeom)
    del strange._element.nvSpPr.cNvSpPr.attrib["txBox"]
    show.save(tmp_path / "a.pptx")
    text = parse_slides(tmp_path / "a.pptx").as_text()
    assert "inside a group" in text and "without a form" in text
    show.slides.add_slide(show.slide_layouts[6])
    show.save(tmp_path / "b.pptx")
    with pytest.raises(SlideError, match="limit is 1"):
        parse_slides(tmp_path / "b.pptx", max_pages=1)


async def test_a_damaged_web_page_is_left_out():
    answer = lambda request: httpx.Response(200, headers={"content-type": "text/html"}, content=b"<p>text</p><![ x ]>" * 50)
    async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
        assert await web_search._open_page(client, web_search.Resource("A", "https://a.org", "")) is None


# ---------------------------------------------------------- chats with notes


async def test_a_person_who_left_the_chat_gets_no_quiz(quiz):  # noqa: F811
    await quiz.chat.text("/quiz 5")
    quiz.server.members = {8}
    assert "no notes to ask about" in await quiz.press("Everything")
    assert not quiz.llm.quiz_prompts

    quiz.server.members = {7}
    await quiz.chat.text("/quiz 5")
    await quiz.press("Everything")
    quiz.server.members = {8}
    asked = quiz.llm.help_prompt if hasattr(quiz.llm, "help_prompt") else ""
    assert "not in that chat any more" in await quiz.chat.text("What does this mean?")
    assert getattr(quiz.llm, "help_prompt", "") == asked
    assert "1 of 1 right" in await quiz.answer(right=True) and len(quiz.polls()) == 1  # it ends instead of going on


async def test_no_quiz_from_chats_that_are_switched_off(quiz):  # noqa: F811
    await quiz.chat.press(f"chat:{CHANNEL}")
    assert "switched off" in await quiz.chat.text("/quiz")


@pytest.mark.filterwarnings("ignore:Deprecated since version")
async def test_telegram_is_slow(setup):  # noqa: F811
    await setup.post(text=LONG)
    await setup.read_all()
    setup.server.broken = {"editMessageText": TimedOut()}
    assert "did not answer in time" in await setup.member.text("what is fine-tuning?")
    setup.server.broken = {"getChatMember": RetryAfter(5)}  # this does not mean that there are no notes
    reply = await setup.member.text("what is fine-tuning?")
    assert "did not answer in time" in reply and "no notes" not in reply


async def test_a_file_that_comes_late_is_read_later(setup, slides):  # noqa: F811
    await setup.file(slides, "lecture.pdf")
    setup.server.broken = {"getFile": TimedOut()}
    with pytest.raises(bot.TryLater):
        await setup.librarian.step()
    assert setup.store.counts({CHANNEL}) == {"new": 1}
    assert await setup.read_all() == {"done": 1}

    await setup.file(slides + b" ", "other.pdf")
    for left in range(4, -1, -1):
        setup.server.broken = {"getFile": TimedOut()}
        if left:
            with pytest.raises(bot.TryLater):
                await setup.librarian.step()
        else:
            await setup.librarian.step()  # one file does not block all others forever
    assert setup.store.counts({CHANNEL}) == {"done": 1, "failed": 1}


async def test_an_edit_while_the_model_reads(setup):  # noqa: F811
    await setup.post(text="The midterm is on Monday", number=50)
    old = setup.store.next_post(False)
    await setup.post(kind="edited_channel_post", text="The midterm is on Tuesday", number=50)
    setup.store.save_text(old, [("", old.caption)])  # the model is done with the old text
    setup.store.save_topics(old, ["Exams"])
    assert setup.store.topics({CHANNEL}) == []
    await setup.read_all()
    assert [f.text for f in setup.store.search("midterm", {CHANNEL})] == ["The midterm is on Tuesday"]


async def test_what_is_collected(setup):  # noqa: F811
    await move_bot(setup, 7, "member")
    robot = {"id": 1087968824, "is_bot": True, "first_name": "Group", "username": "GroupAnonymousBot"}
    await setup.post(chat=GROUP, kind="message", text=LONG, **{"from": robot}, sender_chat={"id": GROUP, "type": "group", "title": "Test"})
    assert setup.store.counts({GROUP}) == {"new": 1}  # an admin who writes without a name
    await setup.post(chat=GROUP, kind="message", text=LONG, **{"from": robot})
    assert setup.store.counts({GROUP}) == {"new": 1}  # but not a real bot

    await setup.file(b"x", "hw3.zip")
    await setup.post(caption="Hand in until Friday", document={"file_id": "z", "file_unique_id": "z", "file_name": "hw3.zip"})
    await setup.post(caption="The whole book", document={"file_id": "b", "file_unique_id": "b", "file_name": "b.pdf", "file_size": 10**9})
    await setup.post(document={"file_id": "c", "file_unique_id": "c", "file_name": "c.pdf", "file_size": 10**9})
    assert await setup.read_all() == {"skipped": 1, "done": 2, "failed": 1}
    assert {f.text for f in setup.store.search("friday book", {CHANNEL})} == {"Hand in until Friday", "The whole book"}


async def test_a_chat_from_the_settings_has_its_name(setup):  # noqa: F811
    await setup.post(text=LONG)
    assert "ML notes" in await setup.member.text("/chats")


async def test_lists_in_the_chosen_language_and_not_too_long(setup):  # noqa: F811
    await setup.post(text=LONG)
    await setup.read_all()
    post = setup.store._post("chat_id = ?", CHANNEL)
    setup.store.save_topics(post, [f"Topic number {n} <with> {'a long name ' * 6}" for n in range(70)])
    await setup.member.press("lang:hy")
    for command, word in (("/notes", "1 նշում 1 հաղորդագրությունից"), ("/chats", "հաղորդագրություն՝ 1")):
        text = await setup.member.text(command)
        assert word in text and len(text) < 4096 and text.count("<b>") == text.count("</b>")
    await setup.member.press(f"notes:{CHANNEL}")
    titles = setup.server.edited[-1]
    assert "Topic number 1 " in titles and titles.endswith("\n…") and len(titles) < 4096  # a channel has links, so there is no hint


async def test_notes_say_what_the_bot_is_doing(setup):  # noqa: F811
    await setup.post(text=LONG)
    await setup.post(text="Batch normalization keeps the values in a good range.")
    assert "I am reading now, 2 left" in await setup.member.text("/notes")
    setup.app.bot_data["llm"].ready = False
    assert "2 waiting, because the language model is off" in await setup.member.text("/notes")


async def test_an_old_chat_list_can_be_pressed(setup):  # noqa: F811
    await setup.post(text=LONG)
    setup.server.broken = {"editMessageText": SAME}
    assert await setup.member.press(f"chat:{CHANNEL}") == "" and setup.store.hidden(7) == {CHANNEL}


async def test_another_embedding_model_with_other_vectors(setup):  # noqa: F811
    await setup.post(text=LONG)
    await setup.read_all()
    setup.store._db.execute("INSERT INTO vectors VALUES ('left over', ?)", (np.ones(3, dtype=np.float32).tobytes(),))
    index = setup.store.index("new model")
    setup.store.save_vectors(index.keys, np.ones((1, 5), dtype=np.float32))
    assert setup.store.search("", {CHANNEL}, vectors=[np.ones(5, dtype=np.float32)], model="new model")


async def test_the_folder_with_notes_can_move(setup, tmp_path):  # noqa: F811
    await picture(setup)
    await setup.read_all()
    shutil.copytree(tmp_path / "notes", tmp_path / "moved")
    moved = NoteStore(tmp_path / "moved")
    assert str(tmp_path / "moved") in moved._post("chat_id = ?", CHANNEL).path
    moved.close()


async def test_replies_of_an_export(setup, tmp_path):  # noqa: F811
    base = {"type": "message", "date_unixtime": "1780000000"}
    messages = [{**base, "id": 1, "text": "Which language can we use?"}, {**base, "id": 2, "text": "Lecture 5 is moved"},
                {**base, "id": 3, "text": "Python or C++", "reply_to_message_id": 1}]
    (tmp_path / "result.json").write_text(json.dumps({"type": "private_channel", "id": 1234567890, "messages": messages}), encoding="utf-8")
    import_export(tmp_path, setup.store, {CHANNEL})
    await setup.read_all()
    found = {f.text: f.replies_to for f in setup.store.search("language", {CHANNEL})}
    assert found["Python or C++"] == "Which language can we use?"
