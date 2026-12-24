import json
import logging
import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from telethon import types

from src import app, author_match
from src import config as config_module
from src import stats as stats_module

CARD = "https://example.invalid/contact/1"
NOW = datetime.now(timezone.utc)


@pytest.fixture
def world(monkeypatch, tmp_path):
    seen = SimpleNamespace(sent=[], fail=False, tmp=tmp_path)

    class DummyClient:
        async def send_message(self, dest, text, **kwargs):
            if seen.fail:
                raise ConnectionError("no network")
            seen.sent.append((dest, text, kwargs))

    async def fake_chat_name(value, safe=False):
        return "Example chat"

    async def no_llm(*args, **kwargs):
        raise AssertionError("author_match must not call the LLM")

    monkeypatch.setattr(app, "client", DummyClient())
    monkeypatch.setattr(app, "get_chat_name", fake_chat_name)
    monkeypatch.setattr(app, "match_prompt", no_llm)
    monkeypatch.setattr(app, "match_categories", no_llm)
    monkeypatch.setattr(author_match, "get_chat_name", fake_chat_name)
    monkeypatch.setattr(author_match, "SEEN_PATH", str(tmp_path / "seen.json"))
    tracker = stats_module.StatsTracker(
        str(tmp_path / "stats.json"), flush_interval=9999
    )
    monkeypatch.setattr(app, "stats", tracker)
    seen.contacts = tmp_path / "contacts.json"
    seen.exclude = tmp_path / "exclude.txt"
    write_contacts(seen.contacts, contact())
    return seen


def contact(contact_id=1, name="Иван Петров", usernames=("example_client",), ids=()):
    return {
        "id": contact_id,
        "name": name,
        "url": f"https://example.invalid/contact/{contact_id}",
        "usernames": list(usernames),
        "user_ids": list(ids),
    }


def write_contacts(path, *contacts):
    path.write_text(json.dumps({"contacts": list(contacts)}), encoding="utf-8")


def instance(world, **kwargs):
    kwargs.setdefault("target_chat", 5)
    return config_module.Instance(
        name="watch",
        words=["help"],
        author_match=config_module.AuthorMatch(
            file=str(world.contacts), exclude_file=str(world.exclude)
        ),
        **kwargs,
    )


def event(
    username="Example_Client",
    user_id=777,
    first_name="Ivan",
    text="need help with a visa",
    date=NOW,
    out=False,
    sender=None,
):
    sender = sender or types.User(
        id=user_id, username=username, first_name=first_name, last_name=None
    )
    message = SimpleNamespace(
        id=42,
        raw_text=text,
        sender=sender,
        date=date + timedelta(seconds=1),
        out=out,
        chat=SimpleNamespace(title="Example chat", username="example_chat"),
        chat_id=-100123,
        peer_id=SimpleNamespace(channel_id=123),
    )
    return SimpleNamespace(message=message, chat_id=-100123)


async def process(world, ev, **kwargs):
    await app.process_message(instance(world, **kwargs), ev)


@pytest.mark.asyncio
async def test_listed_author_is_sent_with_links(world):
    await process(world, event())

    [(dest, text, kwargs)] = world.sent
    assert dest == 5
    assert "Иван Петров (@Example_Client)" in text
    assert "Чат: Example chat" in text
    assert "need help with a visa" in text
    assert "https://t.me/example_chat/42" in text
    assert CARD in text
    assert "проверить" not in text
    assert kwargs["parse_mode"] is None


@pytest.mark.asyncio
async def test_match_by_id_without_username(world):
    write_contacts(world.contacts, contact(usernames=(), ids=(777,)))

    await process(world, event(username=None), target_chat=None, target_entity="t")

    [(dest, text, _)] = world.sent
    assert dest == "t"
    assert CARD in text


@pytest.mark.asyncio
async def test_unknown_author_and_channel_sender_are_ignored(world):
    await process(world, event(username="someone_else", user_id=1))
    channel = types.Channel(
        id=9, title="x", photo=None, date=NOW, username="example_client"
    )
    await process(world, event(sender=channel))
    await process(world, event(out=True))

    assert world.sent == []


@pytest.mark.asyncio
async def test_messages_older_than_the_start_are_ignored(world):
    await process(world, event(date=author_match.STARTED_AT - timedelta(minutes=1)))

    assert world.sent == []


@pytest.mark.asyncio
async def test_unlike_name_is_flagged(world):
    await process(world, event(first_name="Sunny Traveller"))

    assert "проверить, тот ли человек" in world.sent[0][1]
    assert "Sunny Traveller" in world.sent[0][1]


@pytest.mark.asyncio
async def test_cooldown_survives_restart_and_expires(world):
    await process(world, event())
    await process(world, event(date=NOW + timedelta(days=29)))
    assert len(world.sent) == 1
    # nothing is kept in memory: the record is on disk
    assert list(json.loads((world.tmp / "seen.json").read_text())) == ["watch:1"]

    await process(world, event(date=NOW + timedelta(days=31)))
    assert len(world.sent) == 2


@pytest.mark.asyncio
async def test_failed_send_does_not_start_cooldown(world):
    world.fail = True
    await process(world, event())
    world.fail = False

    await process(world, event())

    assert len(world.sent) == 1


@pytest.mark.asyncio
async def test_exclusions_and_contacts_are_reread(world):
    world.exclude.write_text("# partners\n1  # ad account\n", encoding="utf-8")
    await process(world, event())
    assert world.sent == []

    world.exclude.write_text("", encoding="utf-8")
    write_contacts(world.contacts, contact(2, usernames=("new_client",)))
    await process(world, event())
    await process(world, event(username="new_client"))

    [(_, text, _)] = world.sent
    assert "contact/2" in text


@pytest.mark.asyncio
@pytest.mark.parametrize("content", [None, "{broken", '{"contacts": []}', "[1]"])
async def test_bad_contacts_file_only_warns(world, caplog, content):
    if content is None:
        os.remove(world.contacts)
    else:
        world.contacts.write_text(content, encoding="utf-8")

    with caplog.at_level(logging.WARNING):
        await process(world, event())
        await process(world, event())

    assert world.sent == []
    warnings = [r for r in caplog.records if r.name == "src.author_match"]
    assert len(warnings) == 1


@pytest.mark.asyncio
async def test_config_is_parsed_and_validated():
    base = {"name": "watch", "target_chat": 5, "author_match": {"file": "data/c.json"}}

    [inst] = await config_module.load_instances({"instances": [base]})
    assert inst.author_match == config_module.AuthorMatch(
        file="data/c.json", exclude_file=None, cooldown_days=30
    )

    for broken in (
        {"author_match": {}},
        {"author_match": "data/c.json"},
        {"author_match": {"file": "f", "cooldown_days": -1}},
        {"author_match": {"file": "f", "cooldown_days": True}},
        {"author_match": {"file": "f", "exclude_file": 3}},
        {"target_chat": None},
    ):
        with pytest.raises(ValueError):
            await config_module.load_instances({"instances": [{**base, **broken}]})
