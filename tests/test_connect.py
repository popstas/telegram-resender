import asyncio
import json
import os
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from telethon import types

from src import app, connect
from src.debounce import DebounceManager

SID = "0f8fad5b-d9cb-469f-a165-70867728950e"
SID2 = "7c9e6679-7425-40de-944b-e07fc1f90ae7"
CHAT_ID = -1000000000005
START = 1_800_000_000.0


def channel(forum=False):
    return types.Channel(
        id=5, title="Проект", photo=types.ChatPhotoEmpty(), date=None, forum=forum
    )


class Client:
    def __init__(self, entity=None, error=None):
        self.entity, self.error, self.asked = entity or channel(), error, []

    async def get_entity(self, what):
        self.asked.append(what)
        if self.error:
            raise self.error
        return self.entity

    async def get_me(self):
        return SimpleNamespace(first_name="Я", username="me")


class Timers:
    """Fake clock and scheduler: ``advance`` fires the due callbacks."""

    def __init__(self):
        self.now = START
        self.pending = []

    def clock(self):
        return self.now

    def schedule(self, delay, callback):
        handle = SimpleNamespace(at=self.now + delay, callback=callback)
        handle.cancel = lambda: (
            self.pending.remove(handle) if handle in self.pending else None
        )
        self.pending.append(handle)
        return handle

    async def advance(self, seconds):
        end = self.now + seconds
        while due := sorted(
            (h for h in self.pending if h.at <= end), key=lambda h: h.at
        ):
            self.pending.remove(due[0])
            self.now = max(self.now, due[0].at)
            due[0].callback()
            for _ in range(10):
                await asyncio.sleep(0)
        self.now = end


def write_sub(root, sid=SID, chat="@project", topic=None, request_id="r1", delay=10):
    os.makedirs(root / "subs", exist_ok=True)
    path = root / "subs" / f"{sid}.json"
    path.write_text(
        json.dumps(
            {
                "v": 1,
                "sessionId": sid,
                "chat": chat,
                "topic": topic,
                "delaySec": delay,
                "requestId": request_id,
            }
        )
    )
    os.utime(path, (START, START))
    return path


def make(root, client=None):
    timers = Timers()
    manager = connect.ConnectManager(str(root), client or Client(), clock=timers.clock)
    manager.debounce = DebounceManager(clock=timers.clock, scheduler=timers.schedule)
    return manager, timers


def event(
    msg_id,
    text="привет",
    *,
    out=False,
    name="Иван",
    username=None,
    reply_to=None,
    chat_id=CHAT_ID,
):
    message = SimpleNamespace(
        id=msg_id,
        message=text,
        out=out,
        sender=SimpleNamespace(
            first_name=name, last_name=None, username=username, id=msg_id
        ),
        date=datetime.fromtimestamp(START + msg_id, timezone.utc),
        reply_to=reply_to,
        media=None,
        entities=None,
    )
    return SimpleNamespace(message=message, chat_id=chat_id)


def batches(root, sid=SID):
    directory = root / "out" / sid
    if not directory.exists():
        return []
    return [json.loads(p.read_text()) for p in sorted(directory.iterdir())]


def state(root, sid=SID):
    return json.loads((root / "state" / f"{sid}.json").read_text())


@pytest.mark.parametrize(
    "chat, expected",
    [
        ("@project", ("@project", None)),
        ("https://t.me/project", ("@project", None)),
        ("https://t.me/project/7", ("@project", 7)),
        ("t.me/project/7/90", ("@project", 7)),
        ("https://t.me/c/123/7", (-100123, 7)),
        ("https://t.me/c/123/7/90", (-100123, 7)),
        ("https://t.me/+AbCdEf", ("https://t.me/+AbCdEf", None)),
        ("123456", (123456, None)),
        ("-100123", (-100123, None)),
        ("https://t.me/c/123/456?thread=7", (-100123, 7)),
        ("https://t.me/project/456?thread=7", ("@project", 7)),
        ("t.me/project?single&thread=7", ("@project", 7)),
    ],
)
def test_parse_chat(chat, expected):
    assert connect.parse_chat(chat) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "chat",
    [
        "Проект",
        "project",
        "@Иван",
        "@two words",
        "+79991234567",
        "tg://resolve?domain=project",
        "https://t.me/",
        "https://t.me/s/project",
        "https://t.me/c/abc/1",
    ],
)
async def test_other_text_is_not_searched(tmp_path, chat):
    root = tmp_path / "connect"
    write_sub(root, chat=chat)
    client = Client()
    manager, _ = make(root, client)
    await manager.scan()
    assert client.asked == []
    assert state(root)["ok"] is False
    assert state(root)["error"].startswith("чат не распознан")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "entity",
    [
        types.Channel(
            id=5, title="Чужой", photo=types.ChatPhotoEmpty(), date=None, left=True
        ),
        types.ChannelForbidden(id=5, access_hash=1, title="Чужой"),
    ],
)
async def test_chat_without_membership_refused(tmp_path, entity):
    root = tmp_path / "connect"
    write_sub(root)
    manager, timers = make(root, Client(entity))
    await manager.scan()
    assert state(root)["ok"] is False
    assert state(root)["error"] == "аккаунта нет в этом чате"
    await manager.handle(event(1))
    await timers.advance(11)
    assert batches(root) == []


