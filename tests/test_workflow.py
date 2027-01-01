import re
from copy import deepcopy

import pymupdf
import pytest

import tools.run_log as run_log
from agents import orchestrator, prompts, render
from agents.orchestrator import Orchestrator, check_plan, fit_minutes
from agents.state import LessonRequest, Session, State, StateError
from helpers import LECTURE, PLAN, FakeLLM, make_pdf
from llm_backend import LLMError
from tools.slides import SlideIndex, parse_slides
from tools.web_search import Resource, SearchError


@pytest.fixture
def session(tmp_path, monkeypatch):
    monkeypatch.setattr(run_log, "DATA_DIR", tmp_path)

    async def found(queries):
        return [Resource("Docs", "https://a.org/1", "s1"), Resource("Guide", "https://b.org/2", "s2"), Resource("Demo", "https://c.org/3", "s3")]

    monkeypatch.setattr(orchestrator.web_search, "find_resources", found)
    deck = parse_slides(make_pdf(tmp_path / "a.pdf", LECTURE), "lecture.pdf")
    return Session(1, run_log.RunLog("1"), State.READY, deck, SlideIndex(deck), LessonRequest(45, "students", "en", "a@b.com"))


async def test_full_run_in_english(session):
    package = await Orchestrator(FakeLLM()).build(session)
    content = package.content
    assert sum(s["minutes"] for s in content["segments"]) == 45
    assert content["concepts"][0]["slides"] == [1]  # slide 99 does not exist
    assert [x["url"] for x in content["links"]] == ["https://b.org/2", "https://a.org/1", "https://c.org/3"]
    sources = [g["source"] for g in content["grounding"]]
    assert sources == ["slides", "not confirmed", "general knowledge", "slides", "web", "web", "web"]
    text = render.to_markdown(package)
    for part in ("Transfer Learning Basics", "45 min", "Learning objectives", "Pick a strategy", "https://a.org/1", "slides 2-3"):
        assert part in text
    assert render.to_pdf(package).startswith(b"%PDF")


async def test_failed_search_does_not_stop_the_run(session, monkeypatch):
    async def broken(queries):
        raise SearchError("Web search did not answer.")

    monkeypatch.setattr(orchestrator.web_search, "find_resources", broken)
    package = await Orchestrator(FakeLLM()).build(session)
    assert package.content["links"] == []
    assert "Web search did not answer." in package.warnings
    assert "No links were found." in render.to_markdown(package)


async def test_problems_lead_to_one_revision(session):
    bad = deepcopy(PLAN)
    bad["segments"][3]["minutes"] = 40
    bad["segments"][0]["slides"] = [55]
    llm = FakeLLM(plan=bad)
    package = await Orchestrator(llm).build(session)
    assert llm.labels.count("revise") == 1
    assert any("add up to 70" in note for note in package.revision_notes)
    assert any("55" in note for note in package.revision_notes)
    assert check_plan(package.content, 45, session.deck) == []


async def test_exercise_before_its_slides_is_reported(session):
    early = deepcopy(PLAN)
    early["segments"] = [early["segments"][i] for i in (0, 3, 1, 2, 4)]
    llm = FakeLLM(plan=early)
    package = await Orchestrator(llm).build(session)
    assert any("before it is taught" in note for note in package.revision_notes)
    assert llm.labels.count("revise") == 1 and package.warnings == []


async def test_at_most_two_revisions(session):
    early = deepcopy(PLAN)
    early["segments"] = [early["segments"][i] for i in (0, 3, 1, 2, 4)]
    llm = FakeLLM(plan=early, revise=early)
    package = await Orchestrator(llm).build(session)
    assert llm.labels.count("revise") == 2
    assert any("before it is taught" in warning for warning in package.warnings)


def test_translation_allows_only_whole_words_of_one_alphabet():
    allowed = re.compile(prompts.ARMENIAN_TEXT["pattern"])
    assert allowed.match("Սառեցնել backbone-ը (300 նկար), 5-րդ սլայդ։")
    assert allowed.match("Bubble sort-ը պահանջում է O(n^2) քայլ, այսինքն n² ≈ 10 000։")
    for mixed in ("դասifikացում", "Лекցիան", "առաջադր任務"):
        assert not allowed.match(mixed)


async def test_times_are_repaired_when_the_model_fails_twice(session):
    bad = deepcopy(PLAN)
    bad["segments"][3]["minutes"] = 40
    package = await Orchestrator(FakeLLM(plan=bad, revise=bad)).build(session)
    assert sum(s["minutes"] for s in package.content["segments"]) == 45


