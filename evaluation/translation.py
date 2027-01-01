"""How well does a model translate physics from English into Armenian?

It translates 14 sentences, for which the text of Google Translate is known, and 12 quiz questions with
their answers. It counts the words that are not in the dictionary (they still have to be looked at, because
real loanwords are missing in it), compares with Google (chrF, 100 = the same letters) and measures the time.

Run: python evaluation/translation.py PORT [--show] [--background]     for a llama-server that is already running
With --background the model is told that the text is about physics.
"""

import asyncio
import re
import sys
import time
from collections import Counter
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tools.spelling import Spelling, armenian_words  # noqa: E402

SENTENCES = [  # English, and what Google Translate made of it on 30 December 2026
    ("Why do the Galilean transformation formulas fail to satisfy the requirements of the theory of relativity?",
     "Ինչո՞ւ Գալիլեյի ձևափոխության բանաձևերը չեն բավարարում հարաբերականության տեսության պահանջները։"),
    ("They do not leave the intervals between events invariant.",
     "Դրանք ինվարիանտ չեն պահպանում իրադարձությունների միջև եղած ինտերվալները։"),
    ("What happens to the Lorentz transformation formulas in the limit where c approaches infinity?",
     "Ի՞նչ են դառնում Լորենցի ձևափոխության բանաձևերը այն սահմանային դեպքում, երբ c-ն ձգտում է անվերջության։"),
    ("They transition into the Galilean transformations.",
     "Դրանք վերածվում են Գալիլեյի ձևափոխությունների։"),
    ("Why must the field equations be linear differential equations?",
     "Ինչո՞ւ դաշտի հավասարումները պետք է լինեն գծային դիֆերենցիալ հավասարումներ։"),
    ("Because the electromagnetic field obeys the principle of superposition.",
     "Քանի որ էլեկտրամագնիսական դաշտը ենթարկվում է սուպերպոզիցիայի սկզբունքին։"),
    ("What is the special property of Brewster's angle regarding the reflected ray?",
     "Ո՞րն է Բրյուստերի անկյան առանձնահատկությունը անդրադարձած ճառագայթի համար։"),
    ("The reflected ray is polarized.",
     "Անդրադարձած ճառագայթը բևեռացված է։"),
    ("The reflected ray is scattered.",
     "Անդրադարձած ճառագայթը ցրվում է։"),
    ("What is the primary challenge in measuring light pressure in a vacuum?",
     "Ո՞րն է վակուումում լույսի ճնշումը չափելու հիմնական դժվարությունը։"),
    ("Convection currents and the radiometric effect",
     "Կոնվեկցիոն հոսանքները և ռադիոմետրիկ էֆեկտը։"),
    ("What is the direction of the Poynting vector?",
     "Ո՞րն է Պոյնտինգի վեկտորի ուղղությունը։"),
    ("It is perpendicular to the vectors E and H.",
     "Այն ուղղահայաց է E և H վեկտորներին։"),
    ("How does the proper time of a moving object compare with the time of a system at rest?",
     "Ինչպե՞ս է շարժվող օբյեկտի սեփական ժամանակը համեմատվում դադարի վիճակում գտնվող համակարգի ժամանակի հետ։"),
]
QUIZ = [  # written by Gemma in English from the notes
    ("What is the formula for the interval s12 between two events?",
     ["s12 = [c^2(t2-t1)^2 - (x2-x1)^2 - (y2-y1)^2 - (z2-z1)^2]^1/2", "s12 = [c^2(t2-t1)^2 + (x2-x1)^2 + (y2-y1)^2 + (z2-z1)^2]^1/2", "s12 = [c^2(t2-t1)^2 - (x2-x1)^2 + (y2-y1)^2 - (z2-z1)^2]^1/2", "s12 = [c^2(t2-t1)^2 - (x2-x1)^2 - (y2-y1)^2 - (z2-z1)^2]^2"]),
    ("What is the formula for the infinitesimal interval ds between two infinitely close events?",
     ["ds^2 = c^2dt^2 - dx^2 - dy^2 - dz^2", "ds^2 = c^2dt^2 + dx^2 + dy^2 + dz^2", "ds^2 = c^2dt^2 - (dx^2 + dy^2 + dz^2)^2", "ds^2 = c^2dt^2 - dx^2 - dy^2 + dz^2"]),
    ("Why do the Galilean transformation formulas fail to satisfy the requirements of the theory of relativity?",
     ["They do not leave the intervals between events invariant.", "They do not account for the constant speed of light.", "They only apply to objects moving at relativistic speeds.", "They fail to maintain the independence of the y and z coordinates."]),
    ("What happens to the Lorentz transformation formulas in the limit where c approaches infinity?",
     ["They transition into the Galilean transformations.", "They become identical to the equations of classical mechanics.", "They result in the invariance of the spacetime interval.", "They simplify into the equations for constant velocity."]),
    ("Why must the field equations be linear differential equations?",
     ["Because the electromagnetic field obeys the principle of superposition.", "Because the action S_f must be a scalar quantity.", "Because the action S_f must be quadratic in the field.", "Because the action S_f cannot include field potentials."]),
    ("What form must the expression under the integral for the action S_f take?",
     ["It must be a scalar, specifically the product F_ik F^ik.", "It must be a linear function of the electromagnetic field tensor.", "It must be a function of the field potentials.", "It must be a quadratic expression of the field's components."]),
    ("Under what condition do the standard laws of reflection and refraction apply?",
     ["The second medium is transparent and sin phi < sqrt(epsilon2/epsilon1)", "The first medium must be perfectly opaque", "The incident wave must have a very high amplitude", "The frequency of the wave must be a multiple of the atomic frequency"]),
    ("What is the relationship between the incident and reflected angles of light?",
     ["phi1 = phi2", "n1 sin phi = n2 sin phi2", "phi1 = -phi2", "phi1 = phi2 / 2"]),
    ("What is the special property of Brewster's angle regarding the reflected ray?",
     ["The reflected ray is polarized.", "The reflected ray is unpolarized.", "The reflected ray is scattered.", "The reflected ray is refracted."]),
    ("What is the physical interpretation of Brewster's law?",
     ["The electric field of the reflected light is perpendicular to the plane of incidence.", "The electric field of the reflected light is parallel to the plane of incidence.", "The electric field of the reflected light is always vertical.", "The electric field of the reflected light is always horizontal."]),
    ("What is the primary challenge in measuring light pressure in a vacuum?",
     ["Convection currents and the radiometric effect", "The extremely low speed of light particles", "The lack of reflective surfaces on the wings", "The high temperature of the vacuum chamber"]),
    ("How did P.N. Lebedev account for the radiometric effect in his experiments?",
     ["By using a carefully designed experimental technique", "By cooling the mirror wings to absolute zero", "By increasing the intensity of the light source", "By using a much larger reflective surface area"]),
]
PROMPT = "Translate the following text into Armenian. Note that you must ONLY output the translated result without any additional explanation:\n\n"


