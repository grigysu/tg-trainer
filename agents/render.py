"""Turns a package into Markdown, PDF, a Telegram preview and an email body."""

from __future__ import annotations

import io
import re
from datetime import datetime
from html import escape

import pymupdf

from agents.state import LANGUAGES, Package
from agents.texts import t

LABELS = {
    "en": {
        "audience": "Audience", "duration": "Duration", "min": "min", "source_file": "Slides",
        "summary": "Summary", "concepts": "Main concepts", "prerequisites": "Prerequisites",
        "objectives": "Learning objectives", "timeline": "Timed plan", "teacher": "Teacher", "students": "Students",
        "exercises": "Exercises", "task": "Task", "answer": "Answer", "links": "Useful links", "slide": "slide",
        "slides": "slides", "sources": "Source check", "notes": "Notes", "no_links": "No links were found.",
        "introduction": "introduction", "explanation": "explanation", "example": "example", "exercise": "exercise",
        "discussion": "discussion", "recap": "recap", "from_slides": "from the slides", "from_web": "from the web",
        "general knowledge": "general knowledge", "not confirmed": "not confirmed, check before class",
        "hello": "Dear colleague,", "bye": "Kind regards,",
    },
    "hy": {
        "audience": "Լսարան", "duration": "Տևողություն", "min": "րոպե", "source_file": "Սլայդներ",
        "summary": "Համառոտ բովանդակություն", "concepts": "Հիմնական հասկացություններ",
        "prerequisites": "Անհրաժեշտ նախնական գիտելիքներ", "objectives": "Ուսումնական նպատակներ",
        "timeline": "Դասի ընթացքը", "teacher": "Դասախոս", "students": "Ուսանողներ", "exercises": "Վարժություններ",
        "task": "Առաջադրանք", "answer": "Պատասխան", "links": "Օգտակար հղումներ", "slide": "սլայդ", "slides": "սլայդներ",
        "sources": "Աղբյուրների ստուգում", "notes": "Նշումներ", "no_links": "Հղումներ չեն գտնվել։",
        "introduction": "ներածություն", "explanation": "բացատրություն", "example": "օրինակ", "exercise": "վարժություն",
        "discussion": "քննարկում", "recap": "ամփոփում", "from_slides": "սլայդներից", "from_web": "համացանցից",
        "general knowledge": "ընդհանուր գիտելիք", "not confirmed": "չի հաստատվել, ստուգեք դասից առաջ",
        "hello": "Հարգելի՛ գործընկեր,", "bye": "Հարգանքով՝",
    },
}

CSS = """
body { font-family: sans-serif; font-size: 10pt; line-height: 1.35; color: #1f2933; }
h1 { font-size: 18pt; color: #14365d; margin: 0 0 4pt 0; }
h2 { font-size: 12.5pt; color: #14365d; margin: 12pt 0 3pt 0; }
p { margin: 0 0 4pt 0; }
li { margin: 0 0 3pt 0; }
.meta { color: #52606d; }
.time { color: #14365d; font-weight: bold; }
.small { font-size: 8.5pt; color: #52606d; }
.hy { font-family: serif; }
"""


def slide_refs(numbers: list[int], words: dict) -> str:
    """[4, 5, 6, 9] becomes 'slides 4-6, 9'."""
    if not numbers:
        return ""
    runs: list[list[int]] = []
    for n in sorted(numbers):
        if runs and n == runs[-1][-1] + 1:
            runs[-1].append(n)
        else:
            runs.append([n])
    text = ", ".join(str(r[0]) if len(r) == 1 else f"{r[0]}-{r[-1]}" for r in runs)
    return f"{words['slide'] if len(numbers) == 1 else words['slides']} {text}"


def timeline(content: dict) -> list[tuple[str, dict]]:
    """Segments with their clock: ('0-5', segment), ('5-15', segment), ..."""
    rows, start = [], 0
    for segment in content["segments"]:
        rows.append((f"{start}-{start + segment['minutes']}", segment))
        start += segment["minutes"]
    return rows