@pytest.mark.asyncio
async def test_unresolved_author_named_by_id(tmp_path):
    root = tmp_path / "connect"
    write_sub(root)
    manager, timers = make(root)
    await manager.scan()

    def unresolved(msg_id, from_id):
        ev = event(msg_id)
        ev.message.sender, ev.message.from_id = None, from_id
        return ev

    async def get_reply_message():
        return unresolved(1, types.PeerUser(88)).message

    reply = unresolved(1, types.PeerUser(77))
    reply.message.reply_to = SimpleNamespace(
        forum_topic=False, reply_to_msg_id=1, reply_to_top_id=None
    )
    reply.message.get_reply_message = get_reply_message
    await manager.handle(reply)
    await manager.handle(unresolved(2, None))  # channel post, anonymous admin
    await manager.handle(unresolved(3, types.PeerChannel(5)))  # the chat itself
    await timers.advance(11)

    [batch] = batches(root)
    names = [m["name"] for m in batch["messages"]]
    assert names == ["id 77", "Проект", "Проект"]
    assert batch["messages"][0]["replyTo"]["name"] == "id 88"


@pytest.mark.asyncio
async def test_batch_after_delay(tmp_path):
    root = tmp_path / "connect"
    write_sub(root)
    manager, timers = make(root)
    await manager.scan()
    assert state(root) == {
        "v": 1,
        "requestId": "r1",
        "ok": True,
        "chatId": CHAT_ID,
        "title": "Проект",
        "topic": None,
        "error": None,
    }

    await manager.handle(event(1, "раз", name="Иван", username="ivan"))
    await timers.advance(5)
    await manager.handle(event(2, "два", name="Пётр"))
    await timers.advance(9)
    assert batches(root) == []
    await timers.advance(2)

    [batch] = batches(root)
    assert (batch["v"], batch["chatId"], batch["title"]) == (1, CHAT_ID, "Проект")
    assert batch["messages"][0] == {
        "id": 1,
        "name": "Иван",
        "username": "ivan",
        "own": False,
        "date": int(START) + 1,
        "text": "раз",
        "replyTo": None,
        "media": None,
    }
    second = batch["messages"][1]
    assert (second["name"], second["date"], second["own"]) == (
        "Пётр",
        int(START) + 2,
        False,
    )
    [path] = (root / "out" / SID).iterdir()
    assert path.name == f"{int((START + 15) * 1000)}-1.json"
    assert path.stat().st_mode & 0o777 == 0o600
    for directory in (root, root / "state", root / "out", root / "out" / SID):
        assert directory.stat().st_mode & 0o777 == 0o700


@pytest.mark.asyncio
async def test_own_message_does_not_trigger(tmp_path):
    root = tmp_path / "connect"
    write_sub(root)
    manager, timers = make(root)
    await manager.scan()

    await manager.handle(event(1, out=True))
    await timers.advance(300)
    assert batches(root) == []

    await manager.handle(event(2))
    await manager.handle(event(3, out=True))
    await manager.handle(event(4))
    await timers.advance(11)
    [batch] = batches(root)
    assert [(m["id"], m["own"]) for m in batch["messages"]] == [
        (2, False),
        (3, True),
        (4, False),
    ]


