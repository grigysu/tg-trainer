"""The agent workflow: slides -> concepts -> research -> plan -> revision -> email draft.

The order is fixed in code. The model decides the content: what to search for, which
links help, what is wrong with its own plan. Code checks what can be checked exactly:
minutes, slide numbers, required parts and links.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable
from copy import deepcopy

from agents import prompts
from agents.state import LessonRequest, Package, Session
from llm_backend import LLMError, LocalLLM
from tools import web_search
from tools.run_log import RunLog, Timer
from tools.slides import Deck, SlideIndex

STEPS = ["Slide summary", "Concept map", "Web research", "Teaching plan", "Revision", "Email draft", "Translation"]
DRAFT_NOTE = "The Armenian text is a draft by a small local model. Please proofread it before use."
NOT_TRANSLATED = "text(s) stayed in English because the translation failed."
MAX_REVISIONS = 2  # the second one happens only if the exact checks still fail
Progress = Callable[[str, str], Awaitable[None]]  # (step, "start" | "done" | "warning")

TRANSLATED_KEYS = {
    "title", "summary", "name", "explanation", "text", "teacher", "students", "task", "answer", "why",
    "prerequisites", "claim", "email_subject", "email_body",
}


async def _silent(step: str, status: str) -> None:
    return None


class Orchestrator:
    def __init__(self, llm: LocalLLM):
        self.llm = llm

    # ------------------------------------------------------------ main run

    async def build(self, session: Session, progress: Progress = _silent) -> Package:
        deck, index, request, log = session.deck, session.index, session.request, session.log
        package = Package(request, deck.name, len(deck.slides), content={}, warnings=list(deck.warnings))
        content = package.content

        async with _Step("Slide summary", package, log, progress):
            slides = await self._slides_for_prompt(deck)
            content.update(await self._ask(prompts.summary(slides), prompts.SUMMARY_SCHEMA, "summary", 500))

        async with _Step("Concept map", package, log, progress):
            found = await self._ask(prompts.concepts(slides), prompts.CONCEPTS_SCHEMA, "concepts", 1200)
            for concept in found["concepts"]:
                concept["slides"] = _real_slides(concept["slides"], deck)
            content.update(found)

        async with _Step("Web research", package, log, progress) as step:
            try:
                content["links"] = await self.research(content["title"], _names(content), request.audience, log)
            except web_search.SearchError as exc:
                content["links"] = []
                step.warn(str(exc))
            if 0 < len(content["links"]) < 3:
                step.warn(f"Only {len(content['links'])} working links were found.")

        async with _Step("Teaching plan", package, log, progress):
            draft = await self._ask(
                prompts.plan(slides, content["title"], _concept_lines(content), request.minutes, request.audience),
                prompts.PLAN_SCHEMA, "plan", 3500, temperature=0.4,
            )
            content.update(draft)

        async with _Step("Revision", package, log, progress):
            await self._revise(package, deck, index, slides, log)

        await self._finish(package, log, progress)
        return package

    async def change(self, session: Session, wish: str, progress: Progress = _silent) -> Package:
        """Rewrite the current plan after a comment from the user."""
        deck, log = session.deck, session.log
        package = deepcopy(session.package)  # the old package stays if this fails
        package.timings, package.revision_notes = [], []
        old = {DRAFT_NOTE, *check_plan(package.content, package.request.minutes, deck)}  # checked again below
        package.warnings = [w for w in package.warnings if w not in old and not w.endswith(NOT_TRANSLATED)]
        async with _Step("Revision", package, log, progress):
            slides = await self._slides_for_prompt(deck)
            await self._revise(package, deck, session.index, slides, log, wish=wish)
        await self._finish(package, log, progress)
        return package

    async def _finish(self, package: Package, log: RunLog, progress: Progress) -> None:
        async with _Step("Email draft", package, log, progress):
            await self._write_email(package)
        if package.request.language != "en":
            async with _Step("Translation", package, log, progress) as step:
                package.translated, missed = await self._translate(package.content)
                package.warnings = [w for w in package.warnings if w != DRAFT_NOTE] + [DRAFT_NOTE]
                if missed:
                    step.warn(f"{missed} {NOT_TRANSLATED}")

    # ------------------------------------------------------------ research

    async def research(self, title: str, concepts: list[str], audience: str, log: RunLog) -> list[dict]:
        """Return 3 to 5 links. The model picks by number, so it cannot invent a URL."""
        reply = await self._ask(prompts.queries(title, concepts, audience), prompts.QUERIES_SCHEMA, "queries", 200)
        log.add("Web research", "info", "queries: " + " | ".join(reply["queries"]))
        found = await web_search.find_resources(reply["queries"])
        listing = "\n\n".join(
            f"[{i}] {r.title}\n{r.url}\n{(r.excerpt or r.snippet)[:500]}" for i, r in enumerate(found, start=1)
        )
        picks = await self._ask(
            prompts.pick_resources(title, audience, listing), prompts.PICKS_SCHEMA, "pick links", 700
        )
        links, used = [], set()
        for pick in picks["picks"]:
            if 1 <= pick["id"] <= len(found) and pick["id"] not in used:
                used.add(pick["id"])
                item = found[pick["id"] - 1]
                links.append({"title": item.title, "url": item.url, "why": pick["why"]})
        for i, item in enumerate(found, start=1):  # fill up if the model picked too few
            if len(links) >= 3:
                break
            if i not in used:
                links.append({"title": item.title, "url": item.url, "why": item.snippet[:200]})
        log.add("Web research", "info", f"{len(found)} pages opened, {len(links)} chosen")
        return links

    # ------------------------------------------------------------ revision

    async def _revise(
        self, package: Package, deck: Deck, index: SlideIndex, slides: str, log: RunLog, wish: str = ""
    ) -> None:
        content, request = package.content, package.request
        review = None
        if wish:
            problems = [f"The teacher asks for this change: {wish}"]
        else:
            review = await self._review(content, request, deck, index)
            problems = check_plan(content, request.minutes, deck)
            problems += [f"{i['where']}: {i['problem']} Fix: {i['fix']}" for i in review["issues"]]

        for _ in range(MAX_REVISIONS):
            if not problems:
                break
            log.add("Revision", "info", f"{len(problems)} problem(s): " + " | ".join(problems))
            package.revision_notes += problems
            messages = prompts.revise(
                plan_as_text(content), "\n".join(f"- {p}" for p in problems), slides, request.minutes, request.audience
            )
            content.update(await self._ask(messages, prompts.PLAN_SCHEMA, "revise", 3500))
            review = None  # it described the old text
            _repair(content, request.minutes, deck)
            problems = check_plan(content, request.minutes, deck)
        _repair(content, request.minutes, deck)
        for segment in content["segments"]:
            if segment["kind"] == "exercise" and _gives_answer(segment, content["exercises"]):
                segment["students"] = "Solve the exercise in pairs, then compare the answers with the class."
        package.warnings += check_plan(content, request.minutes, deck)

        review = review or await self._review(content, request, deck, index)
        content["grounding"] = _check_claims(review["claims"], deck, index) + [
            {"claim": link["why"], "source": "web", "url": link["url"]} for link in content["links"]
        ]

    async def _review(self, content: dict, request: LessonRequest, deck: Deck, index: SlideIndex) -> dict:
        """Give the reviewer the slides that retrieval finds for each segment, not the writer's own choice only."""
        wanted: set[int] = set()
        for segment in content["segments"]:
            wanted.update(_real_slides(segment["slides"], deck))
            hits = index.search(f"{segment['title']} {segment['teacher']}", k=2)
            wanted.update(chunk.slide for chunk, _ in hits)
        evidence = deck.as_text(sorted(wanted))[: self._slide_budget()]
        return await self._ask(
            prompts.review(plan_as_text(content), evidence, request.minutes, request.audience),
            prompts.REVIEW_SCHEMA, "review", 1500, temperature=0.1,
        )

    # ------------------------------------------------- email and translation

    async def _write_email(self, package: Package) -> None:
        content, request = package.content, package.request
        goals = "\n".join(f"- {o['text']}" for o in content["objectives"])
        subject = f"Lesson plan: {content['title']}"
        body = (
            f'Please find attached a {request.minutes}-minute lesson plan on "{content["title"]}" '
            f"for {request.audience}.\n\nPlease check the timing and the exercise answers before class."
        )
        try:
            draft = await self._ask(
                prompts.email(content["title"], request.minutes, request.audience, goals),
                prompts.EMAIL_SCHEMA, "email", 400,
            )
            if draft["body"].strip() and not re.search(r"\[[^\]]+\]|https?://", draft["body"]):
                subject, body = draft["subject"].strip() or subject, draft["body"].strip()
        except LLMError:
            pass  # the plain text above is good enough to send
        content["email_subject"] = subject
        content["email_body"] = [p.strip() for p in body.split("\n") if p.strip()]  # one item per paragraph

    async def _translate(self, content: dict) -> tuple[dict, int]:
        """Translate all texts of the package in small groups. Returns the copy and the number of misses."""
        result = deepcopy(content)
        terms = ", ".join(content["terms"])
        places: dict[str, list[tuple]] = {}  # the same text can appear in several places
        for place in _text_places(result):
            places.setdefault(_read(place), []).append(place)

        async def translate_group(group: list[str]) -> int:
            texts = dict(enumerate(group))
            done = await self._translate_group(texts, terms)
            for i in set(texts) - set(done):  # one more try, alone
                done.update({i: t for t in (await self._translate_group({0: texts[i]}, terms)).values()})
            for i, text in done.items():
                for place in places[texts[i]]:
                    _write(place, text)
            return len(texts) - len(done)

        groups = _groups(list(places), max_items=8, max_chars=1500)
        return result, sum(await asyncio.gather(*map(translate_group, groups)))

    async def _translate_group(self, texts: dict[int, str], terms: str) -> dict[int, str]:
        listing = "\n".join(f"{i}. {' '.join(t.split())}" for i, t in texts.items())
        try:
            reply = await self._ask(
                prompts.translate(listing, terms), prompts.TRANSLATION_SCHEMA, "translate", 3500, temperature=0.0
            )
        except LLMError:
            return {}
        return {
            item["id"]: tidy_armenian(item["text"], texts[item["id"]])
            for item in reply["items"]
            if item["id"] in texts and _looks_armenian(item["text"], texts[item["id"]])
        }

    # ------------------------------------------------------------- helpers

    async def _ask(self, messages: list[dict], schema: dict, label: str, max_tokens: int, temperature: float = 0.3):
        return await self.llm.generate_json(messages, schema, temperature, max_tokens, label)

    def _slide_budget(self) -> int:
        """Characters of slide text that fit in one prompt, next to the plan and the answer."""
        return max(4000, int((self.llm.context_tokens - 7000) * 2.5))

    async def _slides_for_prompt(self, deck: Deck) -> str:
        """The full slide text, or one note per slide when the deck is too long for the context."""
        full, budget = deck.as_text(), self._slide_budget()
        if len(full) <= budget:
            return full
        lines: list[str] = []
        for start in range(0, len(deck.slides), 12):
            batch = [s.number for s in deck.slides[start : start + 12]]
            reply = await self._ask(prompts.notes(deck.as_text(batch)[:budget]), prompts.NOTES_SCHEMA, "notes", 1500)
            lines += [f"[slide {n['slide']}] {n['note']}" for n in reply["notes"] if n["slide"] in batch]
        return "\n".join(lines)[:budget]