@pytest.mark.parametrize("language, parts", [("hy", 1), ("both", 2)])
async def test_armenian_output(session, language, parts):
    session.request.language = language
    package = await Orchestrator(FakeLLM()).build(session)
    text = render.to_markdown(package)
    assert "Դասի ընթացքը" in text and "Հայերեն տեքստ" in text
    assert text.count("https://a.org/1)") == parts
    assert ("Timed plan" in text) is (language == "both")
    assert package.translated["links"][0]["title"] == "Guide"  # page names are not translated
    assert package.translated["segments"][0]["kind"] == "introduction"
    assert "proofread" in " ".join(package.warnings)


async def test_change_keeps_the_old_package_if_the_model_fails(session):
    llm = FakeLLM()
    session.package = await Orchestrator(llm).build(session)
    before = deepcopy(session.package.content)
    llm.answers["revise"] = LLMError("stopped")
    with pytest.raises(LLMError):
        await Orchestrator(llm).change(session, "more time for the exercise")
    assert session.package.content == before


async def test_email_with_placeholders_is_replaced(session):
    llm = FakeLLM(email={"subject": "Hi", "body": "Dear [Name], see the plan."})
    package = await Orchestrator(llm).build(session)
    assert "[Name]" not in " ".join(package.content["email_body"])


async def test_answer_in_the_student_text_is_removed(session):
    leak = deepcopy(PLAN)
    leak["exercises"][0]["answer"] = "Train only the new head, because fine-tuning would overfit with little data."
    leak["segments"][3]["students"] = "Train only the new head because fine-tuning would overfit with little data."
    package = await Orchestrator(FakeLLM(plan=leak, revise=leak)).build(session)
    assert any("gives the answer away" in note for note in package.revision_notes)
    assert "overfit" not in package.content["segments"][3]["students"]
    assert package.warnings == []


async def test_repeated_paragraph_is_reported(session):
    double = deepcopy(PLAN)
    double["segments"][4]["teacher"] = double["segments"][1]["teacher"]
    package = await Orchestrator(FakeLLM(plan=double)).build(session)
    assert any("same teacher text" in note for note in package.revision_notes)


def test_made_up_translation_is_refused():
    title = "The Phone Book Example"
    assert orchestrator._looks_armenian("Հեռախոսագրքի օրինակը", title)
    assert not orchestrator._looks_armenian("Կենտրոնական նյարդային համակարգի բորբոքումների բուժման գրաֆիկի օրինակը", title)


@pytest.mark.parametrize(
    "text, original, result",
    [
        ("Առաջին: Երկրորդ:", "First. Second.", "Առաջին։ Երկրորդ։"),
        ("Ներածություն։", "Introduction", "Ներածություն"),
        ("Երկու քայլ: ա և բ", "Two steps: a and b", "Երկու քայլ: ա և բ"),
    ],
)
def test_armenian_punctuation(text, original, result):
    assert orchestrator.tidy_armenian(text, original) == result


@pytest.mark.parametrize("times, total", [([5, 10, 40], 45), ([1, 1, 1], 10), ([50, 1, 1, 1], 10), ([7, 7, 7], 21), ([0, 5], 12)])
def test_fit_minutes(times, total):
    segments = [{"kind": "explanation", "minutes": t} for t in times]
    fit_minutes(segments, total)
    assert sum(s["minutes"] for s in segments) == total
    assert all(s["minutes"] >= 1 for s in segments)


def test_exercise_and_recap_keep_enough_time():
    kinds = ["introduction", "explanation", "example", "exercise", "exercise", "recap"]
    segments = [{"kind": k, "minutes": t} for k, t in zip(kinds, [5, 20, 10, 6, 2, 1])]
    fit_minutes(segments, 45)
    assert sum(s["minutes"] for s in segments) == 45
    assert min(s["minutes"] for s in segments if s["kind"] == "exercise") >= 5
    assert segments[-1]["minutes"] >= 3


async def test_armenian_text_can_be_copied_from_the_pdf(session):
    session.request.language = "hy"
    package = await Orchestrator(FakeLLM()).build(session)
    package.translated["summary"] = "Փոխանցումային ուսուցում (transfer learning)"
    with pymupdf.open(stream=render.to_pdf(package)) as doc:
        assert "Փոխանցումային ուսուցում (transfer learning)" in doc[0].get_text()


def test_nothing_is_sent_without_approval(session):
    session.state = State.PREVIEW
    with pytest.raises(StateError):
        session.move(State.SENT)
    session.move(State.APPROVED)
    session.move(State.SENT)