@pytest.mark.asyncio
async def test_flush_cap(tmp_path):
    root = tmp_path / "connect"
    write_sub(root)
    manager, timers = make(root)
    await manager.scan()

    for i in range(24):  # every 5 s: silence never comes
        await manager.handle(event(i + 1))
        await timers.advance(5)
    [batch] = batches(root)
    assert len(batch["messages"]) == 24

    # The next batch gets its own two minutes
    await manager.handle(event(100))
    await timers.advance(9)
    assert len(batches(root)) == 1
    await timers.advance(2)
    assert len(batches(root)) == 2


@pytest.mark.asyncio
async def test_reply_quote(tmp_path):
    root = tmp_path / "connect"
    write_sub(root)
    manager, timers = make(root, Client(channel(forum=True)))
    await manager.scan()

    async def get_reply_message():
        return event(1, "x" * 300, name="Пётр").message

    reply = event(
        2,
        reply_to=SimpleNamespace(
            forum_topic=False, reply_to_msg_id=1, reply_to_top_id=None
        ),
    )
    reply.message.get_reply_message = get_reply_message
    # Posted straight into a topic: points at the topic root, not a reply
    plain = event(
        3,
        reply_to=SimpleNamespace(
            forum_topic=True, reply_to_msg_id=7, reply_to_top_id=None
        ),
    )
    await manager.handle(reply)
    await manager.handle(plain)
    await timers.advance(11)
    [batch] = batches(root)
    assert batch["messages"][0]["replyTo"] == {"name": "Пётр", "text": "x" * 200}
    assert batch["messages"][1]["replyTo"] is None


@pytest.mark.asyncio
async def test_topic_filter(tmp_path):
    root = tmp_path / "connect"
    write_sub(root, topic=7)
    write_sub(root, sid=SID2, topic=1)
    manager, timers = make(root, Client(channel(forum=True)))
    await manager.scan()

    def in_topic(top, parent):
        return SimpleNamespace(
            forum_topic=True, reply_to_msg_id=parent, reply_to_top_id=top
        )

    await manager.handle(event(1, reply_to=in_topic(None, 7)))
    await manager.handle(event(2, reply_to=in_topic(None, 8)))
    await manager.handle(event(3))  # General
    reply = event(4, reply_to=in_topic(7, 1))
    reply.message.get_reply_message = lambda: asyncio.sleep(0)
    await manager.handle(reply)
    await timers.advance(11)

    assert [m["id"] for m in batches(root)[0]["messages"]] == [1, 4]
    assert [m["id"] for m in batches(root, SID2)[0]["messages"]] == [3]


@pytest.mark.asyncio
async def test_link_number_ignored_without_forum(tmp_path):
    root = tmp_path / "connect"
    write_sub(root, chat="https://t.me/project/55")
    write_sub(root, sid=SID2, chat="@project", topic=55)
    manager, timers = make(root)
    await manager.scan()
    assert (state(root)["ok"], state(root)["topic"]) == (True, None)
    assert state(root, SID2)["ok"] is False
    assert state(root, SID2)["error"] == "chat has no topics"

    await manager.handle(event(1))
    await timers.advance(11)
    assert len(batches(root)) == 1
    assert batches(root, SID2) == []

    forum_manager, _ = make(root, Client(channel(forum=True)))
    await forum_manager.scan()
    assert state(root)["topic"] == 55


@pytest.mark.asyncio
async def test_unknown_chat_writes_error_state(tmp_path):
    root = tmp_path / "connect"
    write_sub(root, request_id="req-9")
    client = Client(error=ValueError("Cannot find any entity"))
    manager, timers = make(root, client)
    await manager.scan()
    result = state(root)
    assert result["ok"] is False
    assert result["error"]
    assert result["requestId"] == "req-9"

    await manager.scan()
    assert len(client.asked) == 1  # not looked up again at once
    client.error = None
    timers.now += connect.RETRY
    await manager.scan()
    assert state(root)["ok"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["remove", "switch", "unscanned"])
async def test_pending_batch_of_old_chat_dropped(tmp_path, change):
    root = tmp_path / "connect"
    path = write_sub(root)
    client = Client()
    manager, timers = make(root, client)
    await manager.scan()
    await manager.handle(event(1))

    if change == "remove":
        path.unlink()
        await manager.scan()
    else:
        write_sub(root, chat="@other", request_id="r2")
        if change == "switch":
            client.entity = types.Channel(
                id=6, title="Другой", photo=types.ChatPhotoEmpty(), date=None
            )
            await manager.scan()
    await timers.advance(300)
    assert batches(root) == []


