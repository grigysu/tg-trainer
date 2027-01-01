"""Search in the notes, in four steps.

1. Rank all pieces in several ways: by words, by meaning (embeddings) and by topic.
2. Add the rankings up by position (reciprocal rank fusion), because their scores
   cannot be compared.
3. Take the best pieces. Each of them gets into the prompt.
4. Fill the rest of the space with what stands around them in the chat, like reading
   the page around a line that was found. The best pieces grow first, up to their
   whole chapter.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, replace

import numpy as np

from tools.word_index import WordIndex

RRF_K = 10  # a small value trusts the top of each ranking more; 60 was a little worse in evaluation/
RANK_DEPTH = 50  # how far down each ranking counts
PER_TOPIC = 6  # pieces of a chosen topic that move up


@dataclass
class Piece:
    """Up to 900 characters of one post, with everything the search has to know about it."""

    found: object  # tools.notes.Found: the text and where it comes from
    chapter: tuple[int, int]  # chat and chapter number
    context: str  # chapter title, file name, and the message it answers
    topics: tuple[int, ...]
    answers: int = -1  # position of the post it replies to, or -1

    @property
    def full_text(self) -> str:
        return f"{self.context}\n{self.found.text}".strip()


def text_key(model: str, text: str) -> str:
    """Vectors are stored under the text they belong to, so a changed title makes a new one."""
    return hashlib.sha1(f"{model}\n{text}".encode()).hexdigest()


class NoteIndex:
    def __init__(self, pieces: list[Piece], vectors: dict[str, bytes], model: str):
        self.pieces, self.model = pieces, model
        self.words = WordIndex([p.full_text for p in pieces])
        self.keys = [text_key(model, p.full_text) for p in pieces]
        self._has = np.array([k in vectors for k in self.keys], dtype=bool)
        size = max((len(vectors[k]) for k in self.keys if k in vectors), default=0) // 4  # other models have other sizes
        self._matrix = np.zeros((len(pieces), size), dtype=np.float32)
        for i, key in enumerate(self.keys):
            if self._has[i]:
                self._matrix[i] = np.frombuffer(vectors[key], dtype=np.float32)

    def without_vector(self, limit: int) -> list[int]:
        return [int(i) for i in np.flatnonzero(~self._has)[:limit]]

    def rank(
        self, words: str, chats: set[int], topics: list[int] = (), vectors: list[np.ndarray] = ()
    ) -> dict[int, float]:
        """Fused score of the best pieces. All rankings count the same."""
        mine = [i for i, p in enumerate(self.pieces) if p.found.post.chat_id in chats]
        rankings = [_best(self.words.scores(words), mine)]
        for vector in vectors:
            if self._matrix.shape[1] == len(vector):
                rankings.append(_best(self._matrix @ vector, [i for i in mine if self._has[i]]))
        total = _fuse(rankings)
        if topics:
            chosen: list[int] = []
            for topic in topics:
                inside = [i for i in mine if topic in self.pieces[i].topics and i not in chosen]
                chosen += sorted(inside, key=lambda i: (-total.get(i, 0.0), i))[:PER_TOPIC]
            total = _fuse([*rankings, chosen])
        return total

    def read_around(self, total: dict[int, float], hits: int, space: int) -> list:
        """The best pieces and what stands around them, in the order of the chat."""
        best = sorted(total, key=lambda i: (-total[i], i))[:hits]
        wanted = [(0.0, rank, i) for rank, i in enumerate(best)]
        for rank, i in enumerate(best):
            chapter = self.pieces[i].chapter
            if self.pieces[i].answers >= 0:
                wanted.append((0.5 + rank / 2, rank, self.pieces[i].answers))
            for step in (-1, 1):
                j = i + step
                while 0 <= j < len(self.pieces) and self.pieces[j].chapter == chapter and abs(j - i) <= hits * 3:
                    wanted.append((abs(j - i) + rank / 2, rank, j))
                    j += step
        chosen: dict[int, None] = {}
        for _, _, i in sorted(wanted):
            size = len(self.pieces[i].found.text)
            if i not in chosen and size <= space:
                chosen[i] = None
                space -= size
        order: dict[tuple[int, int], list[int]] = {}  # chapters in the order of their best piece
        for i in chosen:
            order.setdefault(self.pieces[i].chapter, []).append(i)
        return [replace(self.pieces[i].found, score=total.get(i, 0.0)) for group in order.values() for i in sorted(group)]


def _best(scores, allowed: list[int]) -> list[int]:
    return sorted((i for i in allowed if scores[i] > 0), key=lambda i: -scores[i])[:RANK_DEPTH]


def _fuse(rankings: list[list[int]], k: int = RRF_K) -> dict[int, float]:
    total: dict[int, float] = {}
    for ranking in rankings:
        for rank, i in enumerate(ranking):
            total[i] = total.get(i, 0.0) + 1 / (k + rank)
    return total
