"""Finds Armenian words that do not exist, with a Hunspell dictionary.

The dictionary has 68,000 basic words and rules for endings: "ալիք" with the rule "+ի" also allows
"ալիքի". A word is checked backwards: take an ending off and look whether the rest is known.

Many loanwords are missing in it, also "վեկտոր". They come from a list made of Wikipedia articles
(evaluation/make_loanwords.py) and from what people typed in the chat.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DICTIONARY = ROOT / "models" / "hy-dictionary"  # index.dic and index.aff, see README
LOANWORDS = ROOT / "tools" / "armenian_loanwords.txt"
LEAST_LETTERS = 4  # shorter words are mostly names of quantities, like "կգ"
LONGEST_ENDING = 6
STEPS = 3  # endings on top of each other


def armenian_words(text: str) -> list[str]:
    text = re.sub("[\u055b\u055c\u055e]", "", text.lower()).replace("եւ", "և")  # question and stress marks stand inside words
    return [w for w in re.findall("[ա-և]+", text) if len(w) >= LEAST_LETTERS]


def stem(word: str) -> str:
    """The start of a word without its last letters, or nothing for a short word."""
    return word[: max(5, len(word) - 2)] if len(word) >= 5 else ""


class Spelling:
    def __init__(self, folder: Path = DICTIONARY, loanwords: Path | None = LOANWORDS):
        self.loans = set(loanwords.read_text(encoding="utf-8").split()) if loanwords else set()
        self.words: dict[str, set[str]] = {}
        self.ends: dict[str, list[tuple[str, str, set[str], re.Pattern]]] = {}
        self.starts: list[tuple[str, str, str, set[str]]] = []
        for line in (folder / "index.dic").read_text(encoding="utf-8").splitlines()[1:]:
            word, _, flags = line.strip().partition("/")
            self.words.setdefault(word.lower().replace("եւ", "և"), set()).update(_flags(flags))
        for line in (folder / "index.aff").read_text(encoding="utf-8").splitlines():
            part = line.split()
            if len(part) < 5 or part[0] not in {"SFX", "PFX"}:
                continue
            flag, off, (add, _, more), where = part[1], part[2].strip("0"), part[3].partition("/"), part[4]
            add = add.strip("0").replace("եւ", "և")
            if part[0] == "PFX":
                self.starts.append((add, off, flag, _flags(more)))
            else:
                self.ends.setdefault(add, []).append((flag, off, _flags(more), re.compile(where + "$")))
        self.longest = max(map(len, self.ends))
        self.knows = lru_cache(100_000)(self._knows)

    def _knows(self, word: str) -> bool:
        return self._fits(word, "", 0) or _starts_like(word, self.loans) or word.startswith("ամենա") and self._knows(word[5:])

    def _fits(self, word: str, needs: str, step: int) -> bool:
        """Is `word` in the dictionary, or a known word with an ending? `needs` is the rule that comes after it."""
        flags = self.words.get(word)
        if flags is not None and (needs in flags if needs else "00" not in flags):
            return True
        if step == STEPS:
            return False
        for size in range(0, min(self.longest, len(word) - 1) + 1):
            stem = word[: len(word) - size]
            for flag, off, more, where in self.ends.get(word[len(stem) :], ()):
                if (needs in more if needs else "00" not in more) and (size or off) and where.search(stem + off) and self._fits(stem + off, flag, step + 1):
                    return True
        return any(
            word.startswith(add) and (not needs or needs in more | self.words.get(off + word[len(add) :], set()))
            and self._fits(off + word[len(add) :], flag, step + 1)
            for add, off, flag, more in self.starts
        )

    def unknown(self, text: str, known: set[str] = frozenset()) -> list[str]:
        """Words that nobody knows, each once. `known` has the stems of more words that are right."""
        return [w for w in dict.fromkeys(armenian_words(text)) if not self.knows(w) and not _starts_like(w, known)]


def _starts_like(word: str, stems: set[str]) -> bool:
    return any(word[:n] in stems for n in range(max(5, len(word) - LONGEST_ENDING), len(word) + 1))


def _flags(text: str) -> set[str]:
    return {text[i : i + 2] for i in range(0, len(text), 2)}