class _Step:
    """Times one step, reports progress and writes the log."""

    def __init__(self, name: str, package: Package, log: RunLog, progress: Progress):
        self.name, self.package, self.log, self.progress = name, package, log, progress
        self.warned = False

    def warn(self, text: str) -> None:
        self.warned = True
        self.package.warnings.append(text)
        self.log.add(self.name, "warning", text)

    async def __aenter__(self) -> "_Step":
        self.timer = Timer()
        self.timer.__enter__()
        await self.progress(self.name, "start")
        return self

    async def __aexit__(self, kind, exc, _) -> bool:
        self.timer.__exit__()
        self.package.timings.append((self.name, self.timer.seconds))
        if exc is None:
            self.log.add(self.name, "done", seconds=self.timer.seconds)
            await self.progress(self.name, "warning" if self.warned else "done")
        return False


# ---------------------------------------------------- exact checks (no model)


def check_plan(content: dict, minutes: int, deck: Deck) -> list[str]:
    """Problems that code can find for certain."""
    problems = []
    segments = content["segments"]
    total = sum(s["minutes"] for s in segments)
    if total != minutes:
        problems.append(f"The segments add up to {total} minutes instead of {minutes}.")
    if any(s["minutes"] < 1 for s in segments):
        problems.append("A segment has no time.")
    if minutes >= 30 and any(s["kind"] == "exercise" and s["minutes"] < 5 for s in segments):
        problems.append("An exercise has less than 5 minutes.")
    kinds = [s["kind"] for s in segments]
    for needed in ("example", "exercise", "recap"):
        if needed not in kinds:
            problems.append(f"The plan has no {needed} segment.")
    if "recap" in kinds and kinds[-1] != "recap":
        problems.append("The recap is not the last segment.")
    taught: set[int] = set()
    for i, segment in enumerate(segments):
        later = {n for s in segments[i + 1 :] if s["kind"] in ("explanation", "example") for n in s["slides"]}
        early = sorted((set(segment["slides"]) & later) - taught)
        if segment["kind"] == "exercise" and early:
            problems.append(
                f"The exercise '{segment['title']}' uses slide {', '.join(map(str, early))} before it is taught. "
                "Move the exercise after the segment that teaches it."
            )
        taught.update(segment["slides"])
    for segment in segments:
        if segment["kind"] == "exercise" and _gives_answer(segment, content["exercises"]):
            problems.append(f"The students text of '{segment['title']}' gives the answer away. Say only what they do.")
    texts = [s["teacher"].strip().lower() for s in segments]
    if len(set(texts)) < len(texts):
        problems.append("Two segments have the same teacher text. Give each segment its own content.")
    cited = {n for part in ("objectives", "segments", "exercises") for x in content[part] for n in x["slides"]}
    unknown = sorted(cited - deck.numbers)
    if unknown:
        problems.append(f"These slide numbers do not exist: {', '.join(map(str, unknown))}.")
    if not any(s["slides"] for s in segments):
        problems.append("No segment refers to a slide.")
    return problems


