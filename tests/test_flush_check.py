import asyncio
import json
import logging
from types import SimpleNamespace

import pytest
import pytest_asyncio

from src import app
from src import config as config_module
from src import stats as stats_module
from src import telegram_utils as tgu
from src.debounce import DebounceManager

SOURCE = "Forwarded from: private @example_user"


class Checker:
    """A real local HTTP server standing in for the external batch check."""

    def __init__(self):
        self.status = 200
        self.body = json.dumps({"decision": "keep", "reason": "still needed"})
        self.delay = 0.0
        self.drip = 0.0  # pause between response body bytes
        self.requests = []  # (request line, headers, raw body)
        self.url = ""
        self._server = None
        self._tasks = set()

    def answer(self, status=200, body=None, **fields):
        self.status = status
        self.body = json.dumps(fields) if body is None else body

    @property
    def payloads(self):
        return [json.loads(raw) for _, _, raw in self.requests]

    async def start(self):
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        port = self._server.sockets[0].getsockname()[1]
        self.url = f"http://127.0.0.1:{port}/check"

    async def stop(self):
        for task in self._tasks:
            task.cancel()
        self._server.close()

    async def _handle(self, reader, writer):
        self._tasks.add(asyncio.current_task())
        head = (await reader.readuntil(b"\r\n\r\n")).decode()
        request_line, *header_lines = head.strip().split("\r\n")
        headers = dict(line.lower().split(": ", 1) for line in header_lines)
        raw = await reader.readexactly(int(headers.get("content-length", 0)))
        self.requests.append((request_line, headers, raw))
        try:
            await asyncio.sleep(self.delay)
            body = self.body.encode()
            writer.write(
                f"HTTP/1.1 {self.status} X\r\nContent-Length: {len(body)}\r\n"
                "Connection: close\r\n\r\n".encode()
            )
            if self.drip:
                for i in range(len(body)):
                    writer.write(body[i : i + 1])
                    await writer.drain()
                    await asyncio.sleep(self.drip)
            else:
                writer.write(body)
            await writer.drain()
            writer.close()
        except (ConnectionError, asyncio.CancelledError):
            pass


@pytest_asyncio.fixture
async def checker(monkeypatch):
    for var in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        monkeypatch.delenv(var, raising=False)
        monkeypatch.delenv(var.lower(), raising=False)
    server = Checker()
    await server.start()
    yield server
    await server.stop()


@pytest.fixture
def world(monkeypatch, tmp_path):
    """Patch every destination of ``_forward_messages`` and record what it got."""
    seen = SimpleNamespace(sent=[], forwards=[], webhooks=[], bots=[])
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    seen.inbox = inbox

    class DummyClient:
        async def send_message(self, dest, text, **kwargs):
            seen.sent.append((dest, text))

    async def fake_header(message, **kwargs):
        return "HEADER"

    async def fake_chat_name(value, safe=False):
        return "Example chat"

    async def fake_source(message):
        return SOURCE

    async def fake_webhook(target, message, category=None):
        seen.webhooks.append(message.id)

    async def fake_bot(target, text, messages, proxy_url=None):
        seen.bots.append([m.id for m in messages])

    monkeypatch.setattr(app, "client", DummyClient())
    monkeypatch.setattr(app, "get_forward_message_text", fake_header)
    monkeypatch.setattr(app, "get_chat_name", fake_chat_name)
    monkeypatch.setattr(app, "get_message_url", lambda f: "url")
    monkeypatch.setattr(tgu, "get_message_source", fake_source)
    monkeypatch.setattr(app.webhook, "send_webhook", fake_webhook)
    monkeypatch.setattr(app.target_bot, "send_batch", fake_bot)
    tracker = stats_module.StatsTracker(
        str(tmp_path / "stats.json"), flush_interval=9999
    )
    monkeypatch.setattr(app, "stats", tracker)
    seen.stats = tracker
    return seen


def _message(world, msg_id, text):
    class Msg:
        def __init__(self):
            self.id = msg_id
            self.message = text
            self.raw_text = text
            self.media = None
            self.date = None
            self.chat_id = -100123
            self.peer_id = SimpleNamespace(channel_id=123)
            self.sender = SimpleNamespace(username="example_user")

        async def forward_to(self, target):
            world.forwards.append((self.id, target))
            return SimpleNamespace(chat_id=500, id=900 + self.id)

    return Msg()


def _instance(url, timeout_ms=2000, **kwargs):
    kwargs.setdefault("target_chat", 1)
    return config_module.Instance(
        name="support",
        words=["help"],
        flush_check=config_module.FlushCheck(url=url, timeout_ms=timeout_ms),
        **kwargs,
    )


def _all_targets(world):
    return {
        "target_chat": 1,
        "target_entity": "example_target",
        "target_webhook": config_module.TargetWebhook(url="http://unused.invalid"),
        "target_file": config_module.TargetFile(dir=str(world.inbox)),
        "target_bot": config_module.TargetBot(chat_id=2, token="t"),
    }


