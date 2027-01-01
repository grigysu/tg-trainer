"""The quiz: questions about the notes, the dialogue before it, the polls and the score."""

import json
import random

import pytest
from telegram.error import TimedOut

from agents.quiz import Question, Shortage, Topic, _clean, _tidy, read_topics
from llm_backend import LLMError
from tools.spelling import Spelling, stem
from test_notes import CHANNEL, NotesLLM, move_bot, picture, setup, slides  # noqa: F401

OTHER = -1009876543210
LOSS = "The loss measures how wrong the network is. " * 6
TUNING = "Fine-tuning updates all weights with a small learning rate, so old knowledge is kept. " * 4


class QuizLLM(NotesLLM):
    """Writes numbered questions. It solves them well, except the ones that are marked as unclear."""

    unclear = ()
    silent_about = "astrology"

    def __init__(self):
        super().__init__()
        self.written = 0
        self.quiz_prompts: list[list[dict]] = []

    async def generate_json(self, messages, schema, temperature=0.3, max_tokens=1000, label=""):
        text = messages[1]["content"]
        text = text if isinstance(text, str) else text[-1]["text"]
        if label == "quiz":
            self.quiz_prompts.append(messages)
            self.written += 2
            return {"items": [self._item(self.written - 1), self._item(self.written)]}
        if label == "relevant":
            return {"subjects": [], "excerpts": [] if self.silent_about in text.split("TOPIC: ")[1].splitlines()[0] else [1]}
        if label == "quiz help":
            self.help_prompt = text
            wants = "to know the right answer" if "Is it 2?" in text else "explanation"
            return {"language": "English", "wants": wants, "reply": "It is 2." if "Is it 2?" in text else "It means <this>."}
        if label == "check quiz":
            options = text.split("QUESTION: ")[1].splitlines()
            number = int(options[0].split()[2])
            right = [n for n, line in enumerate(options[1:5], start=1) if "right" in line]
            return {"correct": [1, 2] if number in self.unclear else right}
        return await super().generate_json(messages, schema, temperature, max_tokens, label)

    @staticmethod
    def _item(n):
        return {"source": 1, "question": f"Question number {n} about the notes?", "correct": f"the right one {n}",
                "wrong": ["the first mistake", "the second mistake", "the third mistake"], "why": f"Because of {n}."}


@pytest.fixture
async def quiz(setup, slides, monkeypatch):  # noqa: F811
    """Two topics in one chat, and a model that can write a quiz."""
    old, llm = setup.app.bot_data["llm"], QuizLLM()
    setup.librarian.llm = setup.app.bot_data["quiz"].maker.llm = setup.app.bot_data["llm"] = llm
    assert old is not llm
    await setup.post(text=TUNING)
    await setup.post(text=LOSS)
    await setup.read_all()
    random.seed(1)
    return Player(setup)


class Player:
    """A person who presses the buttons of the newest message and answers the polls."""

    def __init__(self, setup):
        self.setup, self.chat, self.server = setup, setup.member, setup.server
        self.llm: QuizLLM = setup.app.bot_data["llm"]

    def buttons(self) -> dict[str, str]:
        for message in reversed(self.server.sent):
            if message.get("reply_markup") and message["kind"] == "sendMessage":
                found = {b["text"]: b["callback_data"] for row in json.loads(message["reply_markup"])["inline_keyboard"] for b in row if "url" not in b}
                if found:  # links to the chat are no answers
                    return found
        return {}

    async def press(self, start: str) -> str:
        return await self.chat.press(next(data for text, data in self.buttons().items() if start in text))

    def polls(self) -> list[dict]:
        return [m for m in self.server.sent if m["kind"] == "sendPoll"]

    async def answer(self, right: bool, person: int = 7) -> str:
        poll = self.polls()[-1]
        good = json.loads(poll["correct_option_ids"])[0]
        user = {"id": person, "is_bot": False, "first_name": "Test"}
        return await self.chat._send(poll_answer={"poll_id": poll["poll_id"], "user": user, "option_ids": [good if right else (good + 1) % 4], "option_persistent_ids": []})


