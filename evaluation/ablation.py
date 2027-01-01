"""What does each part of the search add? Takes one part away, or changes one number, and counts again.

It uses the same questions as compare_search.py: 48 on Armenian articles and 17 on the physics chat.
"Right" means that a piece from the right place (and with the answer, for the articles) is among the
first 1, 3 or 8. For other piece sizes the last column uses the same amount of text, 7,200 characters.

Run: python evaluation/ablation.py ranks | context | size | speed   (about a minute each)
It needs the embedding server (8081) and, the first time, the model server (8080) for the search words.
"""

import asyncio
import json
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agents import prompts  # noqa: E402
from config import DATA_DIR, load_settings  # noqa: E402
from evaluation.questions import ARMENIAN, LATIN, OTHER, PHYSICS_CHAT  # noqa: E402
from llm_backend import LocalLLM  # noqa: E402
from tools import note_search, notes  # noqa: E402
from tools.embeddings import Embedder  # noqa: E402
from tools.notes import NoteStore  # noqa: E402

PLANS = DATA_DIR / "eval" / "plans.json"
TITLE = "26. Քվադրուպոլային մոմենտ"  # the physics questions belong to the chat with this title


class Part:
    """One set of notes with its questions."""

    def __init__(self, name: str, store: NoteStore, chat: int, questions: list, is_right):
        self.name, self.store, self.chat, self.questions, self.is_right = name, store, chat, questions, is_right


def load(folder: str) -> list[Part]:
    articles = [a for a in json.loads((DATA_DIR / "eval" / "articles.json").read_text(encoding="utf-8")) if a["text"]]
    first = NoteStore(Path(folder) / "a")
    for n, a in enumerate(articles, start=1):
        first.add(-1, n, f"2026-10-01T10:{n:02}:00+00:00", "file", name=f"notes {n}.txt")
        first.save_text(first._post("message_id = ?", n), [("", a["text"][:40_000])])
    right = lambda p, titles, answer: articles[p.found.post.message_id - 1]["title"] in titles.split("|") and re.search(answer, p.found.text) is not None
    parts = [Part("articles", first, -1, ARMENIAN + LATIN + OTHER, right)]
    if (DATA_DIR / "notes" / "notes.db").exists():
        (Path(folder) / "b").mkdir()
        shutil.copy(DATA_DIR / "notes" / "notes.db", Path(folder) / "b")
        second = NoteStore(Path(folder) / "b")
        for chat in sorted(second.watched()):
            if TITLE in second.topic_names({chat}).values():
                parts.append(Part("physics", second, chat, PHYSICS_CHAT, lambda p, n: p.found.post.chat_id == chat and p.found.section.startswith(f"{n}.")))
                break
    return parts


async def search_words(parts: list[Part]) -> dict:
    """Written once by the model and kept, so that all variants get the same words."""
    plans = json.loads(PLANS.read_text(encoding="utf-8")) if PLANS.exists() else {}
    llm = LocalLLM(load_settings())
    for part in parts:
        names = list(part.store.topic_names({part.chat}).values())
        new = [q[0] for q in part.questions if q[0] not in plans]
        made = await asyncio.gather(*[llm.generate_json(prompts.plan_search(q, names), prompts.SEARCH_SCHEMA, 0, 400, "search words") for q in new])
        plans |= dict(zip(new, made))
    await llm.close()
    PLANS.write_text(json.dumps(plans, ensure_ascii=False), encoding="utf-8")
    return plans


async def embed(part: Part, model: Embedder, texts=lambda piece: piece.full_text) -> np.ndarray:
    pieces = part.store.index("").pieces
    rows = [texts(p) for p in pieces]
    return np.vstack([await model.passages(rows[n : n + 16]) for n in range(0, len(rows), 16)])


