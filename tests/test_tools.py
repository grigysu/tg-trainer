import asyncio
from email import message_from_bytes, policy

import httpx
import pytest

import tools.email as mail
import tools.run_log as run_log
from config import load_settings
from helpers import LECTURE, make_pdf
from tools import web_search
from tools.slides import SlideError, SlideIndex, parse_slides


def test_pdf_pages_of_one_slide_are_merged(tmp_path):
    deck = parse_slides(make_pdf(tmp_path / "a.pdf", LECTURE))
    assert [s.pages for s in deck.slides] == [[1], [2, 3], [4]]
    assert "class scores" in deck.get(2).text
    assert "Teacher" not in deck.as_text()  # the footer is gone


def test_pptx_text_and_table(tmp_path):
    from pptx import Presentation
    from pptx.util import Inches

    show = Presentation()
    slide = show.slides.add_slide(show.slide_layouts[1])
    slide.shapes.title.text = "Two strategies"
    slide.placeholders[1].text = "Feature extraction trains only the head. " * 3
    table = slide.shapes.add_table(1, 2, Inches(1), Inches(4), Inches(4), Inches(1)).table
    table.cell(0, 0).text, table.cell(0, 1).text = "Backbone", "frozen"
    path = tmp_path / "a.pptx"
    show.save(path)
    deck = parse_slides(path)
    assert deck.slides[0].title == "Two strategies"
    assert "Backbone | frozen" in deck.slides[0].text


@pytest.mark.parametrize(
    "content, words",
    [(b"hello", "not a PDF"), (b"%PDF-1.7 broken", "damaged"), (b"PK\x03\x04 broken", "not a PDF")],
)
def test_bad_files_give_a_clear_message(tmp_path, content, words):
    path = tmp_path / "bad.pdf"
    path.write_bytes(content)
    with pytest.raises(SlideError, match=words):
        parse_slides(path)


def test_scanned_pdf_is_refused(tmp_path):
    with pytest.raises(SlideError, match="almost no text"):
        parse_slides(make_pdf(tmp_path / "scan.pdf", [[]], footer=False))


def test_search_finds_the_right_slide(tmp_path):
    index = SlideIndex(parse_slides(make_pdf(tmp_path / "a.pdf", LECTURE)))
    assert index.search("which part gives class scores")[0][0].slide == 2
    assert index.search("fine-tune the weights")[0][0].slide == 3
    assert index.search("volcano") == []


async def test_failed_search_raises_a_clear_error(monkeypatch):
    def broken(*_):
        raise RuntimeError("blocked")

    async def no_wait(_):
        pass

    async def no_internet(*_):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(web_search, "_duckduckgo", broken)
    monkeypatch.setattr(web_search, "_arxiv", no_internet)
    monkeypatch.setattr(web_search.asyncio, "sleep", no_wait)
    with pytest.raises(web_search.SearchError, match="Web search"):
        await web_search.find_resources(["a", "b"])


async def test_dead_links_are_dropped():
    def answer(request):
        if "good" in str(request.url):
            return httpx.Response(200, html="<p>" + "A long useful paragraph about networks. " * 10 + "</p>")
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
        good = await web_search._open_page(client, web_search.Resource("t", "https://good.org/a", ""))
        dead = await web_search._open_page(client, web_search.Resource("t", "https://dead.org/a", ""))
    assert good.excerpt.startswith("A long useful") and dead is None


def test_unwanted_sites_are_skipped():
    assert web_search._allowed("https://keras.io/guides")
    assert web_search._allowed("https://netflix.com/a")  # ends with x.com, but is another site
    assert not web_search._allowed("https://www.quora.com/a")
    assert not web_search._allowed("https://x.com/a")
    assert not web_search._allowed("javascript:alert(1)")


@pytest.mark.parametrize(
    "address, valid",
    [("a@b.com", True), ("a.b+c@uni.edu.am", True), ("a@b", False), ("a b@c.com", False), ("a@b.com\nBcc: x@y.com", False)],
)
def test_addresses(address, valid):
    assert mail.is_valid_address(address) is valid


async def test_dry_run_writes_the_email_to_a_file(tmp_path, monkeypatch):
    monkeypatch.setenv("EMAIL_DRY_RUN", "true")
    monkeypatch.setattr(mail, "DATA_DIR", tmp_path)
    result = await mail.send_email(
        load_settings(), "a@b.com", "Plan\nBcc: x@y.com", "Բարև", [("p.pdf", b"%PDF", "application/pdf")]
    )
    message = message_from_bytes(next((tmp_path / "outbox").iterdir()).read_bytes(), policy=policy.default)
    assert "not sent" in result
    assert message["Bcc"] is None
    assert message.get_body().get_content().strip() == "Բարև"
    assert [a.get_filename() for a in message.iter_attachments()] == ["p.pdf"]


async def test_missing_credentials_are_reported(monkeypatch):
    for name, value in {"EMAIL_DRY_RUN": "false", "SMTP_USER": "", "SMTP_PASSWORD": ""}.items():
        monkeypatch.setenv(name, value)
    with pytest.raises(mail.EmailError, match="not set up"):
        await mail.send_email(load_settings(), "a@b.com", "s", "b", [])


def test_log_hides_addresses(tmp_path, monkeypatch):
    monkeypatch.setattr(run_log, "DATA_DIR", tmp_path)
    log = run_log.RunLog("1")
    log.add("Email", "done", "sent to anna@example.com")
    text = (tmp_path / "logs" / "1.jsonl").read_text(encoding="utf-8")
    assert "anna" not in text and "a***@example.com" in text
