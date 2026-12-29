"""Temporary chat subscriptions for claude-wt sessions (telegram-connect).

claude-wt writes ``<root>/subs/<sid>.json``; the resender answers in
``state/<sid>.json`` and writes message batches to ``out/<sid>/``. Message text
never goes to the log, only ids.
"""

import asyncio
import json
import logging
import os
import re
import shutil
import time
from contextlib import suppress
from functools import partial
from urllib.parse import parse_qs

from telethon import types, utils

from . import target_file, telegram_utils
from .categories import reply_parent_id
from .debounce import DebounceManager

logger = logging.getLogger(__name__)

ROOT = "data/connect"
DEFAULT_DELAY = 10
BATCH_CAP = 120  # seconds from the first foreign message
TTL = 24 * 3600
RETRY = 60  # before a failed chat lookup is repeated
QUOTE_LIMIT = 200
LAST_DIALOGS = 200  # how far back ``chat: "last"`` looks
LAST_HISTORY = 100  # messages of one chat searched for my own

_SID = re.compile(
    r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.json"
)
_LINK = re.compile(r"(?:https?://)?(?:www\.)?(?:t|telegram)\.me/(.+)", re.I)
_LOGIN = re.compile(r"@[a-z]\w{2,31}", re.I | re.ASCII)
_BAD_CHAT = "чат не распознан: нужен @login, ссылка t.me/... или числовой id"


def parse_chat(chat: str) -> tuple[str | int, int | None]:
    """Return what to look up and the topic (or message) number of a link.

    Anything else raises ``ValueError``: Telethon would search it by display
    name and could pick a namesake.
    """
    chat = chat.strip()
    if re.fullmatch(r"-?\d+", chat):
        return int(chat), None  # Telethon reads a digit string as a phone
    link = _LINK.fullmatch(chat)
    if not link:
        if _LOGIN.fullmatch(chat):
            return chat, None
        raise ValueError(_BAD_CHAT)
    path, _, query = link[1].partition("?")
    parts = [p for p in path.split("/") if p]
    if parts and (parts[0].startswith("+") or parts[0] == "joinchat"):
        return chat, None
    if len(parts) > 1 and parts[0] == "c" and parts[1].isdigit():
        what, rest = int(f"-100{parts[1]}"), parts[2:]
    elif parts and _LOGIN.fullmatch(f"@{parts[0]}"):
        what, rest = f"@{parts[0]}", parts[1:]
    else:
        raise ValueError(_BAD_CHAT)
    number = parse_qs(query).get("thread", rest[:1])
    return what, int(number[0]) if number and number[0].isdigit() else None


def _message_topic(message) -> int:
    reply = getattr(message, "reply_to", None)
    if reply is not None and getattr(reply, "forum_topic", False):
        return reply.reply_to_top_id or reply.reply_to_msg_id
    return 1  # General


def _is_gone(entity) -> bool:
    """Whether the account is not a member of the chat."""
    forbidden = (types.ChannelForbidden, types.ChatForbidden)
    return getattr(entity, "left", False) or isinstance(entity, forbidden)


def _name(entity) -> str:
    return getattr(entity, "title", None) or telegram_utils._full_name(entity)


def _makedirs(*dirs: str) -> None:
    for path in dirs:
        os.makedirs(path, mode=0o700, exist_ok=True)
        os.chmod(path, 0o700)


def _write_json(path: str, data: dict) -> None:
    target_file._write_atomic(path, json.dumps(data, ensure_ascii=False), mode=0o600)


class _Sub:
    """A subscription as resolved against Telegram; ``chat_id`` is None on error."""

    def __init__(self, raw: dict) -> None:
        self.source = (raw["chat"], raw["topic"])
        self.request_id = raw["requestId"]
        self.delay = raw["delaySec"]
        self.chat_id: int | None = None
        self.topic: int | None = None
        self.title = ""
        self.error: str | None = None
        self.retry_at = 0.0
        self.saved: tuple[int, int | None] | None = None