def _source_label(row: dict, words: dict) -> str:
    if row["source"] == "slides":
        return f"{words['from_slides']}: {slide_refs(row['slides'], words)}"
    if row["source"] == "web":
        return f"{words['from_web']}: {row['url']}"
    return words[row["source"]]


# ---------------------------------------------------------------- Markdown


def to_markdown(package: Package) -> str:
    return "\n\n---\n\n".join(_markdown(package, lang, content) for lang, content in package.versions()) + "\n"


def _markdown(package: Package, lang: str, content: dict) -> str:
    w, request = LABELS[lang], package.request

    def refs(item: dict) -> str:
        text = slide_refs(item["slides"], w)
        return f" *({text})*" if text else ""

    out = [
        f"# {content['title']}",
        f"**{w['audience']}:** {request.audience}  \n**{w['duration']}:** {request.minutes} {w['min']}  \n"
        f"**{w['source_file']}:** {package.deck_name} ({package.slide_count})",
        f"## {w['summary']}\n\n{content['summary']}",
        f"## {w['objectives']}\n\n" + "\n".join(f"- {o['text']}{refs(o)}" for o in content["objectives"]),
        f"## {w['concepts']}\n\n"
        + "\n".join(f"- **{c['name']}:** {c['explanation']}{refs(c)}" for c in content["concepts"]),
        f"## {w['prerequisites']}\n\n" + "\n".join(f"- {p}" for p in content["prerequisites"]),
        f"## {w['timeline']}",
    ]
    for clock, s in timeline(content):
        out.append(
            f"### {clock} {w['min']} · {s['title']}\n\n*{w[s['kind']]}*{refs(s)}\n\n"
            f"- **{w['teacher']}:** {s['teacher']}\n- **{w['students']}:** {s['students']}"
        )
    out.append(f"## {w['exercises']}")
    for i, e in enumerate(content["exercises"], start=1):
        out.append(f"**{i}. {e['title']}**{refs(e)}\n\n{w['task']}: {e['task']}\n\n{w['answer']}: {e['answer']}")
    links = "\n".join(f"{i}. [{x['title']}]({x['url']}): {x['why']}" for i, x in enumerate(content["links"], start=1))
    out.append(f"## {w['links']}\n\n{links or w['no_links']}")
    out.append(
        f"## {w['sources']}\n\n"
        + "\n".join(f"- {g['claim']} **[{_source_label(g, w)}]**" for g in content["grounding"])
    )
    if package.warnings:
        out.append(f"## {w['notes']}\n\n" + "\n".join(f"- {x}" for x in package.warnings))
    return "\n\n".join(out)


# --------------------------------------------------------------------- PDF


def to_pdf(package: Package) -> bytes:
    body = '<div style="page-break-before: always"></div>'.join(
        f'<div class="{lang}">{_html(package, lang, content)}</div>' for lang, content in package.versions()
    )
    story = pymupdf.Story(html=f"<body>{body}</body>", user_css=CSS)
    buffer = io.BytesIO()
    writer = pymupdf.DocumentWriter(buffer)
    page = pymupdf.paper_rect("a4")
    more = 1
    while more:
        device = writer.begin_page(page)
        more, _ = story.place(page + (50, 50, -50, -50))
        story.draw(device)
        writer.end_page()
    writer.close()
    return _make_armenian_copyable(buffer.getvalue())


def _make_armenian_copyable(pdf: bytes) -> bytes:
    """MuPDF's Armenian font draws "ու" as one glyph (0x4F) and forgets to say which letters it is.

    The page looks right without this, but search and copied text would show "O" instead of "ու".
    """
    with pymupdf.open(stream=pdf) as doc:
        for xref in range(1, doc.xref_length()):
            kind, target = doc.xref_get_key(xref, "ToUnicode")
            if kind == "xref" and "Armenian" in doc.xref_get_key(xref, "BaseFont")[1]:
                map_xref = int(target.split()[0])
                table = doc.xref_stream(map_xref)
                table = table.replace(b"endcmap", b"1 beginbfchar\n<004f> <05780582>\nendbfchar\nendcmap", 1)
                doc.update_stream(map_xref, table)
        return doc.tobytes(garbage=3, deflate=True)