async def test_whole_quiz_with_score_and_repeat(quiz):
    assert "How long" in await quiz.chat.text("/quiz")
    assert "What should I ask about" in await quiz.press("5 ·")  # one chat, so there is nothing to choose
    assert any("Everything (2 topics)" in b for b in quiz.buttons())
    assert "writing 5 questions about 2 topics" in await quiz.press("Everything")
    first = quiz.polls()[0]
    assert first["question"].startswith("1/5  Question number") and first["type"] == "quiz" and not json.loads(first["is_anonymous"])
    options = [o["text"] for o in json.loads(first["options"])]
    assert "the right one" in options[json.loads(first["correct_option_ids"])[0]]

    await quiz.answer(right=True)
    assert len(quiz.polls()) == 2  # the next one comes by itself
    told = await quiz.answer(right=False)
    assert "the right one" in told and "Because of" in told and len(quiz.polls()) == 2  # time to read
    assert await quiz.answer(right=True) == ""  # the same poll does not count twice
    before = len(quiz.server.sent)
    await quiz.press("Show the original")
    assert [m["kind"] for m in quiz.server.sent[before:]] == ["sendMessage", "copyMessages"]
    await quiz.press("Next")
    for _ in range(2):
        await quiz.answer(right=True)
    result = await quiz.answer(right=True)
    assert "4 of 5 right" in result and "Look at these again" in result
    assert len({p["question"][5:] for p in quiz.polls()}) == 5  # no question twice

    await quiz.press("Repeat what I missed (1)")
    assert quiz.polls()[-1]["question"].startswith("1/1  ") and quiz.polls()[-1]["question"][5:] == quiz.polls()[1]["question"][5:]
    assert "1 of 1 right" in await quiz.answer(right=True)


async def test_unclear_questions_are_dropped(quiz):
    quiz.llm.unclear = (1, 2, 4)
    await quiz.chat.text("/quiz 3")
    await quiz.press("Everything")
    for _ in range(3):
        await quiz.answer(right=True)
    asked = {int(p["question"].split()[3]) for p in quiz.polls()}
    assert len(asked) == 3 and not asked & {1, 2, 4}


async def test_my_own_list_of_topics(quiz):
    await quiz.chat.text("/quiz 4")
    shown = await quiz.press("Only my list")
    assert "one topic per line" in shown and "<b>1</b>  Transfer learning" in shown and "<b>2</b>  Loss functions" in shown
    await quiz.chat.text("1. fine-tuning weights\n2. astrology")
    while quiz.server.sent[-1]["kind"] == "sendPoll":
        result = await quiz.answer(right=True)
    assert "4 of 4 right" in result and "Not in your notes" in result and "• astrology" in result
    asked = [m[1]["content"].split("TOPIC: ")[1].splitlines()[0] for m in quiz.llm.quiz_prompts]
    assert set(asked) == {"fine-tuning weights"}


async def test_numbers_from_the_list(quiz):
    await quiz.chat.text("/quiz 2")
    await quiz.press("Only my list")
    assert "no topics" in await quiz.chat.text("7, 9")
    await quiz.chat.text("2")
    assert "Loss functions" in str(quiz.llm.quiz_prompts[-1]) and len(quiz.polls()) == 1


async def test_choosing_chats(quiz):
    await move_bot(quiz.setup, 7, "member", OTHER)
    await quiz.setup.post(chat=OTHER, kind="message", text=TUNING.replace("Fine-tuning", "In the other chat, fine-tuning"))
    await quiz.setup.read_all()
    assert "Which chats" in await quiz.chat.text("/quiz 1")
    titles = [b for b in quiz.buttons() if b.startswith("✅")]
    assert len(titles) == 2
    number = quiz.buttons()["Continue ▶"].split(":")[1]
    await quiz.chat.press(f"quiz:{number}:chat:{CHANNEL}")
    await quiz.chat.press(f"quiz:{number}:chat:{OTHER}")
    assert "at least one chat" in await quiz.press("Continue")
    await quiz.chat.press(f"quiz:{number}:chat:{OTHER}")
    await quiz.press("Continue")
    await quiz.press("Everything (1 topics)")
    assert "In the other chat" in str(quiz.llm.quiz_prompts[-1])


async def test_only_members_and_only_the_own_quiz(quiz):
    assert "no notes to ask about" in await quiz.setup.stranger.text("/quiz")
    await quiz.chat.text("/quiz 2")
    await quiz.press("Everything")
    await quiz.answer(right=True, person=8)  # somebody else cannot answer it
    assert len(quiz.polls()) == 1
    old = quiz.buttons()
    await quiz.chat.text("/quiz")
    assert "This quiz is over" in await quiz.chat.press(old["🏁 Finish early"])


async def test_finish_early_and_a_model_that_stops(quiz):
    await quiz.chat.text("/quiz 5")
    await quiz.press("Everything")
    await quiz.answer(right=True)
    assert "1 of 1 right" in await quiz.press("Finish early")

    async def broken(*args, **more):
        raise LLMError("The local model is not running.")

    quiz.llm.generate_json = broken
    await quiz.chat.text("/quiz 5")
    text = await quiz.press("Everything")
    assert "does not answer right now" in text and "No questions this time" in text


