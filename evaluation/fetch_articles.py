"""Gets Armenian Wikipedia articles and keeps them in data/eval (not in git).

articles.json is for compare_search.py and ablation.py. make_loanwords.py also uses physics_articles.json.
Text: Armenian Wikipedia, CC BY-SA. Run: python evaluation/fetch_articles.py  (about three minutes)
"""

import json
import time
from pathlib import Path

import httpx

TITLES = """Ֆոտոսինթեզ|Քլորոֆիլ|Միտոքոնդրիում|Դեզօքսիռիբոնուկլեինաթթու|Բջիջ|Էվոլյուցիա|Սիրտ|Ինսուլին|Վիրուս|Հակաբիոտիկներ|Լուսին|Արև|Սև խոռոչ|Գրավիտացիա|Պարբերական համակարգ|Ջուր|Թթու|Հրաբուխ|Երկրաշարժ|Մթնոլորտ|Մեծ Հայք|Տիգրան Մեծ|Ավարայրի ճակատամարտ|Մեսրոպ Մաշտոց|Կիլիկիայի հայկական թագավորություն|Ֆրանսիական հեղափոխություն|Առաջին համաշխարհային պատերազմ|Գնաճ|Համախառն ներքին արդյունք|Պյութագորասի թեորեմ|Ածանցյալ|Մատրից (մաթեմատիկա)|Հավանականություն|Արհեստական բանականություն|Մեքենայական ուսուցում|Նեյրոնային ցանց|Օպերացիոն համակարգ|Տվյալների բազա|Համակարգչային ցանց|Պլատոն|Արիստոտել|Հովհաննես Թումանյան|Արամ Խաչատրյան""".split("|")
PHYSICS = """Լույս|Օպտիկա|Լույսի բևեռացում|Էլեկտրամագնիսական ալիքներ|Մաքսվելի հավասարումներ|Լույսի բեկում|Լույսի անդրադարձում|Դիֆրակցիա|Ինտերֆերենցիա|Ալիք|Էլեկտրամագնիսական ճառագայթում|Երկրաչափական օպտիկա|Լույսի ճնշում|Կանգուն ալիք|Բեկման ցուցիչ|Լրիվ ներքին անդրադարձում|Ֆերմայի սկզբունք""".split("|")
FOLDER = Path(__file__).resolve().parent.parent / "data" / "eval"


def fetch(titles: list[str], file: Path) -> None:
    known = {a["asked"]: a for a in json.loads(file.read_text(encoding="utf-8"))} if file.exists() else {}
    with httpx.Client(headers={"User-Agent": "course-notes-retrieval-test/1.0"}, timeout=30) as client:
        for title in titles:
            if known.get(title, {}).get("text"):
                continue
            query = {"action": "query", "prop": "extracts", "explaintext": 1, "redirects": 1, "format": "json", "titles": title}
            reply = client.get("https://hy.wikipedia.org/w/api.php", params=query)
            if reply.status_code == 200:
                page = next(iter(reply.json()["query"]["pages"].values()))
                known[title] = {"asked": title, "title": page["title"], "text": page.get("extract", "")}
            print(title, reply.status_code)
            time.sleep(2.5)  # the site blocks fast clients
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps(list(known.values()), ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    fetch(TITLES, FOLDER / "articles.json")
    fetch(PHYSICS, FOLDER / "physics_articles.json")