def _html(package: Package, lang: str, content: dict) -> str:
    w, request, e = LABELS[lang], package.request, escape

    def refs(item: dict) -> str:
        text = slide_refs(item["slides"], w)
        return f' <span class="small">({text})</span>' if text else ""

    def section(title: str, inner: str) -> str:
        return f"<h2>{w[title]}</h2>{inner}"

    def bullets(items: list[str], tag: str = "ul") -> str:
        return f"<{tag}>" + "".join(f"<li>{x}</li>" for x in items) + f"</{tag}>"

    parts = [
        f"<h1>{e(content['title'])}</h1>",
        f'<p class="meta">{w["duration"]}: {request.minutes} {w["min"]}<br/>{w["audience"]}: {e(request.audience)}<br/>'
        f"{w['source_file']}: {e(package.deck_name)} ({package.slide_count})</p>",
        section("summary", f"<p>{e(content['summary'])}</p>"),
        section("objectives", bullets([e(o["text"]) + refs(o) for o in content["objectives"]])),
        section(
            "concepts",
            bullets([f"<b>{e(c['name'])}:</b> {e(c['explanation'])}{refs(c)}" for c in content["concepts"]]),
        ),
        section("prerequisites", bullets([e(p) for p in content["prerequisites"]])),
        section(
            "timeline",
            "".join(
                f'<p><span class="time">{clock} {w["min"]}</span> <b>{e(s["title"])}</b> '
                f'<span class="small">{w[s["kind"]]}</span>{refs(s)}<br/>'
                f"<b>{w['teacher']}:</b> {e(s['teacher'])}<br/><b>{w['students']}:</b> {e(s['students'])}</p>"
                for clock, s in timeline(content)
            ),
        ),
        section(
            "exercises",
            "".join(
                f"<p><b>{i}. {e(x['title'])}</b>{refs(x)}<br/><b>{w['task']}:</b> {e(x['task'])}<br/>"
                f"<b>{w['answer']}:</b> {e(x['answer'])}</p>"
                for i, x in enumerate(content["exercises"], start=1)
            ),
        ),
        section(
            "links",
            bullets(
                [
                    f'<a href="{e(x["url"])}">{e(x["title"])}</a><br/>{e(x["why"])}<br/>'
                    f'<span class="small">{e(x["url"])}</span>'
                    for x in content["links"]
                ],
                "ol",
            )
            if content["links"]
            else f"<p>{w['no_links']}</p>",
        ),
        section(
            "sources",
            bullets(
                [f'{e(g["claim"])} <span class="small">[{e(_source_label(g, w))}]</span>' for g in content["grounding"]]
            ),
        ),
    ]
    if package.warnings:
        parts.append(section("notes", bullets([e(x) for x in package.warnings])))
    return "".join(parts)


# ------------------------------------------------------- Telegram and email


def email_text(package: Package, sender: str) -> tuple[str, str]:
    """Subject and body. For a bilingual package the Armenian text follows the English one."""
    versions = package.versions()
    bodies = []
    for lang, content in versions:
        w = LABELS[lang]
        bodies.append("\n\n".join([w["hello"], *content["email_body"], f"{w['bye']}\n{sender}"]))
    return versions[0][1]["email_subject"], "\n\n----------\n\n".join(bodies)


def preview(package: Package) -> list[str]:
    """Telegram messages in HTML. The full text is in the attached files."""
    lang, content = package.versions()[0]
    w, request, e = LABELS[lang], package.request, escape

    def refs(item: dict) -> str:
        text = slide_refs(item["slides"], w)
        return f" <i>({text})</i>" if text else ""

    blocks = [
        f"<b>{e(content['title'])}</b>\n{request.minutes} {w['min']} · {e(request.audience)} · {LANGUAGES[request.language]}",
        f"<b>{w['objectives']}</b>\n" + "\n".join(f"• {e(o['text'])}" for o in content["objectives"]),
        f"<b>{w['timeline']}</b>\n"
        + "\n".join(f"<code>{clock:>7}</code> {e(s['title'])}{refs(s)}" for clock, s in timeline(content)),
        f"<b>{w['exercises']}</b>\n" + "\n".join(f"• {e(x['title'])}: {e(x['task'])}" for x in content["exercises"]),
        links_text(content["links"], lang),
    ]
    if package.warnings:
        blocks.append(f"⚠️ <b>{w['notes']}</b>\n" + "\n".join(f"• {e(x)}" for x in package.warnings))
    return join_blocks(blocks)


