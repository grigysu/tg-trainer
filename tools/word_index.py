"""BM25 over words plus character 4-grams, shared by the slide search and the notes search.

The 4-grams make it work for Armenian, where endings change the word form, without a
second model.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from functools import lru_cache


def tokens(text: str) -> list[str]:
    words = re.findall(r"\w+", text.lower())
    grams = [w[i : i + 4] for w in words if len(w) > 4 for i in range(len(w) - 3)]
    return words + ["#" + g for g in grams]


@lru_cache(maxsize=50_000)
def _counts(text: str) -> Counter:
    """Remembered, because the index is built again after every new post."""
    return Counter(tokens(text))


class WordIndex:
    def __init__(self, texts: list[str], k1: float = 1.5, b: float = 0.75):
        self.size = len(texts)
        counts = [_counts(t) for t in texts]
        lengths = [sum(c.values()) for c in counts]
        average = (sum(lengths) / len(lengths)) if any(lengths) else 1.0
        places: dict[str, list[tuple[int, float]]] = defaultdict(list)  # for each word: where it is, and its weight there
        for i, (count, length) in enumerate(zip(counts, lengths)):
            norm = k1 * (1 - b + b * length / average)
            for term, n in count.items():
                places[term].append((i, n * (k1 + 1) / (n + norm)))
        self._places = places

    def scores(self, query: str) -> list[float]:
        """One score per text, 0 when no word matches."""
        result = [0.0] * self.size
        for term in set(tokens(query)):
            found = self._places.get(term, ())
            rarity = math.log(1 + (self.size - len(found) + 0.5) / (len(found) + 0.5))
            for i, weight in found:
                result[i] += rarity * weight
        return result
