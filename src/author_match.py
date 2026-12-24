"""Alert about messages whose author is on a local contacts list (``author_match``).

No LLM and no network lookup: the sender is found by id or username in a JSON
file ``{"contacts": [{"id", "name", "url", "usernames": [], "user_ids": []}]}``.
Both files are re-read when they change.
"""

import json
import logging
import os
import re
from datetime import datetime, timezone
from typing import Any

from telethon import types

from .config import AuthorMatch
from .target_bot import message_link
from .telegram_utils import _get_full_sender, get_chat_name

logger = logging.getLogger(__name__)

SEEN_PATH = os.path.join("data", "author_match_seen.json")
# Only messages written after the start are reported, never the history.
STARTED_AT = datetime.now(timezone.utc)
TEXT_LIMIT = 3000

_files: dict[str, tuple] = {}

_TRANSLIT = str.maketrans(
    dict(
        zip(
            "абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
            "a b v g d e e zh z i i k l m n o p r s t u f h ts ch sh sh . y . e yu ya".split(),
        )
    )
)


def _load(path: str, parse, empty):
    """``parse`` the file, cached until it changes; ``empty`` when unreadable."""
    try:
        stat = os.stat(path)
        version = (stat.st_mtime_ns, stat.st_size)
    except OSError:
        version = None
    cached = _files.get(path)
    if cached and cached[0] == version:
        return cached[1]
    try:
        with open(path, encoding="utf-8") as f:
            data = parse(f.read())
    except Exception as exc:  # pylint: disable=broad-except
        # The content is personal data: log the error type only.
        logger.warning("author_match: cannot use %s: %s", path, type(exc).__name__)
        data = empty
    _files[path] = (version, data)
    return data


def _parse_contacts(text: str) -> dict:
    """Index contacts by numeric id and by lowercase username."""
    index: dict = {}
    for contact in json.loads(text)["contacts"]:
        contact["id"], contact["url"]  # pylint: disable=pointless-statement
        for user_id in contact.get("user_ids", []):
            index[int(user_id)] = contact
        for name in contact.get("usernames", []):
            index[name.lower()] = contact
    if not index:
        raise ValueError("no contacts")
    return index


def _parse_excluded(text: str) -> set[str]:
    """One contact id per line; anything after the number is a comment."""
    return set(re.findall(r"^\s*(\d+)", text, re.MULTILINE))


def _usernames(sender: Any) -> list[str]:
    extra = [u.username for u in getattr(sender, "usernames", None) or []]
    return [u for u in [getattr(sender, "username", None), *extra] if u]


def find_contact(cfg: AuthorMatch, sender: Any) -> dict | None:
    """The listed, not excluded contact behind ``sender``, or ``None``."""
    index = _load(cfg.file, _parse_contacts, {})
    keys = [sender.id, *(u.lower() for u in _usernames(sender))]
    contact = next((index[k] for k in keys if k in index), None)
    if contact is None:
        return None
    if cfg.exclude_file:
        excluded = _load(cfg.exclude_file, _parse_excluded, set())
        if str(contact["id"]) in excluded:
            return None
    return contact


def _tokens(name: str) -> list[str]:
    latin = name.lower().translate(_TRANSLIT)
    for old, new in (("y", "i"), ("j", "i"), ("kh", "h"), ("ks", "x")):
        latin = latin.replace(old, new)
    return [t for t in re.findall(r"[a-z]+", latin) if len(t) > 1]


def names_match(display: str, card: str, username: str) -> bool:
    """Whether the Telegram name looks like the card name, across alphabets."""
    card_tokens = _tokens(card)
    return any(x[:3] == y[:3] for x in _tokens(display) for y in card_tokens) or any(
        len(y) > 3 and y in username.lower() for y in card_tokens
    )


def format_alert(contact: dict, sender: Any, chat: str, message: Any) -> str:
    usernames = _usernames(sender)
    username = usernames[0] if usernames else ""
    display = " ".join(
        filter(None, [sender.first_name, getattr(sender, "last_name", None)])
    )
    card = str(contact.get("name") or "")
    who = card or "без имени"
    lines = [f"Клиент в чате: {who}" + (f" (@{username})" if username else "")]
    lines.append(f"Чат: {chat}")
    if not names_match(display, card, username):
        lines.append(
            f"⚠️ Имя в Telegram «{display}» не похоже на имя карточки - "
            "проверить, тот ли человек"
        )
    lines += ["", (message.raw_text or "[без текста]")[:TEXT_LIMIT], ""]
    link = message_link(message)
    if link:
        lines.append(f"Сообщение: {link}")
    lines.append(f"Карточка: {contact['url']}")
    return "\n".join(lines)


def _read_seen() -> dict:
    try:
        with open(SEEN_PATH, encoding="utf-8") as f:
            return dict(json.load(f))
    except FileNotFoundError:
        return {}
    except Exception as exc:  # pylint: disable=broad-except
        logger.warning("author_match: cannot read %s: %s", SEEN_PATH, exc)
        return {}


def _write_seen(seen: dict) -> None:
    try:
        os.makedirs(os.path.dirname(SEEN_PATH) or ".", exist_ok=True)
        with open(f"{SEEN_PATH}.tmp", "w", encoding="utf-8") as f:
            json.dump(seen, f)
        os.replace(f"{SEEN_PATH}.tmp", SEEN_PATH)
    except OSError as exc:
        logger.warning("author_match: cannot write %s: %s", SEEN_PATH, exc)


async def deliver(client: Any, inst: Any, event: Any) -> bool:
    """Send an alert to the instance targets when a listed contact wrote.

    One alert per contact in ``cooldown_days``, remembered on disk. Never
    raises, so other instances keep working.
    """
    cfg = inst.author_match
    message = event.message
    try:
        if message.out or message.date < STARTED_AT:
            return False
        sender = await _get_full_sender(message)
        if not isinstance(sender, types.User):
            return False
        contact = find_contact(cfg, sender)
        if contact is None:
            return False
        key = f"{inst.name}:{contact['id']}"
        now = message.date.timestamp()
        seen = _read_seen()
        previous = seen.get(key)
        if previous is not None and now - previous < cfg.cooldown_days * 86400:
            return False
        chat = getattr(message.chat, "title", None) or await get_chat_name(
            event.chat_id
        )
        text = format_alert(contact, sender, chat, message)
        # Reserved before the first await of the send, so a burst gives one alert.
        _write_seen({**seen, key: now})
        sent = False
        for dest in filter(None, [inst.target_chat, inst.target_entity]):
            try:
                await client.send_message(
                    dest, text, parse_mode=None, link_preview=False
                )
                sent = True
            except Exception as exc:  # pylint: disable=broad-except
                logger.error("author_match: send failed for %s: %s", inst.name, exc)
        if not sent:
            seen = _read_seen()
            seen.pop(key, None)
            if previous is not None:
                seen[key] = previous
            _write_seen(seen)
            return False
        logger.info(
            "author_match: alert for message %s, instance %s", message.id, inst.name
        )
        return True
    except Exception as exc:  # pylint: disable=broad-except
        logger.warning(
            "author_match failed for %s message %s: %s",
            inst.name,
            message.id,
            type(exc).__name__,
        )
        return False
