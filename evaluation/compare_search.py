"""Compares search methods with the code of the bot, on two kinds of notes.

1. Armenian articles about many subjects as one chat without any titles. A method is right when
   the piece comes from the right article and contains the answer.
2. If data/notes has it: a real chat with Armenian titles and photos of a Russian physics book.
   A method is right when the piece comes from the right chapter.

Run: python evaluation/compare_search.py  (with --each it also shows the place for every question)
It needs the model server (port 8080) and one or both embedding servers (8081, 8082).
"""

import asyncio
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agents import prompts  # noqa: E402
from config import DATA_DIR, load_settings  # noqa: E402
from evaluation.questions import ARMENIAN, LATIN, OTHER, PHYSICS_CHAT  # noqa: E402
from llm_backend import LocalLLM  # noqa: E402
from tools.embeddings import Embedder  # noqa: E402
from tools.notes import NoteStore  # noqa: E402

MOST = 40_000  # characters of one article
MODELS = [
    Embedder("http://127.0.0.1:8081/v1", "Snowflake Arctic L v2", "query: "),
    Embedder("http://127.0.0.1:8082/v1", "Metric-AI Armenian 2 large", "query: ", "passage: "),
]


async def compare(store: NoteStore, chat: int, groups: dict[str, list], is_right) -> None:
    llm = LocalLLM(load_settings())
    names = store.topic_names({chat})
    ids, everything = list(names), [q for group in groups.values() for q in group]
    plans = dict(zip((q[0] for q in everything), await asyncio.gather(*[
        llm.generate_json(prompts.plan_search(q[0], list(names.values())), prompts.SEARCH_SCHEMA, 0, 400, "search words") for q in everything
    ])))
    await llm.close()
    results: dict[str, dict[str, list[int]]] = {}
    for model in MODELS:
        if not await model.is_ready():
            continue
        while missing := store.index(model.model).without_vector(16):
            index = store.index(model.model)
            rows = list(range(len(index.pieces))) if len(missing) == 16 else missing
            vectors = np.vstack([await model.passages([index.pieces[i].full_text for i in rows[n : n + 16]]) for n in range(0, len(rows), 16)])
            store.save_vectors([index.keys[i] for i in rows], vectors)
        index = store.index(model.model)
        for group, questions in groups.items():
            for question, *expected in questions:
                right = {i for i, p in enumerate(index.pieces) if is_right(p, *expected)}
                assert right, question
                plan = plans[question]
                words = " ".join((question, plan["armenian"], plan["english"], plan["russian"]))
                topics = [ids[n - 1] for n in plan["topics"] if 1 <= n <= len(ids)]
                asked, translated = await model.questions([question, plan["armenian"]])
                methods = {
                    "Words of the question (BM25)": index.rank(question, {chat}),
                    "Words, also translated by Gemma": index.rank(words, {chat}),
                    f"{model.model}: question": index.rank("", {chat}, vectors=[asked]),
                    f"{model.model}: Gemma's Armenian words": index.rank("", {chat}, vectors=[translated]),
                    f"{model.model}: the bot's mix": index.rank(words, {chat}, topics, [asked, translated]),
                }
                for method, total in methods.items():
                    order = sorted(total, key=lambda i: (-total[i], i))
                    place = next((n for n, i in enumerate(order, start=1) if i in right), 0)
                    group_results = results.setdefault(method, {}).setdefault(group, {})
                    group_results[question] = place
    if not results:
        raise SystemExit("No embedding server answers. Start scripts/start_embeddings.ps1 first.")
    print(f"\n{len(index.pieces)} pieces. Right piece first / in the best 3 / in the best 8 (these reach the prompt)")
    print(f"{'':52}" + "".join(f"{f'{g} ({len(q)})':>22}" for g, q in groups.items()))
    for method, by_group in results.items():
        cells = [" / ".join(str(sum(0 < r <= k for r in x.values())) for k in (1, 3, 8)) for x in by_group.values()]
        print(f"{method:52}" + "".join(f"{c:>22}" for c in cells))
    if "--each" in sys.argv:
        for group, questions in groups.items():
            for question, *_ in questions:
                print([by_group[group][question] for by_group in results.values()], question)


async def main() -> None:
    articles = [a for a in json.loads((DATA_DIR / "eval" / "articles.json").read_text(encoding="utf-8")) if a["text"]]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        store = NoteStore(Path(folder))
        for n, a in enumerate(articles, start=1):
            store.add(-1, n, f"2026-10-01T10:{n:02}:00+00:00", "file", name=f"notes {n}.txt")
            store.save_text(store._post("message_id = ?", n), [("", a["text"][:MOST])])
        source = lambda p: articles[p.found.post.message_id - 1]["title"]
        await compare(
            store, -1, {"Armenian": ARMENIAN, "Armenian in Latin": LATIN, "English, Russian": OTHER},
            lambda p, titles, answer: source(p) in titles.split("|") and re.search(answer, p.found.text) is not None,
        )
        store.close()
    if (DATA_DIR / "notes" / "notes.db").exists():
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            shutil.copy(DATA_DIR / "notes" / "notes.db", folder)
            store = NoteStore(Path(folder))
            for chat in sorted(store.watched()):
                if "26. Քվադրուպոլային մոմենտ" in store.topic_names({chat}).values():  # the questions belong to this chat
                    await compare(store, chat, {"Physics chat": PHYSICS_CHAT}, lambda p, n: p.found.section.startswith(f"{n}."))
            store.close()
    for model in MODELS:
        await model.close()


asyncio.run(main())