def links_text(links: list[dict], lang: str = "en") -> str:
    w = LABELS[lang]
    if not links:
        return f"<b>{w['links']}</b>\n{w['no_links']}"
    rows = [f'{i}. <a href="{escape(x["url"])}">{escape(x["title"])}</a>\n{escape(x["why"])}' for i, x in enumerate(links, 1)]
    return f"<b>{w['links']}</b>\n" + "\n".join(rows)


def email_preview(package: Package, sender: str) -> str:
    subject, body = email_text(package, sender)
    to = escape(package.request.email or "no address yet")
    return (
        f"📧 <b>Email preview</b>\n<b>To:</b> {to}\n<b>Subject:</b> {escape(subject)}\n"
        f"<b>Attachments:</b> {file_stem(package)}.pdf, {file_stem(package)}.md\n\n{escape(body[:3000])}"
    )


def join_blocks(blocks: list[str], limit: int = 3900) -> list[str]:
    """Join blocks into as few messages as Telegram's 4096-character limit allows."""
    messages = [""]
    for block in blocks:
        if messages[-1] and len(messages[-1]) + len(block) + 2 > limit:
            messages.append("")
        messages[-1] += ("\n\n" if messages[-1] else "") + fit(block, limit)
    return messages


def file_stem(package: Package) -> str:
    words = "".join(c if c.isascii() and c.isalnum() else " " for c in package.content["title"].lower()).split()
    return "lesson-plan-" + ("-".join(words)[:40].strip("-") or "package")


# ----------------------------------------------------------- course notes


GREEK = dict(zip(
    "alpha beta gamma delta epsilon varepsilon theta lambda mu nu pi rho sigma tau phi varphi psi omega Delta Lambda Phi Psi Omega".split(),
    "α β γ δ ε ε θ λ μ ν π ρ σ τ φ φ ψ ω Δ Λ Φ Ψ Ω".split(),
))
SIGNS = {**GREEK, "partial": "∂", "nabla": "∇", "int": "∫", "sum": "Σ", "cdot": "·", "times": "×", "sqrt": "sqrt", "infty": "∞", "neq": "≠", "approx": "≈"}


def plain_formulas(text: str) -> str:
    """Telegram cannot show LaTeX. The model is told not to write it, but sometimes does."""
    if "\\" not in text and "$" not in text:
        return text
    for _ in range(4):  # fractions inside fractions
        text = re.sub(r"\\[td]?frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}", r"(\1)/(\2)", text)
        text = re.sub(r"\\sqrt\s*\{([^{}]*)\}", r"sqrt(\1)", text)
        text = re.sub(r"\\(?:vec|mathbf|mathrm|text|bar|hat)\s*\{([^{}]*)\}", r"\1", text)
        text = re.sub(r"([_^])\{([^{}\\]*)\}", r"\1\2", text)
    text = re.sub(r"\\(?:begin|end)\{\w*\}", "", text)
    text = re.sub(r"\\([A-Za-z]+)", lambda m: SIGNS.get(m[1], "" if m[1] in {"left", "right", "quad"} else m[1]), text)
    return re.sub(r"\$+|\\+", "", text.replace("\\\\", "\n")).strip()


def local_time(date: str) -> str:
    return datetime.fromisoformat(date).astimezone().strftime("%d.%m, %H:%M")


