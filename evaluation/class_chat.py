"""A made-up class chat: no titles, small talk, replies, Armenian in Latin letters and a PDF.

The real model sorts it and answers questions. Answers are checked for a word that must be in
them; questions without an answer in the chat must be refused.
Run: python evaluation/class_chat.py  (needs the model server and the embedding server)
"""

import asyncio
import re
import sys
import tempfile
import time
from pathlib import Path

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agents.librarian import Librarian  # noqa: E402
from config import load_settings  # noqa: E402
from llm_backend import LocalLLM  # noqa: E402
from tools.embeddings import Embedder  # noqa: E402
from tools.notes import NoteStore, sort_post  # noqa: E402

CHAT = -100777
PDF = [
    "<h2>Դաս 3. Խնդրի լուծման ալգորիթմներ</h2><p>Երկուական որոնումը աշխատում է միայն դասավորված զանգվածի վրա։ Ամեն քայլին այն կիսում է որոնման տիրույթը, ուստի բարդությունը O(log n) է։</p>",
    "<h2>Տեսակավորում</h2><p>Պղպջակային տեսակավորումը համեմատում է հարևան տարրերը և փոխում նրանց տեղերը։ Վատագույն դեպքում այն կատարում է n² քայլ։ Արագ տեսակավորումը միջինում կատարում է n log n քայլ, բայց վատագույն դեպքում նույնպես n²։</p>",
    "<h2>Գրաֆներ</h2><p>Լայնությամբ որոնումը գտնում է ամենակարճ ճանապարհը չկշռված գրաֆում։ Կշռված գրաֆների համար օգտագործում են Դեյկստրայի ալգորիթմը, եթե կշիռները բացասական չեն։</p>",
]
CHATTER, NOTE = False, True
MESSAGES = [  # text, number of the message it answers, should it be kept
    ("Բարև բոլորին 👋", 0, CHATTER), ("Ժողովուրդ, երբ ա առաջին միջանկյալը?", 0, NOTE), ("նոյեմբերի 14-ին, 305 լսարանում", 2, NOTE),
    ("shat mersi", 0, CHATTER), ("PDF", 0, NOTE), ("Հիշեցի, որ դասախոսն ասաց՝ ռեկուրսիան առանց կանգառի պայմանի լցնում է stack-ը", 0, NOTE),
    ("vaxy das ka?", 0, None), ("chka, dasaxosy hivand a", 7, None),
    ("Տնային 2. իրականացնել հերթ երկու stack-ով, հանձնել մինչև կիրակի", 0, NOTE), ("inch lezvov karanq grenq?", 9, NOTE), ("Python kam C++", 10, NOTE),
    ("😂😂", 0, CHATTER), ("Hash table-ում որոնումը միջինում O(1) է, բայց բախումների դեպքում կարող է դառնալ O(n)", 0, NOTE),
    ("Գրականություն՝ Cormen, Introduction to Algorithms, գլուխ 22", 0, NOTE), ("Եկեք հավաքվենք գրադարանում ժամը 5-ին", 0, None),
    ("Դինամիկ ծրագրավորումը ենթախնդիրների պատասխանները պահում է աղյուսակում, որ նույնը երկու անգամ չհաշվի", 0, NOTE),
    ("Քննությունը գրավոր է՝ 5 հարց, 90 րոպե, նյութերից օգտվել չի կարելի", 0, NOTE), ("lav, ktesnvenq vaxy", 0, CHATTER),
]
QUESTIONS = [  # question, what the answer must contain ("" = it must be refused)
    ("Երբ է միջանկյալ քննությունը և որտեղ", "305"), ("erb a mijankyaly?", "14"), ("When is the midterm and where?", "305"),
    ("Ինչ լեզվով կարելի է գրել տնայինը", "Python"), ("tnayin 2 inch petq a anel", "stack"), ("Մինչև ե՞րբ պետք է հանձնել տնայինը", "կիրակի"),
    ("Ինչու է պետք, որ ռեկուրսիան կանգ առնի", "stack"), ("Ինչքան է տևում քննությունը", "90"), ("Կարո՞ղ եմ քննությանը գիրք բացել", "չի կարելի|չեք կարող|չէ|Ոչ"),
    ("Ո՞ր ալգորիթմն է գտնում ամենակարճ ճանապարհը, երբ ճանապարհները տարբեր երկարություն ունեն", "Դեյկստրա"),
    ("Ո՞ր տեսակավորումն է միջինում ավելի արագ", "Արագ|արագ տես"), ("Ի՞նչ պայման է պետք երկուական որոնման համար", "դասավոր"),
    ("What is dynamic programming good for?", "table"), ("Ո՞րն է hash table-ի վատագույն դեպքը", r"O\(n\)"), ("Ո՞ր գիրքն է պետք կարդալ", "Cormen"),
    ("Ինչի՞ մասին են այս նշումները", "որոնում|ալգորիթմ"),
    ("Ո՞վ է հորինել Python-ը", ""), ("Ի՞նչ գնահատական է պետք անցնելու համար", ""), ("When is the final project due?", ""), ("Ի՞նչ է նեյրոնային ցանցը", ""),
]


async def main() -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        store, llm = NoteStore(Path(folder)), LocalLLM(load_settings())
        embedder = Embedder("http://127.0.0.1:8081/v1", "snowflake-arctic-embed-l-v2.0", "query: ")
        librarian = Librarian(llm, store, None, embedder)
        deck = pymupdf.open()
        for page in PDF:
            deck.new_page().insert_htmlbox(pymupdf.Rect(50, 50, 550, 700), page)
        for number, (text, answers, _) in enumerate(MESSAGES, start=1):
            post = {"chat_id": CHAT, "message_id": number, "date": f"2026-11-{(number + 1) // 2:02}T10:{number:02}:00+00:00"}
            if text == "PDF":
                store.add(**post, kind="file", name="das3.pdf")
                store.save_file(store._post("message_id = ?", number), deck.tobytes())
            else:
                store.add(**post, caption=text, reply_to=answers, **sort_post(text, "", False))
        while await librarian.step():
            pass
        kept = {n: store._post("message_id = ?", n).status == "done" for n in range(1, len(MESSAGES) + 1)}
        clear = [(n, want) for n, (_, _, want) in enumerate(MESSAGES, start=1) if want is not None]
        print(f"Sorting: {sum(kept[n] == want for n, want in clear)} of {len(clear)} right; wrong: {[MESSAGES[n - 1][0] for n, want in clear if kept[n] != want]}")
        right, seconds = {True: 0, False: 0}, []

        async def ask(question: str):
            start = time.time()
            return await librarian.answer(question, {CHAT}), time.time() - start

        replies = []
        for n in range(0, len(QUESTIONS), 2):  # the model server answers two at a time
            replies += await asyncio.gather(*[ask(q) for q, _ in QUESTIONS[n : n + 2]])
        for (question, must), (reply, took) in zip(QUESTIONS, replies):
            seconds.append(took)
            good = re.search(must, reply.text) is not None if must else not reply.text
            right[bool(must)] += good
            print("ok   " if good else "WRONG", question, "->", " ".join(reply.text.split())[:230] or "(refused)")
        answered = sum(bool(m) for _, m in QUESTIONS)
        print(f"Answered right: {right[True]} of {answered}. Refused right: {right[False]} of {len(QUESTIONS) - answered}. {sum(seconds) / len(seconds):.1f} s per question")
        await llm.close()
        await embedder.close()
        store.close()


asyncio.run(main())
