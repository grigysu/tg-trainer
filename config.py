"""Settings, read once from environment variables (or a local .env file)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"


def _flag(name: str, default: str = "false") -> bool:
    return os.getenv(name, default).strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    telegram_token: str
    allowed_ids: frozenset[int]
    allow_everyone: bool
    max_users: int  # people served at the same time
    seat_minutes: float  # a quiet user keeps the place this long
    notes_from_everyone: bool  # collect every chat the bot is added to
    notes_owners: frozenset[int]  # otherwise: only chats that one of these people is in
    notes_chats: frozenset[int]  # groups or channels that are always collected

    embed_base_url: str  # empty: search with words only
    embed_model: str
    embed_query_prefix: str
    embed_passage_prefix: str

    llm_base_url: str
    llm_model: str
    llm_api_key: str
    llm_timeout: float
    llm_context: int  # tokens per request, not for the whole server
    llm_parallel: int

    smtp_host: str
    smtp_port: int
    smtp_user: str
    smtp_password: str
    sender_name: str
    email_dry_run: bool


def load_settings() -> Settings:
    load_dotenv(ROOT / ".env")
    raw_ids = os.getenv("ALLOWED_TELEGRAM_IDS", "").strip()
    ids = frozenset(int(x) for x in raw_ids.replace(",", " ").split() if x.isdigit())
    owners = os.getenv("NOTES_OWNER_IDS", "").strip()
    chats = os.getenv("NOTES_CHAT_IDS", "").replace(",", " ").split()
    return Settings(
        telegram_token=os.getenv("TELEGRAM_BOT_TOKEN", "").strip(),
        allowed_ids=ids,
        allow_everyone=raw_ids == "*",
        max_users=int(os.getenv("MAX_USERS", "3")),
        seat_minutes=float(os.getenv("SEAT_MINUTES", "10")),
        notes_from_everyone=owners == "*",
        notes_owners=frozenset(int(x) for x in owners.replace(",", " ").split() if x.isdigit()),
        notes_chats=frozenset(int(x) for x in chats),
        embed_base_url=os.getenv("EMBED_BASE_URL", "").strip(),
        embed_model=os.getenv("EMBED_MODEL", "embedding-model"),
        embed_query_prefix=os.getenv("EMBED_QUERY_PREFIX", ""),
        embed_passage_prefix=os.getenv("EMBED_PASSAGE_PREFIX", ""),
        llm_base_url=os.getenv("LLM_BASE_URL", "http://127.0.0.1:8080/v1").rstrip("/"),
        llm_model=os.getenv("LLM_MODEL", "local-model"),
        llm_api_key=os.getenv("LLM_API_KEY", ""),
        llm_timeout=float(os.getenv("LLM_TIMEOUT_SECONDS", "300")),
        llm_context=int(os.getenv("LLM_CONTEXT_TOKENS", "16384")),
        llm_parallel=int(os.getenv("LLM_PARALLEL", "2")),
        smtp_host=os.getenv("SMTP_HOST", "smtp.gmail.com"),
        smtp_port=int(os.getenv("SMTP_PORT", "465")),
        smtp_user=os.getenv("SMTP_USER", "").strip(),
        smtp_password=os.getenv("SMTP_PASSWORD", "").replace(" ", ""),
        sender_name=os.getenv("SENDER_NAME", "Teaching Assistant Bot"),
        email_dry_run=_flag("EMAIL_DRY_RUN", "true"),
    )