async def _forward(inst, messages):
    return await app._forward_messages(
        inst,
        messages,
        trigger_message=messages[0],
        used_word="help",
        used_prompt=None,
        used_score=0,
        used_quote=None,
        used_reasoning=None,
        used_trace_id=None,
    )


def _dropped(world):
    return world.stats.data["stats"].get("flush_check_dropped", 0)


def _warnings(caplog):
    return [
        r
        for r in caplog.records
        if r.levelno == logging.WARNING and r.name == "src.flush_check"
    ]


@pytest.mark.asyncio
async def test_drop_cancels_every_destination(checker, world, caplog):
    checker.answer(decision="drop", reason="answered elsewhere")
    inst = _instance(checker.url, **_all_targets(world))
    messages = [
        _message(world, 11, "need help with the blue widget"),
        _message(world, 12, "it is still broken"),
    ]

    with caplog.at_level(logging.INFO):
        result = await _forward(inst, messages)

    assert result is False
    assert world.sent == [] and world.forwards == []
    assert world.webhooks == [] and world.bots == []
    assert list(world.inbox.iterdir()) == []
    assert _dropped(world) == 1
    assert "support" in caplog.text
    assert "[11, 12]" in caplog.text
    assert "answered elsewhere" in caplog.text
    assert "blue widget" not in caplog.text
    assert "still broken" not in caplog.text


@pytest.mark.asyncio
async def test_keep_delivers_everywhere_without_warnings(checker, world, caplog):
    inst = _instance(checker.url, **_all_targets(world))

    with caplog.at_level(logging.WARNING):
        result = await _forward(inst, [_message(world, 11, "need help")])

    assert result is True
    assert world.forwards == [(11, 1), (11, "example_target")]
    assert world.webhooks == [11] and world.bots == [[11]]
    assert len(list(world.inbox.iterdir())) == 1
    assert len(checker.requests) == 1
    assert _dropped(world) == 0
    assert _warnings(caplog) == []


@pytest.mark.asyncio
async def test_request_is_json_with_instance_and_batch_text(checker, world):
    messages = [_message(world, 11, "need help"), _message(world, 12, "please")]

    await _forward(_instance(checker.url), messages)

    request_line, headers, _ = checker.requests[0]
    assert request_line.startswith("POST /check ")
    assert headers["content-type"] == "application/json"
    assert checker.payloads == [
        {"instance": "support", "text": f"{SOURCE}\n\nneed help\n\nplease\n"}
    ]


@pytest.mark.asyncio
async def test_checker_gets_exactly_the_target_file_content(checker, world):
    with_media = _message(world, 12, "see the screenshot")
    with_media.media = object()
    with_media.photo = object()
    inst = _instance(
        checker.url, target_file=config_module.TargetFile(dir=str(world.inbox))
    )

    await _forward(inst, [_message(world, 11, "need help"), with_media])

    (written,) = world.inbox.iterdir()
    assert checker.payloads[0]["text"] == written.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "status,body",
    [
        (500, '{"decision": "drop", "reason": "x"}'),
        (201, '{"decision": "drop", "reason": "x"}'),
        (302, '{"decision": "drop", "reason": "x"}'),
        (200, "not json {"),
        (200, ""),
        (200, '["drop"]'),
        (200, '"drop"'),
        (200, "null"),
        (200, "{}"),
        (200, '{"decision": "DROP", "reason": "x"}'),
        (200, '{"decision": "drop ", "reason": "x"}'),
        (200, '{"decision": "delete", "reason": "x"}'),
        (200, '{"decision": ["drop"], "reason": "x"}'),
    ],
)
@pytest.mark.asyncio
async def test_any_other_answer_delivers_with_a_warning(
    checker, world, caplog, status, body
):
    checker.answer(status=status, body=body)

    with caplog.at_level(logging.WARNING):
        result = await _forward(
            _instance(checker.url), [_message(world, 11, "need help")]
        )

    assert result is True
    assert world.forwards == [(11, 1)]
    assert _dropped(world) == 0
    assert len(_warnings(caplog)) == 1
    assert "support" in caplog.text
    assert "need help" not in caplog.text


@pytest.mark.asyncio
async def test_slow_answer_delivers_after_timeout(checker, world, caplog):
    checker.answer(decision="drop", reason="too late")
    checker.delay = 5

    with caplog.at_level(logging.WARNING):
        result = await asyncio.wait_for(
            _forward(
                _instance(checker.url, timeout_ms=100),
                [_message(world, 11, "need help")],
            ),
            timeout=2,
        )

    assert result is True
    assert world.forwards == [(11, 1)]
    assert len(_warnings(caplog)) == 1


@pytest.mark.asyncio
async def test_timeout_limits_the_whole_request(checker, world):
    # Each byte arrives well within the limit, the whole answer does not.
    checker.answer(decision="drop", reason="x" * 100)
    checker.drip = 0.05

    result = await asyncio.wait_for(
        _forward(
            _instance(checker.url, timeout_ms=300),
            [_message(world, 11, "need help")],
        ),
        timeout=2,
    )

    assert result is True
    assert world.forwards == [(11, 1)]