def _gives_answer(segment: dict, exercises: list[dict]) -> bool:
    """True if the students text repeats most of the words of an exercise answer."""

    def words(text: str) -> set[str]:
        return {w for w in re.findall(r"\w+", text.lower()) if len(w) > 3}

    shown = words(segment["students"])
    answers = [words(e["answer"]) - words(e["task"]) for e in exercises]
    return any(len(a) >= 4 and len(a & shown) > 0.5 * len(a) for a in answers)


def _repair(content: dict, minutes: int, deck: Deck) -> None:
    """Fix what can be fixed exactly: wrong slide numbers, and minutes that do not add up."""
    for part in ("objectives", "segments", "exercises"):
        for item in content[part]:
            item["slides"] = _real_slides(item["slides"], deck)
    for goal in content["objectives"]:
        goal["text"] = goal["text"][:1].upper() + goal["text"][1:]
    content["segments"].sort(key=lambda s: s["kind"] == "recap")  # stable: only moves the recap to the end
    fit_minutes(content["segments"], minutes)


def fit_minutes(segments: list[dict], minutes: int) -> None:
    """Scale the segment times so that they add up exactly and no segment gets too little time."""
    lowest = [{"exercise": 5, "recap": 3}.get(s["kind"], 2) for s in segments]
    if sum(lowest) > minutes * 0.7:  # a very short lesson
        lowest = [1] * len(segments)
    total = sum(max(1, s["minutes"]) for s in segments)
    times = [max(low, round(max(1, s["minutes"]) * minutes / total)) for s, low in zip(segments, lowest)]
    while sum(times) != minutes:
        step = 1 if sum(times) < minutes else -1
        free = [i for i in range(len(times)) if times[i] + step >= lowest[i]]
        longest = max(free, key=lambda i: times[i])  # one minute matters least in the longest segment
        times[longest] += step
    for segment, time in zip(segments, times):
        segment["minutes"] = time


