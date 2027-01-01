"""What people report as wrong, with everything that is needed to find out why.

The last answers and quiz questions are only kept in memory. When a person reports one, it becomes a file
in data/reports, without the name or ID of the person. `python scripts/show_reports.py` lists the files.
"""

from __future__ import annotations

import json
import secrets
from datetime import datetime
from pathlib import Path

KEPT = 300  # answers and questions that can still be reported


class Reports:
    def __init__(self, folder: Path):
        self.folder = folder
        self._recent: dict[str, tuple[int, dict]] = {}  # key behind the button -> person and what was shown
        self.waiting: dict[int, str] = {}  # person who is about to write what is wrong -> key, or nothing for a general report

    def remember(self, person: int, shown: dict) -> str:
        """Returns the key for the button. It is random, so an old button never means a new answer after a restart."""
        key = secrets.token_hex(4)
        self._recent[key] = person, shown
        while len(self._recent) > KEPT:
            del self._recent[next(iter(self._recent))]
        return key

    def knows(self, person: int, key: str) -> bool:
        return self._recent.get(key, (0,))[0] == person

    def latest(self, person: int) -> str:
        return next((key for key, (owner, _) in reversed(self._recent.items()) if owner == person), "")

    def save(self, person: int, comment: str, log: list[dict], lesson: dict | None = None) -> dict:
        """Writes the report this person is waiting to send, and returns it."""
        _, shown = self._recent.pop(self.waiting.pop(person, ""), (0, {}))
        report = {
            "number": max((r["number"] for r in self.read()), default=0) + 1, "time": datetime.now().isoformat(timespec="seconds"),
            "comment": comment, "shown": shown, "log": log,
        }
        if lesson and not shown:  # nothing was asked, so it can be about the lesson plan
            report["lesson"] = lesson
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / f"{report['number']:03}.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        return report

    def read(self) -> list[dict]:
        return [json.loads(file.read_text(encoding="utf-8")) for file in sorted(self.folder.glob("*.json"))]
