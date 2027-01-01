"""Turn the reports in docs/ into PDF files. Run: uv run --with markdown python scripts/build_report.py

The homework report is made with PyMuPDF. The other two have pictures and links, so Chrome or Edge prints them.
"""

import io
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import markdown
import pymupdf

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
sys.path.insert(0, str(ROOT))
from agents.render import _make_armenian_copyable  # noqa: E402

CSS = """
body { font-family: sans-serif; font-size: 9pt; line-height: 1.3; color: #1f2933; }
h1 { font-size: 16pt; color: #14365d; margin: 0 0 4pt 0; }
h2 { font-size: 12pt; color: #14365d; margin: 9pt 0 3pt 0; }
h3 { font-size: 10pt; margin: 6pt 0 2pt 0; }
p, li { margin: 0 0 4pt 0; }
pre, code { font-family: monospace; font-size: 7.5pt; }
table { border-collapse: collapse; margin: 3pt 0 6pt 0; }
td, th { border: 0.5pt solid #9fb3c8; padding: 2pt 4pt; font-size: 8pt; text-align: left; }
"""
PRINTED = """
@page { size: A4; margin: 17mm 18mm 18mm; @bottom-right { content: counter(page); font: 9pt "Segoe UI", sans-serif; color: #777; } }
* { box-sizing: border-box; -webkit-print-color-adjust: exact; }
body { margin: 0; font: 10pt/1.47 "Segoe UI", "Noto Sans Armenian", sans-serif; color: #191919; }
h1 { font-size: 28pt; line-height: 1.1; margin: 0 0 1mm; letter-spacing: -.02em; }
h1 + p { font-size: 13pt; color: #5c5c5c; margin-bottom: 1mm; } h1 + p + p { font-size: 9.5pt; color: #5c5c5c; margin-bottom: 6mm; }
h2 { font-size: 17pt; line-height: 1.2; margin: 7.5mm 0 2.2mm; color: #1559a8; break-after: avoid; }
h3 { font-size: 12.5pt; margin: 6mm 0 1.5mm; break-after: avoid; }
p { margin: 0 0 2.6mm; orphans: 3; widows: 3; } p:has(+ table), p:has(+ pre), p:has(+ ul), h2 + p:has(+ h3) { break-after: avoid; } li { margin-bottom: 1.2mm; } ul, ol { margin: 0 0 3mm; padding-left: 6mm; }
img { width: 100%; margin: 2mm 0 1mm; }
code { font: 9pt Consolas, monospace; background: #f1f3f6; padding: 0 1mm; border-radius: 1mm; }
pre { background: #f4f6f9; border-left: 1mm solid #257de0; border-radius: 1.5mm; padding: 3mm 4mm; margin: 2mm 0 4mm; break-inside: avoid; }
pre code { background: none; padding: 0; font-size: 8.4pt; line-height: 1.5; white-space: pre-wrap; }
table { border-collapse: collapse; width: 100%; margin: 1.5mm 0 4mm; font-size: 9.1pt; line-height: 1.38; break-inside: avoid; }
table:has(tbody tr:nth-child(8)) { break-inside: auto; } tr { break-inside: avoid; }
th { white-space: nowrap; text-align: left; font-weight: 600; color: #1559a8; border-bottom: .5mm solid #257de0; padding: 1.4mm 2mm; vertical-align: bottom; }
td { border-bottom: .25mm solid #dcdfe4; padding: 1.4mm 2mm; vertical-align: top; }
table:has(th:nth-child(6)) td, td:first-child code { white-space: nowrap; }
table:not(:has(th:nth-child(3))) td:first-child { width: 37%; }
a { color: #1559a8; } ol li { font-size: 9.6pt; }
"""


def print_page(html: Path, pdf: Path) -> int:
    """Chrome or Edge without a window. Returns the number of pages."""
    places = [r"C:\Program Files\Google\Chrome\Application\chrome.exe", r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"]
    browser = next((x for x in [shutil.which("google-chrome"), shutil.which("chromium"), *places] if x and Path(x).exists()), None)
    if browser is None:
        raise SystemExit("Chrome or Edge is needed for this report.")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
        subprocess.run(
            [browser, "--headless", "--disable-gpu", "--no-first-run", f"--user-data-dir={profile}", "--no-pdf-header-footer", f"--print-to-pdf={pdf}", html.as_uri()],
            check=True, capture_output=True, timeout=90,
        )
    with pymupdf.open(pdf) as doc:
        return doc.page_count


def homework() -> None:
    name = "Teaching_Bot_Homework_Report"
    html = markdown.markdown((DOCS / f"{name}.md").read_text(encoding="utf-8"), extensions=["tables", "fenced_code"])
    story, buffer = pymupdf.Story(html=html, user_css=CSS), io.BytesIO()
    writer, page, more, count = pymupdf.DocumentWriter(buffer), pymupdf.paper_rect("a4"), 1, 0
    while more:
        device = writer.begin_page(page)
        more, _ = story.place(page + (50, 45, -50, -45))
        story.draw(device)
        writer.end_page()
        count += 1
    writer.close()
    (DOCS / f"{name}.pdf").write_bytes(_make_armenian_copyable(buffer.getvalue()))
    print(f"docs/{name}.pdf: {count} pages")


def technical() -> None:
    name = "Technical_Report"
    text = markdown.markdown((DOCS / f"{name}.md").read_text(encoding="utf-8"), extensions=["tables", "fenced_code"])
    page = DOCS / f"{name}.print.html"  # next to the pictures, only while printing
    page.write_text(f'<!DOCTYPE html><html lang="en"><meta charset="utf-8"><title>Technical Report</title><style>{PRINTED}</style>{text}</html>', encoding="utf-8")
    try:
        print(f"docs/{name}.pdf: {print_page(page, DOCS / f'{name}.pdf')} pages")
    finally:
        page.unlink()


if __name__ == "__main__":
    wanted = sys.argv[1:] or ["homework", "technical", "class"]
    if "homework" in wanted:
        homework()
    if "technical" in wanted:
        technical()
    if "class" in wanted:
        name = "Class_Chat_Bot_Report"
        print(f"docs/{name}.pdf: {print_page(DOCS / f'{name}.html', DOCS / f'{name}.pdf')} pages")