def _check_claims(claims: list[dict], deck: Deck, index: SlideIndex) -> list[dict]:
    """Label a claim 'slides' only if retrieval finds the slides and they hold most words of the claim.

    This finds claims about something else. It cannot find a false claim that uses the slide's own words.
    """
    checked = []
    for item in claims:
        found = [chunk.slide for chunk, _ in index.search(item["claim"], k=3)]
        slides = [n for n in _real_slides(item["slides"], deck) if n in found] or found[:1]
        if slides and _shared_words(item["claim"], deck.as_text(slides)) >= 0.6:
            checked.append({"claim": item["claim"], "source": "slides", "slides": slides})
        elif item["source"] == "slides":
            checked.append({"claim": item["claim"], "source": "not confirmed"})
        else:
            checked.append({"claim": item["claim"], "source": "general knowledge"})
    return checked


def _shared_words(claim: str, slide: str) -> float:
    """Share of the claim's words that the slide also has. Five letters are compared, so endings do not matter."""

    def stems(text: str) -> set[str]:
        return {w[:5] for w in re.findall(r"\w+", text.lower()) if len(w) > 3}

    wanted = stems(claim)
    return len(wanted & stems(slide)) / len(wanted) if wanted else 0.0


def _real_slides(numbers: list[int], deck: Deck) -> list[int]:
    return sorted({n for n in numbers if n in deck.numbers})


