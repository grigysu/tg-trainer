"""Words like "վեկտոր" or "դիֆրակցիա" are missing in the Armenian dictionary. This collects them from Wikipedia.

A word counts when it stands in at least two different articles, because a misspelling rarely does.
Input: the articles in data/eval (evaluation/fetch_articles.py). Output: tools/armenian_loanwords.txt
"""

import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.spelling import DICTIONARY, LOANWORDS, Spelling, armenian_words, stem  # noqa: E402

articles = {a["title"]: a["text"] for a in json.loads((ROOT / "data/eval/articles.json").read_text(encoding="utf-8"))}
articles |= json.loads((ROOT / "data/eval/quiz_trial/physics_pages.json").read_text(encoding="utf-8"))
spelling = Spelling(DICTIONARY, None)
places = defaultdict(set)
for title, text in articles.items():
    for word in spelling.unknown(text):
        if stem(word):
            places[stem(word)].add(title)
found = sorted(s for s, titles in places.items() if len(titles) > 1)
LOANWORDS.write_text("\n".join(found) + "\n", encoding="utf-8", newline="\n")
print(f"{len(articles)} articles, {len(places)} unknown words, {len(found)} in two or more articles")
