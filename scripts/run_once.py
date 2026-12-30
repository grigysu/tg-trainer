"""Run the whole workflow from the command line, without Telegram and without email.

    python scripts/run_once.py slides.pdf --minutes 45 --audience "3rd-year students" --language both --out examples/run

Writes the package as .md and .pdf, and stats.json with the time of every step.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agents import render
from agents.orchestrator import Orchestrator
from agents.state import LANGUAGES, LessonRequest, Session, State
from config import load_settings
from llm_backend import LocalLLM
from tools.run_log import RunLog
from tools.slides import SlideIndex, parse_slides


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("slides", type=Path)
    parser.add_argument("--minutes", type=int, default=45)
    parser.add_argument("--audience", default="3rd-year computer science students")
    parser.add_argument("--language", choices=LANGUAGES, default="en")
    parser.add_argument("--out", type=Path, default=Path("data/run"))
    args = parser.parse_args()

    settings = load_settings()
    llm = LocalLLM(settings)
    if not await llm.is_ready():
        raise SystemExit(f"No model server at {settings.llm_base_url}. See README, step 2.")
    deck = parse_slides(args.slides)
    request = LessonRequest(args.minutes, args.audience, args.language, "name@example.com")
    session = Session(0, RunLog("command-line"), State.READY, deck, SlideIndex(deck), request)

    async def progress(step: str, event: str) -> None:
        print(f"  {step}: {event}", flush=True)

    started = time.perf_counter()
    package = await Orchestrator(llm).build(session, progress)
    total = time.perf_counter() - started

    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "package.md").write_text(render.to_markdown(package), encoding="utf-8", newline="\n")
    (args.out / "package.pdf").write_bytes(render.to_pdf(package))
    versions = {language: content for language, content in package.versions()}
    (args.out / "content.json").write_text(json.dumps(versions, ensure_ascii=False, indent=1), encoding="utf-8")
    subject, body = render.email_text(package, settings.sender_name)
    (args.out / "email.txt").write_text(f"Subject: {subject}\n\n{body}\n", encoding="utf-8", newline="\n")
    written = sum(c.completion_tokens for c in llm.calls)
    seconds = sum(c.seconds for c in llm.calls)
    stats = {
        "model": settings.llm_model,
        "total_seconds": round(total, 1),
        "steps": package.timings,
        "model_calls": len(llm.calls),
        "prompt_tokens": sum(c.prompt_tokens for c in llm.calls),
        "completion_tokens": written,
        "tokens_per_second": round(written / seconds, 1) if seconds else 0,
        "problems_found": package.revision_notes,
        "warnings": package.warnings,
        "claims": [g["source"] for g in package.content["grounding"]],
    }
    (args.out / "stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")
    print(json.dumps(stats, ensure_ascii=False, indent=2))
    await llm.close()


if __name__ == "__main__":
    asyncio.run(main())