@pytest.mark.asyncio
async def test_reconnect_same_chat_keeps_pending_batch(tmp_path):
    root = tmp_path / "connect"
    write_sub(root)
    manager, timers = make(root)
    await manager.scan()
    await manager.handle(event(1))
    write_sub(root, chat="https://t.me/project", request_id="r2")
    await manager.scan()
    assert state(root)["requestId"] == "r2"
    await timers.advance(11)
    assert len(batches(root)) == 1


@pytest.mark.asyncio
async def test_expired_subscription_removed(tmp_path):
    root = tmp_path / "connect"
    path = write_sub(root)
    manager, timers = make(root)
    await manager.scan()
    await manager.handle(event(1))
    await timers.advance(11)
    assert batches(root)

    timers.now = START + connect.TTL + 1
    await manager.scan()
    assert not path.exists()
    assert not (root / "state" / f"{SID}.json").exists()
    assert not (root / "out" / SID).exists()
    assert manager.subs == {}


@pytest.mark.asyncio
async def test_bad_filename_ignored(tmp_path):
    root = tmp_path / "connect"
    good = write_sub(root)
    subs = root / "subs"
    (subs / "x.json").write_text(good.read_text())
    (subs / f"{SID2.upper()}.json").write_text(good.read_text())
    (subs / f"{SID2}.json").write_text("{broken")
    # ``../x.json`` is outside subs/ and never listed
    (root / "x.json").write_text(good.read_text())
    client = Client()
    manager, _ = make(root, client)
    await manager.scan()
    assert list(manager.subs) == [SID]
    assert [p.name for p in (root / "state").iterdir()] == [f"{SID}.json"]


async def run_main(monkeypatch, dummy_tg_client, config, instances):
    """Start ``app.main`` with stubs; return the handler and processed messages."""
    processed = []

    async def nothing(*args, **kwargs):
        return None

    async def fake_load_instances(cfg):
        return instances

    async def fake_process(inst, ev):
        processed.append(ev.message.id)

    monkeypatch.setattr(app, "load_config", lambda: config)
    monkeypatch.setattr(app, "get_api_credentials", lambda cfg: (1, "h", "s"))
    monkeypatch.setattr(
        app, "TelegramClient", lambda s, a, b, proxy=None: dummy_tg_client
    )
    monkeypatch.setattr(app, "rescan_loop", nothing)
    monkeypatch.setattr(app, "update_instance_chat_ids", nothing)
    monkeypatch.setattr(app, "load_instances", fake_load_instances)
    monkeypatch.setattr(app, "process_message", fake_process)
    await app.main()
    return dummy_tg_client.on_handler, processed


@pytest.mark.asyncio
async def test_handler_survives_connect_failure(
    monkeypatch, dummy_tg_client, connect_root
):
    inst = app.Instance(name="i", words=["hi"], target_chat=99, chat_ids={CHAT_ID})
    handler, processed = await run_main(monkeypatch, dummy_tg_client, {}, [inst])
    assert app.connect_manager.root == str(connect_root)
    app.connect_manager.subs = None  # any failure inside handle()
    await handler(event(1))
    assert processed == [1]


@pytest.mark.asyncio
async def test_ignored_username_still_delivered(
    monkeypatch, dummy_tg_client, connect_root
):
    inst = app.Instance(name="i", words=["hi"], target_chat=99, chat_ids={CHAT_ID})
    config = {
        "ignore_usernames": ["owner"],
        "ignore_bots": True,
        "ignore_user_ids": [3],
    }
    handler, processed = await run_main(monkeypatch, dummy_tg_client, config, [inst])

    write_sub(connect_root)
    manager = app.connect_manager
    timers = Timers()
    manager.clock = timers.clock
    manager.client = Client()
    manager.debounce = DebounceManager(clock=timers.clock, scheduler=timers.schedule)
    await manager.scan()

    await handler(event(1, username="owner"))
    await handler(event(2, username="some_bot"))
    await handler(event(3))
    await timers.advance(11)
    assert processed == []
    assert [m["id"] for m in batches(connect_root)[0]["messages"]] == [1, 2, 3]
