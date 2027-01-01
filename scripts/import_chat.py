"""Adds the older posts of a chat with notes, because Telegram shows bots only new ones.

1. In Telegram Desktop open the chat, then open its menu and choose "Export chat history".
   Tick photos and files, set the size limit high enough, choose the format JSON.
2. python scripts/import_chat.py "path/to/ChatExport_2026-12-30"

The running bot reads the added posts by itself within a minute.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config import DATA_DIR, load_settings  # noqa: E402
from tools.notes import NoteStore, sort_post  # noqa: E402


def bot_chat_id(export: dict) -> int:
    """The export has short IDs; bots see channels and supergroups with -100 in front."""
    big = "channel" in export["type"] or "supergroup" in export["type"]
    return int(f"-100{export['id']}") if big else -int(export["id"])


def plain(text) -> str:
    """Formatted text is a list of strings and {"type": ..., "text": ...} parts."""
    parts = text if isinstance(text, list) else [text]
    return "".join(p if isinstance(p, str) else p.get("text", "") for p in parts).strip()


def import_export(folder: Path, store: NoteStore, chats: set[int]) -> Counter:
    export = json.loads((folder / "result.json").read_text(encoding="utf-8"))
    chat_id = bot_chat_id(export)
    if chat_id not in chats:
        raise SystemExit(f"This export is from chat {chat_id}, which is not collected. Add the bot to it first.")
    # In a small group every member has other message numbers, and so has the bot. Its own posts are known by their
    # time, and the older ones get negative numbers, like those from before an upgrade to a supergroup.
    small = not str(chat_id).startswith("-100")
    joined = store.first_seen(chat_id) if small else ""
    result: Counter[str] = Counter()
    for message in export["messages"]:
        if message.get("type") != "message":
            continue
        text, file = plain(message.get("text", "")), message.get("photo") or message.get("file") or ""
        name = "" if message.get("photo") or not file else message.get("file_name") or Path(file).name
        post = sort_post(text, name, "photo" in message)
        if post is None:
            result["nothing to read"] += 1
            continue
        if file and post["kind"] != "text" and "status" not in post:
            source = (folder / file).resolve()
            if not source.is_file() or not source.is_relative_to(folder.resolve()):
                result["file not in the export"] += 1
                continue
            post["sha"] = hashlib.sha256(source.read_bytes()).hexdigest()
            post["path"] = str(store.files / post["sha"][:20])
            shutil.copyfile(source, post["path"])
        when = datetime.fromtimestamp(int(message["date_unixtime"]), timezone.utc).isoformat()
        number, answered = (n - 1000000000 if small and n > 0 else n for n in (message["id"], message.get("reply_to_message_id", 0)))
        known = store.has(chat_id, number) or (joined and when >= joined)  # a post the bot already saw stays as it is
        added = not known and store.add(chat_id, number, when, name=name, caption=text, reply_to=answered, **post)
        result["added" if added else "already there"] += 1
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path, help="the export folder with result.json")
    folder = parser.parse_args().folder
    store = NoteStore(DATA_DIR / "notes")
    chats = load_settings().notes_chats | store.watched()
    for what, count in import_export(folder, store, chats).items():
        print(f"{what}: {count}")
