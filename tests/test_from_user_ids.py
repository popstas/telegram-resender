"""``from_user_ids`` sender filter and ``forward_replied_to``."""

from types import SimpleNamespace

import pytest

import src.app as app
import src.config as config_module
import src.prompts as prompts
import src.stats as stats_module
import src.telegram_utils as tgu

AUTHOR = 111
OTHER = 222


class Msg:
    def __init__(self, log, msg_id, sender_id, text="", parent=None, fail=False):
        self.log = log
        self.id = msg_id
        self.sender_id = sender_id
        self.raw_text = text
        self.chat_id = 1
        self.parent = parent
        self.reply_to = (
            SimpleNamespace(reply_to_msg_id=parent.id) if parent is not None else None
        )
        self.fail = fail

    async def forward_to(self, dest):
        if self.fail:
            raise RuntimeError("boom")
        self.log.append((dest, self.id))
        return SimpleNamespace(chat_id=dest, id=self.id)

    async def get_reply_message(self):
        if isinstance(self.parent, Msg):
            return self.parent
        if self.parent.error:
            raise self.parent.error
        return None


def missing_parent(error=None):
    return SimpleNamespace(id=1, error=error)


@pytest.fixture
def log(monkeypatch, tmp_path):
    async def fake_name(*args, **kwargs):
        return "n"

    monkeypatch.setattr(app, "get_chat_name", fake_name)
    monkeypatch.setattr(tgu, "get_chat_name", fake_name)
    monkeypatch.setattr(tgu, "get_message_source", fake_name)
    monkeypatch.setattr(app, "get_message_url", lambda msg: None)
    monkeypatch.setattr(
        app,
        "stats",
        stats_module.StatsTracker(str(tmp_path / "stats.json"), flush_interval=0),
    )
    return []


def instance(**kwargs):
    kwargs.setdefault("words", [])
    kwargs.setdefault("target_chat", 5)
    return app.Instance(name="a", no_forward_message=True, **kwargs)


async def process(inst, msg):
    await app.process_message(inst, SimpleNamespace(message=msg, chat_id=1))


@pytest.mark.asyncio
async def test_other_author_is_dropped_before_words_and_llm(monkeypatch, log):
    async def fail_match(*args, **kwargs):
        raise AssertionError("LLM must not be called")

    monkeypatch.setattr(app, "match_prompt", fail_match)
    inst = instance(
        words=["hello"], prompts=[prompts.Prompt(prompt="x")], from_user_ids=[AUTHOR]
    )
    await process(inst, Msg(log, 10, OTHER, "hello"))
    assert log == []


@pytest.mark.asyncio
@pytest.mark.parametrize("text", ["anything", ""])
async def test_author_alone_forwards_everything(log, text):
    inst = instance(from_user_ids=[AUTHOR])
    await process(inst, Msg(log, 10, AUTHOR, text))
    assert log == [(5, 10)]


@pytest.mark.asyncio
async def test_author_with_words_needs_a_word(log):
    inst = instance(words=["hello"], from_user_ids=[AUTHOR])
    await process(inst, Msg(log, 10, AUTHOR, "bye"))
    await process(inst, Msg(log, 11, AUTHOR, ""))
    await process(inst, Msg(log, 12, AUTHOR, "hello"))
    assert log == [(5, 12)]


@pytest.mark.asyncio
async def test_author_alone_respects_ignore_words(log):
    inst = instance(from_user_ids=[AUTHOR], ignore_words=["spam"])
    await process(inst, Msg(log, 10, AUTHOR, "spam"))
    assert log == []


@pytest.mark.asyncio
async def test_parent_goes_first_to_every_chat_destination(monkeypatch, log):
    async def fake_entity_name(*args, **kwargs):
        return "n"

    monkeypatch.setattr(app, "get_chat_name", fake_entity_name)
    inst = instance(
        from_user_ids=[AUTHOR], forward_replied_to=True, target_entity="@dest"
    )
    parent = Msg(log, 9, OTHER, "question")
    await process(inst, Msg(log, 10, AUTHOR, "answer", parent=parent))
    assert log == [(5, 9), (5, 10), ("@dest", 9), ("@dest", 10)]


@pytest.mark.asyncio
async def test_parent_of_listed_author_is_not_repeated(log):
    inst = instance(from_user_ids=[AUTHOR], forward_replied_to=True)
    parent = Msg(log, 9, AUTHOR, "first")
    await process(inst, Msg(log, 10, AUTHOR, "second", parent=parent))
    assert log == [(5, 10)]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "parent",
    [
        missing_parent(),
        missing_parent(RuntimeError("no access")),
        "forward_fails",
    ],
)
async def test_reply_is_forwarded_when_parent_is_unavailable(log, parent, caplog):
    caplog.set_level("INFO")
    if parent == "forward_fails":
        parent = Msg(log, 1, OTHER, "question", fail=True)
    inst = instance(from_user_ids=[AUTHOR], forward_replied_to=True)
    await process(inst, Msg(log, 10, AUTHOR, "answer", parent=parent))
    assert log == [(5, 10)]
    assert "Replied-to message" in caplog.text


@pytest.mark.asyncio
async def test_parent_already_in_debounce_batch_is_not_repeated(log):
    inst = instance(forward_replied_to=True)
    parent = Msg(log, 9, OTHER, "question")
    reply = Msg(log, 10, AUTHOR, "answer", parent=parent)
    await app._forward_messages(
        inst,
        [parent, reply],
        trigger_message=reply,
        used_word=None,
        used_prompt=None,
        used_score=0,
        used_quote=None,
        used_reasoning=None,
        used_trace_id=None,
    )
    assert log == [(5, 9), (5, 10)]


@pytest.mark.asyncio
async def test_without_new_keys_behaviour_is_unchanged(log):
    inst = instance(words=["hello"])
    parent = Msg(log, 9, OTHER, "question")
    await process(inst, Msg(log, 10, AUTHOR, "hello", parent=parent))
    await process(inst, Msg(log, 11, AUTHOR, ""))
    await process(instance(), Msg(log, 12, AUTHOR, "text"))
    assert log == [(5, 10)]


@pytest.mark.asyncio
async def test_config_is_parsed():
    default, configured = await config_module.load_instances(
        {
            "instances": [
                {"name": "a"},
                {
                    "name": "b",
                    "from_user_ids": [AUTHOR, -1001],
                    "forward_replied_to": True,
                },
            ]
        }
    )
    assert default.from_user_ids == []
    assert default.forward_replied_to is False
    assert configured.from_user_ids == [AUTHOR, -1001]
    assert configured.forward_replied_to is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "key,value",
    [
        ("from_user_ids", AUTHOR),
        ("from_user_ids", None),
        ("from_user_ids", ["111"]),
        ("from_user_ids", [True]),
        ("forward_replied_to", 1),
        ("forward_replied_to", "yes"),
    ],
)
async def test_config_is_validated(key, value):
    with pytest.raises(ValueError, match=key):
        await config_module.load_instances({"instances": [{key: value}]})
