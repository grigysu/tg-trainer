"""Tool 4: logging and status.

Every step is kept in memory for /status and written to data/logs as JSON lines, so a
run can be read afterwards. Email addresses are masked before anything is written.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from datetime import datetime

from config import DATA_DIR
from tools.email import ADDRESS, mask


@dataclass
class RunLog:
    owner: str  # chat ID, used only as the file name
    events: list[dict] = field(default_factory=list)

    def add(self, step: str, status: str, detail: str = "", **data) -> None:
        event = {
            "time": datetime.now().isoformat(timespec="seconds"),
            "step": step,
            "status": status,
            "detail": _hide_addresses(detail),
            **data,
        }
        self.events.append(event)
        folder = DATA_DIR / "logs"
        folder.mkdir(parents=True, exist_ok=True)
        with open(folder / f"{self.owner}.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(event, ensure_ascii=False) + "\n")

    def last_error(self) -> dict | None:
        return next((e for e in reversed(self.events) if e["status"] == "error"), None)


class Timer:
    def __enter__(self) -> "Timer":
        self._start = time.perf_counter()
        self.seconds = 0.0
        return self

    def __exit__(self, *_) -> None:
        self.seconds = round(time.perf_counter() - self._start, 1)


def _hide_addresses(text: str) -> str:
    return re.sub(ADDRESS, lambda m: mask(m.group()), text)