async def test_lost_connection_keeps_the_question(quiz):
    await quiz.chat.text("/quiz 2")
    quiz.server.broken = {"sendPoll": TimedOut()}
    assert "could not send" in await quiz.press("Everything") and not quiz.polls()
    await quiz.press("Next")
    assert quiz.polls()[0]["question"].startswith("1/2  ")
    await quiz.answer(right=True)
    assert "2 of 2 right" in await quiz.answer(right=True)


async def test_messages_during_a_quiz_are_about_the_quiz(quiz, monkeypatch):
    """What failed on 30 December: a message about a quiz question was searched in all notes."""
    async def no_search(*args, **more):
        raise AssertionError("the notes were searched during a quiz")

    normal = quiz.setup.librarian.answer
    monkeypatch.setattr(quiz.setup.librarian, "answer", no_search)
    await quiz.chat.text("/quiz")
    assert "send a number" in await quiz.chat.text("what does fine-tuning change?")
    await quiz.chat.text("4")
    await quiz.press("Everything")

    await quiz.chat.text("What does this mean?")  # the first question waits for an answer
    first = quiz.polls()[0]
    assert "It means &lt;this&gt;." in quiz.server.edited[-1] and "/ask" in quiz.server.edited[-1]
    prompt = quiz.llm.help_prompt
    assert first["question"][5:] in prompt and "NOT ANSWERED YET" in prompt and "Right answer" not in prompt and "Never say or hint" in prompt
    shown = [o["text"] for o in json.loads(first["options"])]
    assert [prompt.index(f"{n}) {x}") for n, x in enumerate(shown, 1)] == sorted(prompt.index(f"{n}) {x}") for n, x in enumerate(shown, 1))
    assert "NOTES THE QUESTION WAS MADE FROM" not in prompt  # the page contains the answer

    await quiz.chat.text("Is it 2?")
    assert "choose an answer in the quiz first" in quiz.server.edited[-1] and "It is 2" not in quiz.server.edited[-1]

    await quiz.answer(right=False)
    await quiz.chat.text("Why is that wrong?")  # now the key may be told
    assert "Right answer" in quiz.llm.help_prompt and "NOT ANSWERED YET" not in quiz.llm.help_prompt
    assert "NOTES THE QUESTION WAS MADE FROM" in quiz.llm.help_prompt and ("weights" in quiz.llm.help_prompt or "network" in quiz.llm.help_prompt)
    assert quiz.server.boards[-1]["inline_keyboard"][0][0]["text"] == "Next ▶"
    await quiz.press("Next")
    await quiz.chat.text("And the one before?")  # both are given, the open one without its key
    assert "ALREADY ANSWERED" in quiz.llm.help_prompt and quiz.llm.help_prompt.count("Right answer") == 1

    monkeypatch.setattr(quiz.setup.librarian, "answer", normal)
    await quiz.chat.text("/ask what does fine-tuning change?")  # a search on purpose
    assert "It updates" in quiz.server.edited[-1]


async def test_when_messages_are_normal_questions_again(quiz):
    await quiz.chat.text("/quiz 1")
    await quiz.press("Everything")
    machine = quiz.setup.app.bot_data["quiz"].quizzes[7]
    machine.used -= 31 * 60  # the person left the quiz
    await quiz.chat.text("what does fine-tuning change?")
    assert "It updates" in quiz.server.edited[-1]
    number = next(iter(machine.messages))
    await quiz.answer(right=True)
    await quiz.chat.text("what does fine-tuning change?")  # the quiz is over
    assert "It updates" in quiz.server.edited[-1]
    await quiz.chat.text("Why?", reply_to=number)  # but a reply to its question still counts
    assert "It means" in quiz.server.edited[-1] and "Right answer" in quiz.llm.help_prompt


async def test_typed_topics_without_the_button(quiz):
    await quiz.chat.text("/quiz 1")
    await quiz.chat.text("fine-tuning weights")
    assert len(quiz.polls()) == 1 and "TOPIC: fine-tuning weights" in quiz.llm.quiz_prompts[-1][1]["content"]


async def test_plan_and_quiz_do_not_mix(quiz, slides):  # noqa: F811
    await quiz.chat.upload(slides, "lecture.pdf")
    await quiz.chat.text("/plan")
    await quiz.chat.text("/quiz")
    assert "What should I ask about" in await quiz.chat.text("5")  # the number is for the quiz
    await quiz.press("Everything")
    assert "How long is the lesson" in await quiz.chat.text("/plan")
    assert "audience" in await quiz.chat.text("45")  # and now for the lesson


