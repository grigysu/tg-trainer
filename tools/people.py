"""What the bot remembers about a person: the language they chose at /start.

It is one small JSON file, so the choice is still there after a restart.
"""

from __future__ import annotations

import json
from pathlib import Path


class People:
    def __init__(self, file: Path):
        self.file = file
        self._languages: dict[str, str] = json.loads(file.read_text(encoding="utf-8")) if file.exists() else {}

    def language(self, person: int) -> str:
        """A key of agents.texts.LANGUAGES, or nothing when the person has not chosen yet."""
        return self._languages.get(str(person), "")

    def choose(self, person: int, language: str) -> None:
        self._languages[str(person)] = language
        self.file.parent.mkdir(parents=True, exist_ok=True)
        new = self.file.with_suffix(".new")  # a crash while writing must not lose the old file
        new.write_text(json.dumps(self._languages), encoding="utf-8")
        new.replace(self.file)
