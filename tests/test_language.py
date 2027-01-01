"""The language a person chooses at /start: it is remembered, and it decides what the bot writes."""

import string

import pytest

from agents import prompts
from agents.librarian import possible_languages
from agents.texts import LANGUAGES, TEXTS
from test_bot import chat, slides  # noqa: F401
from test_notes import setup  # noqa: F401
from test_quiz import quiz  # noqa: F401
from tools.people import People


def test_every_text_is_complete():
    names = lambda text: {name for _, name, _, _ in string.Formatter().parse(text) if name}
    for key, versions in TEXTS.items():
        assert set(versions) == set(LANGUAGES), key
        assert len({frozenset(names(text)) for text in versions.values()}) == 1, key
        for tag in ("b", "code", "i"):
            assert all(text.count(f"<{tag}>") == text.count(f"</{tag}>") for text in versions.values()), key


def test_the_choice_survives_a_restart(tmp_path):
    file = tmp_path / "people.json"
    assert People(file).language(7) == ""
    People(file).choose(7, "hy")
    People(file).choose(8, "ru")
    assert People(file).language(7) == "hy" and People(file).language(8) == "ru"


async def test_start_asks_once_and_language_changes_it(chat):  # noqa: F811
    assert "Ընտրիր լեզուն" in await chat.text("/start")
    welcome = await chat.press("lang:hy")
    assert "դասի պլան" in welcome and "Ես գրում եմ հայերեն" in welcome
    assert "դասի պլան" in await chat.text("/start")  # it does not ask again
    assert "Հրամաններ" in await chat.text("/help") and "20 ՄԲ" in await chat.text("/help")
    assert "Choose your language" in await chat.text("/language")
    changed = await chat.press("lang:ru")
    assert "Я пишу по-русски" in changed and "план урока" not in changed  # no introduction the second time
    assert await chat.press("lang:xx") == "" and "Команды" in await chat.text("/help")


async def test_the_chosen_language_is_the_first_button_of_a_plan(chat, slides):  # noqa: F811
    await chat.text("/start")
    await chat.press("lang:hy")
    await chat.upload(slides, "lecture.pdf")
    await chat.text("/plan 45 | students")
    buttons = chat.server.sent[-1]["reply_markup"]
    assert buttons.index("answer:language:hy") < buttons.index("answer:language:en")


async def test_choosing_takes_no_seat(chat):  # noqa: F811
    await chat.text("/start")
    await chat.press("lang:en")
    assert not chat.app.bot_data.get("seats")


async def test_answers_get_the_chosen_language(setup):  # noqa: F811
    await setup.post(text="Fine-tuning updates all weights with a small learning rate.")
    await setup.read_all()
    asked = []
    normal = setup.librarian.answer

    async def watch(question, chats, language):
        asked.append(language)
        return await normal(question, chats, language)

    setup.librarian.answer = watch
    await setup.member.text("what is fine-tuning?")
    assert "From the notes" in setup.server.edited[-1]
    setup.app.bot_data["people"].choose(7, "hy")
    assert "Փնտրում եմ նշումներում" in await setup.member.text("what is fine-tuning?")
    assert "Նշումներից" in setup.server.edited[-1] and "բնօրինակները" in str(setup.server.boards[-1])
    assert asked == ["", "Armenian"]


@pytest.mark.parametrize("build", [
    lambda language: prompts.plan_search("E = mc2", ["Energy"], language),
    lambda language: prompts.quiz_help("mc2", "", "Question?", "", (), language),
])
def test_the_model_is_told_only_when_there_is_a_choice(build):
    assert "is not clear, choose Armenian" in str(build("Armenian"))
    assert "is not clear" not in str(build(""))


def test_the_letters_limit_the_language():
    assert possible_languages("ինչ է mc2", "Russian") == ["Armenian"] and possible_languages("что это", "Armenian") == ["Russian"]
    assert possible_languages("what is it", "") == ["English", "Armenian"]  # or "inch e"
    assert possible_languages("Maxwell", "Russian") == ["English", "Armenian", "Russian"]
    assert possible_languages("E = mc^2", "Russian") == ["Russian"]  # a formula has no language
    assert possible_languages("is it 2?", "Armenian") == ["English", "Armenian"]


async def test_the_quiz_is_in_the_chosen_language(quiz):  # noqa: F811
    """The notes are in English, the person chose Armenian."""
    quiz.setup.app.bot_data["people"].choose(7, "hy")
    assert "Քանի՞ հարց լինի" in await quiz.chat.text("/quiz")
    assert "5 · կարճ" in quiz.buttons()
    assert "Ինչի՞ մասին հարցնեմ" in await quiz.press("5 ·")
    assert "Գրում եմ 5 հարց (2 թեմա)" in await quiz.press("Ամեն ինչի")
    assert "questions in Armenian" in str(quiz.llm.quiz_prompts[-1])
    told = await quiz.answer(right=False)
    assert "the right one" in told and {"📎 Ցույց տալ բնօրինակը", "Հաջորդը ▶"} <= set(quiz.buttons())
    assert "Ճիշտ է 1-ից 0-ը" in await _stop(quiz)


async def _stop(quiz) -> str:  # noqa: F811
    number = next(iter(quiz.buttons().values())).split(":")[1] if "quiz:" in next(iter(quiz.buttons().values())) else "1"
    return await quiz.chat.press(f"quiz:{number}:stop")


async def test_without_a_choice_the_quiz_follows_the_notes(quiz):  # noqa: F811
    await quiz.chat.text("/quiz 1")
    await quiz.press("Everything")
    assert "questions in English" in str(quiz.llm.quiz_prompts[-1])