async def count(part: Part, plans: dict, model: Embedder, matrix: np.ndarray, use: str = "wmat", k: int = note_search.RRF_K, words=None, depth: int = 8) -> list[int]:
    """`use`: w = words, m = meaning of the question, a = meaning of the Armenian words, t = topics."""
    index = part.store.index("")
    words = words or index.words
    mine = [i for i, p in enumerate(index.pieces) if p.found.post.chat_id == part.chat]
    ids, places = list(part.store.topic_names({part.chat})), []
    for question, *expected in part.questions:
        plan = plans[question]
        text = " ".join((question, plan["armenian"], plan["english"], plan["russian"]))
        asked, translated = await model.questions([question, plan["armenian"]])
        rankings = []
        if "w" in use:
            rankings.append(note_search._best(words.scores(text), mine))
        rankings += [note_search._best(matrix @ v, mine) for c, v in (("m", asked), ("a", translated)) if c in use]
        fuse = lambda lists: note_search._fuse(lists, k)
        total = fuse(rankings)
        if "t" in use and plan["topics"]:
            chosen: list[int] = []
            for topic in [ids[n - 1] for n in plan["topics"] if 1 <= n <= len(ids)]:
                inside = [i for i in mine if topic in index.pieces[i].topics and i not in chosen]
                chosen += sorted(inside, key=lambda i: (-total.get(i, 0.0), i))[: note_search.PER_TOPIC]
            total = fuse([*rankings, chosen])
        order = sorted(total, key=lambda i: (-total[i], i))
        right = {i for i in mine if part.is_right(index.pieces[i], *expected)}
        places.append(next((n for n, i in enumerate(order, start=1) if i in right), 0))
    return [sum(0 < p <= n for p in places) for n in (1, 3, depth)]


def show(name: str, results: list[list[int]]) -> None:
    both = [sum(x) for x in zip(*results)]
    print(f"{name:44}" + "".join(f"{' / '.join(map(str, r)):>16}" for r in [*results, both]), flush=True)


async def main(what: str) -> None:
    model = Embedder("http://127.0.0.1:8081/v1", "snowflake", "query: ")
    if what == "speed":
        return speed()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        parts = load(folder)
        plans = await search_words(parts)
        print(f"{'first / best 3 / best 8':44}" + "".join(f"{f'{p.name} ({len(p.questions)})':>16}" for p in parts) + f"{'together':>16}")
        if what == "ranks":
            matrices = [await embed(p, model) for p in parts]
            for name, use in (("all four", "wmat"), ("without words", "mat"), ("without meaning of the question", "wat"),
                              ("without meaning of the Armenian words", "wmt"), ("without topics", "wma"), ("only words", "w"), ("only the two meanings", "ma")):
                show(name, [await count(p, plans, model, m, use) for p, m in zip(parts, matrices)])
            for k in (1, 5, 10, 20, 60):
                show(f"all four, k = {k}", [await count(p, plans, model, m, k=k) for p, m in zip(parts, matrices)])
        elif what == "context":
            from tools.word_index import WordIndex
            for name, texts in (("pieces with their context", lambda p: p.full_text), ("pieces alone", lambda p: p.found.text)):
                show(name, [await count(p, plans, model, await embed(p, model, texts), words=WordIndex([texts(x) for x in p.store.index("").pieces])) for p in parts])
        elif what == "size":
            for size in (450, 900, 1800):
                notes.CHUNK_CHARS = size
                with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as other:
                    part = load(other)[0]  # the photos of the physics chat have short texts, so only the articles
                    pieces = len(part.store.index("").pieces)
                    show(f"{size} characters, {pieces} pieces", [await count(part, plans, model, await embed(part, model), depth=7200 // size)])
                    part.store.close()
        for part in parts:
            part.store.close()
    await model.close()


def speed() -> None:
    """Exact search: one question against all pieces, with vectors of 1,024 numbers."""
    random = np.random.default_rng(1)
    for pieces in (1_273, 10_000, 100_000, 300_000):
        matrix = random.standard_normal((pieces, 1024), dtype=np.float32)
        question, times = random.standard_normal(1024, dtype=np.float32), []
        for _ in range(20):
            start = time.perf_counter()
            np.argpartition(-(matrix @ question), 50)[:50]
            times.append(time.perf_counter() - start)
        print(f"{pieces:>8} pieces: {np.median(times) * 1000:6.2f} ms, {matrix.nbytes / 1e6:6.0f} MB")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "ranks"))