def notes_answer(reply, language: str = "", chats: dict[int, str] | None = None) -> str:
    """The answer with the places it comes from: chat, chapter and message.

    A press on a message opens it in its chat. Small groups have no links, so there the time says where to look.
    """
    places: dict[tuple[int, str], list[str]] = {}
    times: dict[tuple[int, str], str] = {}
    for found in reply.sources:
        name = ", ".join(x for x in (found.post.name, found.place) if x) or ("message" if found.section else found.post.title)
        name = f'<a href="{found.post.link}">{escape(name)}</a>' if found.post.link else escape(name)
        name += f" ({t(language, 'unreadable')})" if found.post.described else ""
        place = found.post.chat_id, found.section
        if not found.post.link:
            times[place] = min(times.get(place, found.post.date), found.post.date)
        listed = places.setdefault(place, [])
        if name not in listed:
            listed.append(name)
    lines = []
    for (chat, title), names in places.items():
        where = " › ".join(escape(x.rstrip(" :.։")) for x in ((chats or {}).get(chat, ""), title) if x)
        when = f" ({local_time(times[chat, title])})" if (chat, title) in times else ""
        lines.append(f"• {where}{': ' if where else ''}{', '.join(names)}{when}")
    sources = "\n".join(lines)
    if reply.text:
        return fit(f"{escape(plain_formulas(reply.text)[:3000])}\n\n<b>{t(language, 'from_notes')}</b>\n{sources or '• ' + t(language, 'from_topics')}")
    if not sources:
        return t(language, "nothing")
    return fit(f"{t(language, 'closest')}\n{sources}")


def fit(text: str, limit: int = 4000) -> str:
    """Cuts between lines, because Telegram refuses a long message and one with half a tag."""
    return text if len(text) <= limit else text[: max(text.rfind("\n", 0, limit), 0)] + "\n…"


def chat_list(infos: list, language: str = "") -> str:
    """What each chat contains. The buttons below switch them on and off."""
    if not infos:
        return t(language, "chats_none")
    blocks = [t(language, "chats_head")]
    for info in infos:
        counts = [t(language, f"kind_{kind}", count=n) for kind, n in sorted(info.kinds.items())] or [t(language, "nothing_yet")]
        counts += [t(language, "last_on", date=info.last[:10])] if info.last else []
        lines = [f"{'⬜' if info.hidden else '✅'} <b>{escape(info.title)}</b>", f"    {', '.join(counts)}"]
        lines += [f"    • {escape(name)}" for name in info.topics[:5]]
        if len(info.topics) > 5:
            lines.append("    " + t(language, "and_more", count=len(info.topics) - 5))
        blocks.append("\n".join(lines))
    listed = fit("\n\n".join(blocks), 3700)
    return f"{listed}\n\n{t(language, 'chats_foot')}"


def notes_overview(infos: list, left: int, unreadable: int, model_is_on: bool, language: str = "") -> str:
    """What the bot is doing now, and one short block for each chat. The titles open with a button."""
    now = t(language, "notes_done") if not left else t(language, "notes_reading" if model_is_on else "notes_paused", count=left)
    blocks = [f"{t(language, 'notes_head')}\n{now}" + (f"\n{t(language, 'notes_pictures', count=unreadable)}" if unreadable else "")]
    for info in infos:
        lines = [f"<b>{escape(info.title)}</b>" + (f" ({t(language, 'notes_off_for_you')})" if info.hidden else "")]
        lines.append(t(language, "notes_count", notes=sum(info.kinds.values()), posts=info.posts))
        if info.newest:
            lines.append(t(language, "notes_last", date=local_time(info.newest)))
        if info.failed:
            lines.append(t(language, "notes_failed", count=info.failed))
        blocks.append("\n".join(lines))
    return fit("\n\n".join([*blocks, t(language, "notes_press")]))


def chat_titles(title: str, topics: list, failed: int, failures: list, has_links: bool, language: str = "") -> str:
    """The titles of one chat in the order of the course, each with the number of its posts."""
    lines = [f"<b>{escape(title)}</b>", ""]
    lines += [f"• {escape(x.name)} ({x.posts}){' 🆕' if x.is_new else ''}" for x in topics] or [t(language, "no_titles")]
    if failures:
        lines += ["", t(language, "notes_failed", count=failed)]
        lines += [f"• {escape(p.title)}: {escape(p.reason)}" for p in failures]
    listed = fit("\n".join(lines), 3500)
    return listed if has_links else f"{listed}\n\n<i>{t(language, 'links_hint')}</i>"