@pytest.mark.parametrize("url", ["http://127.0.0.1:1/check", "not a url"])
@pytest.mark.asyncio
async def test_unreachable_checker_delivers(world, caplog, url):
    with caplog.at_level(logging.WARNING):
        result = await _forward(_instance(url), [_message(world, 11, "need help")])

    assert result is True
    assert world.forwards == [(11, 1)]
    assert len(_warnings(caplog)) == 1


@pytest.mark.asyncio
async def test_text_build_failure_delivers(checker, world, monkeypatch, caplog):
    async def broken_source(message):
        raise RuntimeError("secret batch text")

    monkeypatch.setattr(tgu, "get_message_source", broken_source)
    checker.answer(decision="drop", reason="x")

    with caplog.at_level(logging.WARNING):
        result = await _forward(
            _instance(checker.url), [_message(world, 11, "need help")]
        )

    assert result is True
    assert world.forwards == [(11, 1)]
    assert checker.requests == []
    assert len(_warnings(caplog)) == 1
    assert "secret batch text" not in caplog.text


@pytest.mark.parametrize(
    "body",
    [
        '{"decision": "drop"}',
        '{"decision": "drop", "reason": ""}',
        '{"decision": "drop", "reason": null}',
        '{"decision": "drop", "reason": {"code": 1}}',
    ],
)
@pytest.mark.asyncio
async def test_drop_does_not_depend_on_reason(checker, world, body):
    checker.answer(body=body)

    result = await _forward(_instance(checker.url), [_message(world, 11, "need help")])

    assert result is False
    assert world.forwards == []


@pytest.mark.asyncio
async def test_long_multiline_reason_is_logged_short_on_one_line(
    checker, world, caplog
):
    checker.answer(decision="drop", reason="first\nsecond " + "z" * 1000)

    with caplog.at_level(logging.INFO):
        await _forward(_instance(checker.url), [_message(world, 11, "need help")])

    (line,) = [r.getMessage() for r in caplog.records if "first" in r.getMessage()]
    assert "first second" in line
    assert "\n" not in line
    assert line.count("z") < 250


@pytest.mark.asyncio
async def test_without_flush_check_nothing_is_asked(checker, world):
    inst = config_module.Instance(name="support", words=["help"], target_chat=1)

    assert await _forward(inst, [_message(world, 11, "need help")]) is True
    assert checker.requests == []
    assert world.forwards == [(11, 1)]


@pytest.mark.parametrize("deleted", [{11}, {12}])
@pytest.mark.asyncio
async def test_check_runs_after_the_deleted_message_check(
    checker, world, monkeypatch, deleted
):
    async def get_messages(chat, ids):
        return [None if i in deleted else SimpleNamespace(id=i) for i in ids]

    app.client.get_messages = get_messages
    messages = [_message(world, 11, "need help"), _message(world, 12, "context")]

    await _forward(_instance(checker.url, delete_check_ms=1), messages)

    if deleted == {11}:  # deleted trigger: batch cancelled before the check
        assert checker.requests == []
    else:
        assert checker.payloads[0]["text"] == f"{SOURCE}\n\nneed help\n"


class _Scheduler:
    def __init__(self):
        self.callbacks = []

    def __call__(self, delay, callback):
        self.callbacks.append(callback)
        return SimpleNamespace(cancel=lambda: None)


async def _wait_for_total(world, total):
    for _ in range(200):
        if world.stats.data["stats"]["total"] >= total:
            return
        await asyncio.sleep(0.01)
    raise AssertionError("batch was never counted")


@pytest.mark.parametrize("decision,forwarded", [("drop", 0), ("keep", 1)])
@pytest.mark.asyncio
async def test_debounced_batch_is_checked_at_flush(
    checker, world, monkeypatch, decision, forwarded
):
    checker.answer(decision=decision, reason="x")
    scheduler = _Scheduler()
    monkeypatch.setattr(
        app, "debounce_manager", DebounceManager(clock=lambda: 0.0, scheduler=scheduler)
    )
    inst = _instance(checker.url, debounce_ms=1000)
    messages = [_message(world, 11, "need help"), _message(world, 12, "more")]

    for m in messages:
        await app.process_message(inst, SimpleNamespace(message=m, chat_id=-100123))
    assert checker.requests == []
    scheduler.callbacks[-1]()
    await _wait_for_total(world, 2)

    assert checker.payloads[0]["text"] == f"{SOURCE}\n\nneed help\n\nmore\n"
    assert len(world.forwards) == 2 * forwarded
    assert world.stats.data["stats"]["forwarded_total"] == forwarded
    assert world.stats.data["stats"]["forwarded_words"] == forwarded
    assert _dropped(world) == 1 - forwarded


@pytest.mark.asyncio
async def test_dropped_message_is_not_counted_as_forwarded(checker, world):
    checker.answer(decision="drop", reason="x")
    inst = _instance(checker.url)
    m = _message(world, 11, "need help")

    await app.process_message(inst, SimpleNamespace(message=m, chat_id=-100123))

    assert world.forwards == []
    assert world.stats.data["stats"]["total"] == 1
    assert world.stats.data["stats"]["forwarded_total"] == 0
    assert _dropped(world) == 1