BACKGROUND = """[Background Information]
Exam questions for university students in physics: theory of relativity, electrodynamics and optics.

Please translate the following text into Armenian, taking the provided background information into account. \
Use the correct Armenian terms of physics and ONLY output the translated result:

[Source Text]
"""


def chrf(text: str, reference: str) -> float:
    """Shared groups of 1 to 6 letters; recall counts twice as much as precision."""
    precision = recall = 0.0
    for n in range(1, 7):
        a, b = (Counter(x[i : i + n] for i in range(len(x) - n + 1)) for x in (text, reference))
        shared = sum((a & b).values())
        precision += shared / max(1, sum(a.values())) / 6
        recall += shared / max(1, sum(b.values())) / 6
    return 100 * 5 * precision * recall / max(1e-9, 4 * precision + recall)


async def main(port: str, show: bool, background: bool) -> None:
    spelling, tokens = Spelling(), 0
    questions = ["\n".join([question, *(f"{n}) {answer}" for n, answer in enumerate(answers, start=1))]) for question, answers in QUIZ]
    async with httpx.AsyncClient(timeout=600) as client:

        async def translate(text: str) -> str:
            nonlocal tokens
            body = {"messages": [{"role": "user", "content": (BACKGROUND if background else PROMPT) + text}], "temperature": 0, "max_tokens": 900, "chat_template_kwargs": {"enable_thinking": False}}
            reply = (await client.post(f"http://127.0.0.1:{port}/v1/chat/completions", json=body)).json()
            tokens += reply["usage"]["completion_tokens"]
            return re.sub(r"\$", "", reply["choices"][0]["message"]["content"]).strip()

        start = time.time()
        sentences = [await translate(english) for english, _ in SENTENCES]
        middle = time.time()
        quiz = [await translate(question) for question in questions]
        end = time.time()
    close = sum(chrf(a, google) for a, (_, google) in zip(sentences, SENTENCES)) / len(SENTENCES)
    print(f"{(end - middle) / len(QUIZ):.1f} s for a quiz question, {tokens / (end - start):.0f} tokens/s, chrF with Google {close:.0f}")
    for name, texts in (("sentences", sentences), ("quiz", quiz)):
        words = armenian_words(" ".join(texts))
        unknown = spelling.unknown(" ".join(texts))
        print(f"{name}: {len(unknown)} of {len(words)} words are not in the dictionary: {', '.join(unknown)}")
    if show:
        print("\n".join(sentences), *quiz, sep="\n\n")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "8080", "--show" in sys.argv, "--background" in sys.argv))
