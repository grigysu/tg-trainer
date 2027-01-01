"""Words like "վեկտոր" or "դիֆրակցիա" are missing in the Armenian dictionary. This collects them from Wikipedia.

A word counts when its base, without plural and case endings, stands in at least two different articles,
because a misspelling rarely does. Some textbook words are too rare for that and are added by hand.
Input: the articles in data/eval (evaluation/fetch_articles.py). Output: tools/armenian_loanwords.txt
"""

import json
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.spelling import DICTIONARY, LOANWORDS, Spelling, stem  # noqa: E402

ENDING = re.compile("(?:ներ|եր)?(?:ական|ային)?(?:ներ|եր)?(?:ի|ին|ինը|ից|ով|ում|ն|ը|ա|ս|դ)?(?:ն|ը)?$")
BY_HAND = """ադիաբատ դետերմինանտ դիպոլ դիվերգենց էլեկտրաստատիկ էնթալպի էնտրոպի էքսպոնենտ էքսպոնենց ինդուկտիվությ ինվարիանտ
իզոթերմ լագրանժյան լազեր կալիբրաց կոհերենտ կոնստանտ կոնտրավարիանտ կովարիանտ կորելյաց համիլտոնյան մագնիսաստատիկ մոնոքրոմատիկ
մուլտիպոլ նեյտրոն պրիզմա ռելյատիվիստ ռոտոր սիմետրի սկալյար սոլենոիդ տենզոր տրանսֆորմաց օսցիլյատոր քվադրուպոլ""".split()


def base(word: str) -> str:
    """The word without its endings, but never shorter than five letters."""
    return word[: ENDING.search(word, 5).start()]


articles = [a for name in ("articles", "physics_articles") for a in json.loads((ROOT / f"data/eval/{name}.json").read_text(encoding="utf-8"))]
spelling = Spelling(DICTIONARY, None)
places = defaultdict(set)
for a in articles:
    for word in spelling.unknown(a["text"]):
        if len(word) >= 5:
            places[base(word)].add(a["title"])
            places[stem(word)].add(a["title"])
found = {s for s, titles in places.items() if len(titles) > 1}
LOANWORDS.write_text("\n".join(sorted(found | set(BY_HAND))) + "\n", encoding="utf-8", newline="\n")
print(f"{len(articles)} articles, {len(found)} starts of words in two or more, {len(set(BY_HAND) - found)} more by hand")