async def test_photos_replace_the_text_read_from_them(quiz):
    await quiz.setup.post(text="1) Misread words")
    for _ in range(5):
        await picture(quiz.setup)
    await quiz.setup.read_all()
    await quiz.chat.text("/quiz 1")
    await quiz.press("Only my list")
    await quiz.chat.text("3")
    *pictures, text = quiz.llm.quiz_prompts[-1][1]["content"]
    assert len(pictures) == 3 and "(picture 3)" in text["text"] and "mean of squared errors" not in text["text"]


@pytest.fixture
def spelling(tmp_path):
    """A dictionary with three words and two rules for endings."""
    (tmp_path / "index.dic").write_text("3\nալիք/G1\nտարածում/G1\nկարդալ/VA\n", encoding="utf-8")
    (tmp_path / "index.aff").write_text("SFX G1 Y 2\nSFX G1 0 ի/DE .\nSFX G1 0 ների/DE [^ա]\nSFX DE Y 1\nSFX DE 0 ն .\nPFX CH Y 1\nPFX CH 0 չ/VA .\n", encoding="utf-8")
    (tmp_path / "loans.txt").write_text("վեկտո\n", encoding="utf-8")
    return Spelling(tmp_path, tmp_path / "loans.txt")


def test_dictionary_with_endings_and_loanwords(spelling):
    assert spelling.unknown("Ալիք, ալիքի ալիքների ալիքներին: Տարածումի՞ կարդալ") == []  # one ending on another
    assert spelling.unknown("վեկտոր վեկտորների, ամենաալիք, կգ") == []
    assert spelling.unknown("ալիքուց ալիիք, պոյնտինգի ալիիք") == ["ալիքուց", "ալիիք", "պոյնտինգի"]
    assert spelling.unknown("Պոյնտինգի վեկտորը", {stem("պոյնտինգ")}) == []  # somebody typed it in the chat


async def test_questions_with_invented_words_are_dropped(quiz, spelling, monkeypatch):
    """The first try allows no unknown word, the next ones more, so that a topic is never blocked."""
    maker = quiz.setup.app.bot_data["quiz"].maker
    maker.spelling = spelling
    asked = []

    def item(n):
        asked.append(n)
        words = {1: "մեծարարական փոխարարական ալիք", 2: "մեծարարական ալիք", 3: "մեծարարական ալիքի տարածում", 4: "մեծարարական փոխարարական ալիք"}.get(n, "ալիքների տարածում")
        return {"source": 1, "question": f"Question number {n} about {words}?", "correct": "the right one", "wrong": ["the first", "the second", "the third"], "why": "ալիք"}

    monkeypatch.setattr(quiz.llm, "_item", item)
    topic, short = maker.topics({CHANNEL})[0], Shortage()
    topic = Topic(topic.name + " ալիք", topic.found)
    made = [q.text async for q in maker.questions([topic], {CHANNEL}, 2, short)]
    assert [int(t.split()[2]) for t in made] == [3, 5]


def test_list_of_topics():
    known = [Topic(f"T{n}") for n in range(1, 8)]
    assert [t.name for t in read_topics("1-3, 7", known)] == ["T1", "T2", "T3", "T7"]
    assert [t.name for t in read_topics("6–99", known)] == ["T6", "T7"]
    own = read_topics("1. Մաքսվելի հավասարումներ:\n\n2) rot, grad, div\n• Լույսի ճնշում; Brewster angle\n2) rot, grad, div", known)
    assert [t.name for t in own] == ["Մաքսվելի հավասարումներ:", "rot, grad, div", "Լույսի ճնշում", "Brewster angle"]
    assert all(t.found is None for t in own) and read_topics("99", known) == []


def test_checks_without_a_model():
    def item(**more):
        return {"source": 1, "question": "What does the loss measure?", "correct": "the error", "wrong": ["the speed", "the size", "the depth"], "why": "It is so.", **more}

    assert isinstance(_clean(item(), "T", ["excerpt"]), Question)
    assert _clean(item(source=2), "T", ["excerpt"]) is None
    assert _clean(item(wrong=["The error.", "the size", "the depth"]), "T", ["excerpt"]) is None  # the same answer twice
    assert _clean(item(correct="x" * 101), "T", ["excerpt"]) is None
    assert _clean(item(correct="the only long answer of these four, so everybody sees it"), "T", ["excerpt"]) is None
    assert _clean(item(correct="պատճառավՁեզ"), "T", ["excerpt"]) is None  # two words grown together
    assert _tidy(")), :Ի՞նչ է սա:") == "Ի՞նչ է սա։"
