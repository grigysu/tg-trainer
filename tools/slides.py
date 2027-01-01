"""Tool 1: slide parsing and retrieval.

Parsing keeps slide numbers and PDF page numbers, removes repeated footers, and
merges pages that belong to one slide. Beamer decks write one PDF page per bullet,
so a 14-slide lecture can have 39 pages.

Retrieval uses the word index in tools/word_index.py.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator

import pymupdf

from tools.word_index import WordIndex

MAX_PAGES = 200
MIN_DECK_CHARS = 80
CHUNK_CHARS = 900


class SlideError(Exception):
    """The file cannot be used; the message is safe to show to the user."""


@dataclass
class Slide:
    number: int
    pages: list[int]
    title: str
    text: str
    image_only: bool = False


@dataclass
class Deck:
    name: str
    slides: list[Slide]
    page_count: int
    warnings: list[str] = field(default_factory=list)

    @property
    def numbers(self) -> set[int]:
        return {s.number for s in self.slides}

    def as_text(self, numbers: list[int] | None = None) -> str:
        chosen = [s for s in self.slides if numbers is None or s.number in numbers]
        return "\n\n".join(f"[slide {s.number}]\n{s.text or '(image only)'}" for s in chosen)


# ---------------------------------------------------------------- parsing


def parse_slides(path: str | Path, display_name: str | None = None, max_pages: int = MAX_PAGES) -> Deck:
    path = Path(path)
    name = display_name or path.name
    head = path.read_bytes()[:1024]
    if b"%PDF" in head:
        return _parse_pdf(path, name, max_pages)
    if head.startswith(b"PK") and name.lower().endswith(".pptx"):
        return _parse_pptx(path, name, max_pages)
    raise SlideError("This is not a PDF or PPTX file. Please upload lecture slides as PDF or PPTX.")


def _parse_pdf(path: Path, name: str, max_pages: int) -> Deck:
    flags = pymupdf.TEXTFLAGS_TEXT & ~pymupdf.TEXT_PRESERVE_LIGATURES
    try:
        with pymupdf.open(stream=path.read_bytes(), filetype="pdf") as doc:  # not the file itself, which can then be deleted
            if doc.needs_pass:
                raise SlideError("This PDF is protected by a password. Please upload an unlocked copy.")
            if doc.page_count == 0:
                raise SlideError("This PDF has no pages.")
            if doc.page_count > max_pages:
                raise SlideError(f"This PDF has {doc.page_count} pages. The limit is {max_pages}.")
            pages = [_clean_lines(_page_text(p, flags)) for p in doc]
            labels = [p.get_label() for p in doc]
            has_image = [bool(p.get_images()) or len(p.get_drawings()) > 15 for p in doc]
    except SlideError:
        raise
    except Exception as exc:  # PyMuPDF raises several types for damaged files
        raise SlideError("I could not open this PDF. The file looks damaged.") from exc

    pages = _drop_running_lines(pages)
    slides = _merge_overlays(pages, labels, has_image)
    return _finish(name, slides, len(pages))


def _page_text(page: pymupdf.Page, flags: int) -> str:
    """Rebuild lines from word positions, so table rows stay together on one line."""
    rows: list[list[tuple]] = []
    for word in sorted(page.get_text("words", flags=flags), key=lambda w: (w[3], w[0])):
        height = word[3] - word[1]
        if rows and abs(word[3] - rows[-1][0][3]) < 0.3 * height:
            rows[-1].append(word)
        else:
            rows.append([word])
    lines = []
    for row in rows:
        row.sort(key=lambda w: w[0])
        line = row[0][4]
        for left, right in zip(row, row[1:]):
            wide = right[0] - left[2] > 0.9 * (left[3] - left[1])
            line += ("   " if wide else " ") + right[4]  # three spaces mark a table column
        lines.append(line)
    return "\n".join(lines)


def _parse_pptx(path: Path, name: str, max_pages: int) -> Deck:
    from pptx import Presentation
    from pptx.shapes.picture import Picture

    try:
        deck = Presentation(str(path))
    except Exception as exc:
        raise SlideError("I could not open this PPTX. The file looks damaged.") from exc

    if len(deck.slides) > max_pages:
        raise SlideError(f"This PPTX has {len(deck.slides)} slides. The limit is {max_pages}.")
    slides = []
    for i, slide in enumerate(deck.slides, start=1):
        lines: list[str] = []
        title_shape = slide.shapes.title
        title = title_shape.text_frame.text.strip() if title_shape is not None else ""
        if title:
            lines.append(title)
        has_image = False
        for shape in _single_shapes(slide.shapes):
            has_image = has_image or isinstance(shape, Picture)
            if shape.has_text_frame and shape != title_shape:
                lines += [p.text for p in shape.text_frame.paragraphs]
            elif getattr(shape, "has_table", False) and shape.has_table:
                lines += [" | ".join(c.text.strip() for c in row.cells) for row in shape.table.rows]
        lines = _clean_lines("\n".join(lines))
        slides.append(_make_slide(i, [i], lines, has_image))
    return _finish(name, slides, len(slides))


def _single_shapes(shapes) -> Iterator:
    """All shapes, also the ones inside groups."""
    for shape in shapes:
        if hasattr(shape, "shapes"):
            yield from _single_shapes(shape.shapes)
        else:
            yield shape


def _clean_lines(raw: str) -> list[str]:
    lines = []
    for line in raw.splitlines():
        line = re.sub(r"\s{3,}", " | ", line.strip())  # wide gaps are table columns
        line = re.sub(r"\s+", " ", line).strip(" |")
        if line:
            lines.append(line)
    return lines


def _drop_running_lines(pages: list[list[str]]) -> list[list[str]]:
    """Remove headers and footers: edge lines that repeat on most pages."""
    if len(pages) < 4:
        return pages

    def key(line: str) -> str:
        return re.sub(r"\d+", "#", line)

    counts: Counter[str] = Counter()
    for lines in pages:
        counts.update({key(x) for x in lines[:1] + lines[-2:]})
    running = {k for k, n in counts.items() if n >= 0.6 * len(pages)}
    return [
        [x for i, x in enumerate(lines) if not (key(x) in running and (i == 0 or i >= len(lines) - 2))]
        for lines in pages
    ]


def _merge_overlays(pages: list[list[str]], labels: list[str], has_image: list[bool]) -> list[Slide]:
    label_counts = Counter(x for x in labels if x)
    use_labels = any(n > 1 for n in label_counts.values())

    groups: list[list[int]] = []
    for i, lines in enumerate(pages):
        if groups:
            prev = groups[-1][-1]
            if use_labels:
                same = bool(labels[i]) and labels[i] == labels[prev]
            else:
                same = bool(pages[prev]) and set(pages[prev]) <= set(lines)
            if same:
                groups[-1].append(i)
                continue
        groups.append([i])

    slides = []
    for number, group in enumerate(groups, start=1):
        lines = list(pages[group[-1]])
        for i in group[:-1]:  # keep text that a later step replaced
            lines += [x for x in pages[i] if x not in lines]
        slides.append(_make_slide(number, [i + 1 for i in group], lines, any(has_image[i] for i in group)))
    return slides


def _make_slide(number: int, pages: list[int], lines: list[str], has_image: bool) -> Slide:
    title = lines[0] if lines else f"Slide {number}"
    body_chars = sum(len(x) for x in lines[1:])
    return Slide(number, pages, title, "\n".join(lines), image_only=has_image and body_chars < 20)


def _finish(name: str, slides: list[Slide], page_count: int) -> Deck:
    if sum(len(s.text) for s in slides) < MIN_DECK_CHARS:
        raise SlideError(
            "I found almost no text in this file. It may be a scan or pictures only, and I cannot read images."
        )
    warnings = []
    pictures = [str(s.number) for s in slides if s.image_only]
    if pictures:
        warnings.append(f"Slides with only a picture, not read: {', '.join(pictures)}.")
    return Deck(name, slides, page_count, warnings)


# -------------------------------------------------------------- retrieval


@dataclass
class Chunk:
    slide: int
    text: str


class SlideIndex:
    """Word index over slide chunks. `search` returns the best chunk of each slide."""

    def __init__(self, deck: Deck):
        self.chunks = [Chunk(s.number, part) for s in deck.slides for part in _split(s.text)]
        self._index = WordIndex([c.text for c in self.chunks])

    def search(self, query: str, k: int = 3) -> list[tuple[Chunk, float]]:
        best: dict[int, tuple[Chunk, float]] = {}
        for chunk, score in zip(self.chunks, self._index.scores(query)):
            if score > 0 and score > best.get(chunk.slide, (chunk, 0.0))[1]:
                best[chunk.slide] = (chunk, score)
        return sorted(best.values(), key=lambda x: -x[1])[:k]


def _split(text: str) -> list[str]:
    """Split a long slide at line breaks; the title is repeated in every part."""
    if len(text) <= CHUNK_CHARS:
        return [text] if text else []
    title, *rest = text.split("\n")
    parts, current = [], title
    for line in rest:
        if len(current) + len(line) > CHUNK_CHARS and current != title:
            parts.append(current)
            current = title
        current += "\n" + line
    parts.append(current)
    return parts
