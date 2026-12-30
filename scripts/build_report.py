"""Turn the two reports in docs/ into PDF files. Run: uv run --with markdown python scripts/build_report.py"""

import io
import sys
from pathlib import Path

import markdown
import pymupdf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from agents.render import _make_armenian_copyable  # noqa: E402

CSS = """
body { font-family: sans-serif; font-size: 9pt; line-height: 1.3; color: #1f2933; }
h1 { font-size: 16pt; color: #14365d; margin: 0 0 4pt 0; }
h2 { font-size: 12pt; color: #14365d; margin: 9pt 0 3pt 0; }
div.page { page-break-before: always; }
h3 { font-size: 10pt; margin: 6pt 0 2pt 0; }
p, li { margin: 0 0 4pt 0; }
pre, code { font-family: monospace; font-size: 7.5pt; }
table { border-collapse: collapse; margin: 3pt 0 6pt 0; }
td, th { border: 0.5pt solid #9fb3c8; padding: 2pt 4pt; font-size: 8pt; text-align: left; }
"""

for name in ("Teaching_Bot_Homework_Report", "Notes_Search_Report"):
    text = (ROOT / f"docs/{name}.md").read_text(encoding="utf-8")
    html = markdown.markdown(text, extensions=["tables", "fenced_code"])
    story, buffer = pymupdf.Story(html=html, user_css=CSS), io.BytesIO()
    writer, page, more, count = pymupdf.DocumentWriter(buffer), pymupdf.paper_rect("a4"), 1, 0
    while more:
        device = writer.begin_page(page)
        more, _ = story.place(page + (50, 45, -50, -45))
        story.draw(device)
        writer.end_page()
        count += 1
    writer.close()
    (ROOT / f"docs/{name}.pdf").write_bytes(_make_armenian_copyable(buffer.getvalue()))
    print(f"docs/{name}.pdf: {count} pages")
