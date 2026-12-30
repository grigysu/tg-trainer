"""Gets the Armenian Wikipedia articles for compare_search.py and keeps them in data/eval (not in git).

Text: Armenian Wikipedia, CC BY-SA. Run: python evaluation/fetch_articles.py  (about two minutes)
"""

import json
import time
from pathlib import Path

import httpx

TITLES = """Ֆոտոսինթեզ|Քլորոֆիլ|Միտոքոնդրիում|Դեզօքսիռիբոնուկլեինաթթու|Բջիջ|Էվոլյուցիա|Սիրտ|Ինսուլին|Վիրուս|Հակաբիոտիկներ|Լուսին|Արև|Սև խոռոչ|Գրավիտացիա|Պարբերական համակարգ|Ջուր|Թթու|Հրաբուխ|Երկրաշարժ|Մթնոլորտ|Մեծ Հայք|Տիգրան Մեծ|Ավարայրի ճակատամարտ|Մեսրոպ Մաշտոց|Կիլիկիայի հայկական թագավորություն|Ֆրանսիական հեղափոխություն|Առաջին համաշխարհային պատերազմ|Գնաճ|Համախառն ներքին արդյունք|Պյութագորասի թեորեմ|Ածանցյալ|Մատրից (մաթեմատիկա)|Հավանականություն|Արհեստական բանականություն|Մեքենայական ուսուցում|Նեյրոնային ցանց|Օպերացիոն համակարգ|Տվյալների բազա|Համակարգչային ցանց|Պլատոն|Արիստոտել|Հովհաննես Թումանյան|Արամ Խաչատրյան""".split("|")
FILE = Path(__file__).resolve().parent.parent / "data" / "eval" / "articles.json"


def main() -> None:
    known = {a["asked"]: a for a in json.loads(FILE.read_text(encoding="utf-8"))} if FILE.exists() else {}
    with httpx.Client(headers={"User-Agent": "course-notes-retrieval-test/1.0"}, timeout=30) as client:
        for title in TITLES:
            if known.get(title, {}).get("text"):
                continue
            query = {"action": "query", "prop": "extracts", "explaintext": 1, "redirects": 1, "format": "json", "titles": title}
            reply = client.get("https://hy.wikipedia.org/w/api.php", params=query)
            if reply.status_code == 200:
                page = next(iter(reply.json()["query"]["pages"].values()))
                known[title] = {"asked": title, "title": page["title"], "text": page.get("extract", "")}
            print(title, reply.status_code)
            time.sleep(2.5)  # the site blocks fast clients
    FILE.parent.mkdir(parents=True, exist_ok=True)
    FILE.write_text(json.dumps(list(known.values()), ensure_ascii=False), encoding="utf-8")


main()