class ConnectManager:
    def __init__(self, root: str, client, clock=time.time) -> None:
        self.root = root
        self.client = client
        self.clock = clock
        self.subs: dict[str, _Sub] = {}
        self.debounce = DebounceManager(clock=clock)
        self._deadlines: dict[tuple[str, int], float] = {}

    def _path(self, *parts: str) -> str:
        return os.path.join(self.root, *parts)

    def _read_sub(self, sid: str) -> dict | None:
        try:
            with open(self._path("subs", f"{sid}.json"), encoding="utf-8") as f:
                data = json.load(f)
            topic = data.get("topic")
            delay = data.get("delaySec") or DEFAULT_DELAY
            if (
                data["v"] != 1
                or not isinstance(data["chat"], str)
                or not isinstance(data["requestId"], str)
                or not (topic is None or isinstance(topic, int))
                or not (isinstance(delay, (int, float)) and delay > 0)
            ):
                return None
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return None
        return {**data, "topic": topic, "delaySec": delay}

    async def scan(self) -> None:
        """One pass over the subscription files."""
        try:
            names = os.listdir(self._path("subs"))
        except FileNotFoundError:
            names = []
        alive = set()
        for name in names:
            match = _SID.fullmatch(name)
            if not match:
                continue
            sid = match[1]
            try:
                if await self._scan_one(sid):
                    alive.add(sid)
            except Exception:  # pylint: disable=broad-except
                logger.exception("connect: failed to process subscription %s", sid)
        for sid in set(self.subs) - alive:
            self._drop(sid)

    async def _scan_one(self, sid: str) -> bool:
        path = self._path("subs", f"{sid}.json")
        if self.clock() - os.path.getmtime(path) > TTL:
            os.remove(path)
            try:
                os.remove(self._path("state", f"{sid}.json"))
            except FileNotFoundError:
                pass
            shutil.rmtree(self._path("out", sid), ignore_errors=True)
            logger.info("connect: subscription %s expired", sid)
            return False
        raw = self._read_sub(sid)
        if raw is None:
            return False
        old = self.subs.get(sid)
        if (
            old
            and old.request_id == raw["requestId"]
            and old.source == (raw["chat"], raw["topic"])
            and (old.error is None or self.clock() < old.retry_at)
        ):
            old.delay = raw["delaySec"]
            return True
        sub = await self._resolve(sid, raw)
        _makedirs(self.root, self._path("state"))
        # A failed re-lookup keeps the choice of ``last``: the retry must not
        # move the subscription to another chat
        chat_id, topic = (
            sub.saved if sub.error and sub.saved else (sub.chat_id, sub.topic)
        )
        _write_json(
            self._path("state", f"{sid}.json"),
            {
                "v": 1,
                "requestId": sub.request_id,
                "ok": sub.error is None,
                "chatId": chat_id,
                "title": sub.title,
                "topic": topic,
                "error": sub.error,
                # The same connect after a restart or a retry
                "ownAt": self._saved_state(sid, sub.request_id).get("ownAt"),
            },
        )
        if old and (old.chat_id, old.topic) != (sub.chat_id, sub.topic):
            self._drop(sid)
        self.subs[sid] = sub
        return True

    def _saved_state(self, sid: str, request_id: str) -> dict:
        """The answer already written for this connect, or an empty dict."""
        try:
            with open(self._path("state", f"{sid}.json"), encoding="utf-8") as f:
                data = json.load(f)
            if data["requestId"] == request_id:
                return data
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return {}

    def _saved_choice(self, sid: str, request_id: str):
        """What ``last`` already picked for this connect, or None."""
        data = self._saved_state(sid, request_id)
        if data.get("chatId") is None:
            return None
        return data["chatId"], data.get("topic")

    def _note_own(self, sid: str, sub: _Sub, message) -> None:
        """Tell claude-wt when I last wrote in the chat myself.

        Such a message may never get into a batch, but it answers the session's
        question about the reply. Never raises: the batch must not suffer.
        """
        try:
            # No state file: claude-wt has disconnected, do not bring it back
            if data := self._saved_state(sid, sub.request_id):
                path = self._path("state", f"{sid}.json")
                _write_json(path, {**data, "ownAt": self._date(message)})
        except Exception:  # pylint: disable=broad-except
            logger.exception("connect: failed to note my message for %s", sid)

    async def _my_message(self, dialog):
        """My latest message in a dialog, or None.

        Service messages (joined, pinned, called) are outgoing too but not written.
        """

        def written(message) -> bool:
            return message.out and not getattr(message, "action", None)

        if written(dialog.message):
            return dialog.message
        # Not ``from_user`` in private chats: Telethon applies it itself there
        # and reads the whole history
        private = isinstance(dialog.entity, types.User)
        async for message in self.client.iter_messages(
            dialog.entity, limit=LAST_HISTORY, from_user=None if private else "me"
        ):
            if written(message):
                return message
        return None

    async def _find_last(self) -> tuple:
        """The chat of my latest message and the topic of that message."""
        entity = latest = None
        dialogs = self.client.iter_dialogs(limit=LAST_DIALOGS, ignore_migrated=True)
        async for dialog in dialogs:
            if dialog.message is None:
                continue
            if latest and dialog.date <= latest.date:
                if dialog.pinned:  # pinned ones come first, out of date order
                    continue
                break
            chat = dialog.entity
            skipped = ("bot", "is_self", "broadcast")
            if _is_gone(chat) or any(getattr(chat, a, False) for a in skipped):
                continue
            message = await self._my_message(dialog)
            if message and (latest is None or message.date > latest.date):
                entity, latest = chat, message
        if latest is None:
            raise ValueError("не нашёл чат с твоим сообщением")
        return entity, _message_topic(latest)

    async def _resolve(self, sid: str, raw: dict) -> _Sub:
        sub = _Sub(raw)
        try:
            entity = None
            if raw["chat"].strip().lower() != "last":
                what, link_number = parse_chat(raw["chat"])
            elif saved := self._saved_choice(sid, sub.request_id):
                sub.saved = what, link_number = saved
            else:
                entity, link_number = await self._find_last()
            if entity is None:
                entity = await self.client.get_entity(what)
            if _is_gone(entity):
                raise ValueError("аккаунта нет в этом чате")
            forum = bool(getattr(entity, "forum", False))
            if raw["topic"] is not None and not forum:
                raise ValueError("chat has no topics")
            sub.chat_id = utils.get_peer_id(entity)
            sub.topic = raw["topic"]
            if sub.topic is None and forum:
                sub.topic = link_number
            sub.title = _name(entity)
            logger.info("connect: subscribed to chat %s", sub.chat_id)
        except Exception as exc:  # pylint: disable=broad-except
            sub.chat_id = None
            sub.error = str(exc) or type(exc).__name__
            sub.retry_at = self.clock() + RETRY
            logger.warning("connect: chat lookup failed: %s", sub.error)
        return sub

    def _drop(self, sid: str) -> None:
        """Forget a subscription together with its undelivered batch."""
        sub = self.subs.pop(sid, None)
        if sub and sub.chat_id is not None:
            key = (sid, sub.chat_id)
            self.debounce.cancel(key)
            self._deadlines.pop(key, None)

    async def handle(self, event) -> None:
        """Buffer the message for every matching subscription. Never raises."""
        # No await here: ordinary forwarding waits for this call.
        try:
            message = event.message
            for sid, sub in list(self.subs.items()):
                if sub.chat_id is None or sub.chat_id != event.chat_id:
                    continue
                if sub.topic is not None and _message_topic(message) != sub.topic:
                    continue
                key = (sid, sub.chat_id)
                own = bool(getattr(message, "out", False))
                now = self.clock()
                if own:
                    self._note_own(sid, sub, message)
                else:
                    self._deadlines.setdefault(key, now + BATCH_CAP)
                window = sub.delay
                if key in self._deadlines:
                    window = max(0, min(window, self._deadlines[key] - now))
                self.debounce.add_message(
                    key,
                    message,
                    now=now,
                    debounce_ms=int(window * 1000),
                    is_trigger=not own,
                    header_ctx=sub,
                    flush_cb=partial(self._flush, sid),
                )
        except Exception:  # pylint: disable=broad-except
            logger.exception(
                "connect: failed to handle message %s",
                getattr(getattr(event, "message", None), "id", None),
            )

    def _flush(self, sid: str, batch: list, sub: _Sub):
        self._deadlines.pop((sid, sub.chat_id), None)
        return self._write(sid, sub, batch)

    async def _write(self, sid: str, sub: _Sub, batch: list) -> None:
        ids = [getattr(m, "id", None) for m in batch]
        try:
            messages = [await self._describe(m, sub) for m in batch]
            # Checked last: claude-wt may have disconnected or switched chats
            raw, now = self._read_sub(sid), self.subs.get(sid)
            if (
                raw is None
                or now is None
                or (raw["chat"], raw["topic"]) != now.source  # not scanned yet
                or (now.chat_id, now.topic) != (sub.chat_id, sub.topic)
            ):
                return
            out = self._path("out", sid)
            _makedirs(self.root, self._path("out"), out)
            _write_json(
                os.path.join(out, f"{int(self.clock() * 1000)}-{ids[0]}.json"),
                {
                    "v": 1,
                    "chatId": sub.chat_id,
                    "title": sub.title,
                    "topic": sub.topic,
                    "messages": messages,
                },
            )
            logger.info("connect: wrote messages %s for %s", ids, sid)
        except Exception:  # pylint: disable=broad-except
            logger.exception("connect: failed to write messages %s for %s", ids, sid)

    async def _author(self, message, sub: _Sub) -> tuple[str, str | None]:
        sender = await telegram_utils._get_full_sender(message)
        if sender is None and getattr(message, "out", False):
            with suppress(Exception):  # a name must not cost the whole batch
                sender = await self.client.get_me()
        if sender is None:
            from_id = getattr(message, "from_id", None)
            # The chat title only for a channel post or an anonymous admin
            if from_id is None or utils.get_peer_id(from_id) == sub.chat_id:
                return sub.title, None
            return f"id {utils.get_peer_id(from_id, add_mark=False)}", None
        return _name(sender), getattr(sender, "username", None)

    def _date(self, message) -> int:
        date = getattr(message, "date", None)
        return int(date.timestamp() if date else self.clock())

    async def _describe(self, message, sub: _Sub) -> dict:
        name, username = await self._author(message, sub)
        return {
            "id": message.id,
            "name": name,
            "username": username,
            "own": bool(getattr(message, "out", False)),
            "date": self._date(message),
            "text": telegram_utils.quoted_text(message) or "",
            "replyTo": await self._reply_to(message, sub),
            "media": target_file.media_type(message),
        }

    async def _reply_to(self, message, sub: _Sub) -> dict | None:
        if not reply_parent_id(getattr(message, "reply_to", None)):
            return None
        try:
            reply = await message.get_reply_message()
            if reply is None:
                return None
            name, _ = await self._author(reply, sub)
            text = telegram_utils.quoted_text(reply) or target_file.media_type(reply)
        except Exception:  # pylint: disable=broad-except
            logger.debug("connect: no reply text for message %s", message.id)
            return None
        return {"name": name, "text": (text or "")[:QUOTE_LIMIT]}

    async def run(self, interval: float = 2.0) -> None:
        while True:
            try:
                await self.scan()
            except Exception:  # pylint: disable=broad-except
                logger.exception("connect: scan failed")
            await asyncio.sleep(interval)
