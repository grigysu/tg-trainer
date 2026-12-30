"""Tool 3: email sending over SMTP.

Credentials come from environment variables. With EMAIL_DRY_RUN=true the message is
written to data/outbox as an .eml file, so the whole flow works without an account.
"""

from __future__ import annotations

import asyncio
import re
import smtplib
import ssl
import time
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from pathlib import Path

from config import DATA_DIR, Settings

ADDRESS = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}")


class EmailError(Exception):
    """The email was not sent; the message is safe to show to the user."""


def is_valid_address(text: str) -> bool:
    return bool(ADDRESS.fullmatch(text)) and ".." not in text and len(text) <= 254


def mask(address: str) -> str:
    """For logs: 'anna@example.com' becomes 'a***@example.com'."""
    name, _, host = address.partition("@")
    return f"{name[:1]}***@{host}" if host else "***"


async def send_email(
    settings: Settings, to: str, subject: str, body: str, attachments: list[tuple[str, bytes, str]]
) -> str:
    """Send one email. Attachments are (file name, content, MIME type). Returns what happened."""
    if not is_valid_address(to):
        raise EmailError("The recipient address is missing or not valid.")

    message = EmailMessage()
    message["From"] = formataddr((settings.sender_name, settings.smtp_user or "bot@example.invalid"))
    message["To"] = to
    message["Subject"] = " ".join(subject.split())
    message["Date"] = formatdate(localtime=True)
    message["Message-ID"] = make_msgid(domain="teaching-bot.invalid")
    message.set_content(body)
    for name, content, mime in attachments:
        main, _, sub = mime.partition("/")
        message.add_attachment(content, maintype=main, subtype=sub, filename=name)

    if settings.email_dry_run:
        path = _write_outbox(message)
        return f"Test mode: the email was saved to {path.relative_to(DATA_DIR.parent).as_posix()} and not sent."
    if not (settings.smtp_user and settings.smtp_password):
        raise EmailError("Email is not set up: SMTP_USER or SMTP_PASSWORD is missing in .env.")

    try:
        await asyncio.to_thread(_deliver, settings, message)
    except smtplib.SMTPAuthenticationError as exc:
        raise EmailError("The mail server rejected the login. Gmail needs an app password.") from exc
    except smtplib.SMTPRecipientsRefused as exc:
        raise EmailError("The mail server refused this recipient address.") from exc
    except (smtplib.SMTPException, OSError) as exc:
        raise EmailError("The mail server could not be reached. Nothing was sent.") from exc
    return "The email was sent."


def _deliver(settings: Settings, message: EmailMessage) -> None:
    context = ssl.create_default_context()
    if settings.smtp_port == 465:
        with smtplib.SMTP_SSL(settings.smtp_host, 465, timeout=30, context=context) as server:
            server.login(settings.smtp_user, settings.smtp_password)
            server.send_message(message)
    else:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=30) as server:
            server.starttls(context=context)
            server.login(settings.smtp_user, settings.smtp_password)
            server.send_message(message)


def _write_outbox(message: EmailMessage) -> Path:
    folder = DATA_DIR / "outbox"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{time.strftime('%Y%m%d-%H%M%S')}-{time.time_ns() % 10_000:04d}.eml"
    path.write_bytes(bytes(message))
    return path