def plan_as_text(content: dict) -> str:
    """The plan as plain text for the reviewer prompt."""

    def refs(item: dict) -> str:
        return f" (slides {', '.join(map(str, item['slides']))})" if item["slides"] else ""

    lines = ["Objectives:"] + [f"- {o['text']}{refs(o)}" for o in content["objectives"]] + ["Segments:"]
    for i, s in enumerate(content["segments"], start=1):
        lines.append(f"{i}. [{s['kind']}, {s['minutes']} min] {s['title']}{refs(s)}")
        lines.append(f"   Teacher: {s['teacher']}\n   Students: {s['students']}")
    lines.append("Exercises:")
    for e in content["exercises"]:
        lines.append(f"- {e['title']}{refs(e)}\n  Task: {e['task']}\n  Answer: {e['answer']}")
    return "\n".join(lines)


def _names(content: dict) -> list[str]:
    return [c["name"] for c in content["concepts"]]


def _concept_lines(content: dict) -> str:
    return "\n".join(f"- {c['name']}: {c['explanation']}" for c in content["concepts"])


# ------------------------------------------------- finding texts to translate


def _text_places(node, key: str = "") -> list[tuple]:
    """Every translatable text as (container, key, position in list or None)."""
    places = []
    for name, value in node.items():
        if isinstance(value, str) and name in TRANSLATED_KEYS and value.strip():
            places.append((node, name, None))
        elif isinstance(value, list):
            for i, item in enumerate(value):
                if isinstance(item, dict):
                    # A link keeps its original title, because that is the name of the page.
                    inner = _text_places(item)
                    places += [p for p in inner if not (name == "links" and p[1] == "title")]
                elif isinstance(item, str) and name in TRANSLATED_KEYS:
                    places.append((node, name, i))
    return places


def _read(place: tuple) -> str:
    container, key, position = place
    return container[key] if position is None else container[key][position]


def _write(place: tuple, text: str) -> None:
    container, key, position = place
    if position is None:
        container[key] = text
    else:
        container[key][position] = text


def _groups(texts: list[str], max_items: int, max_chars: int) -> list[list[str]]:
    groups: list[list[str]] = [[]]
    for text in texts:
        if len(groups[-1]) >= max_items or sum(map(len, groups[-1])) + len(text) > max_chars:
            groups.append([])
        groups[-1].append(text)
    return [g for g in groups if g]


def _looks_armenian(text: str, original: str) -> bool:
    """Refuse text in the wrong language, and text far longer than the original, which the model made up."""
    if len(text) > 1.8 * len(original) + 20:
        return False
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return False
    armenian = sum("\u0530" <= c <= "\u058f" for c in letters) / len(letters)
    short_term = len(original.split()) <= 3  # names such as "Softmax" may stay in Latin letters
    return armenian > 0.4 or short_term


def tidy_armenian(text: str, original: str) -> str:
    """Use the Armenian full stop, and none at the end of a title."""
    text = re.sub(r"(?<=[\u0561-\u0587)]):(?=\s+[\u0531-\u0556A-Z]|\s*$)", "։", text.strip())
    return text if original.rstrip()[-1:] in ".?!:;)" else text.rstrip("։. ")
