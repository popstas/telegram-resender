import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import List

from telethon import TelegramClient, events, types
from telethon.errors import (
    ChatForwardsRestrictedError,
    MessageIdInvalidError,
    TypeNotFoundError,
)

from . import (
    author_match,
    categories,
    connect,
    flush_check,
    langfuse_utils,
    prompts,
    schedule,
    target_bot,
    target_file,
    telegram_utils,
    webhook,
)
from .categories import CategoryMatch, match_categories, reply_parent_id, top_category
from .config import (
    Instance,
    get_api_credentials,
    load_config,
    load_instances,
    parse_proxy,
)
from .debounce import DebounceManager
from .prompts import Prompt, match_prompt
from .seen_chats import seen_chats
from .stats import stats as global_stats
from .telegram_utils import (
    add_topic_from_folders,
    find_word,
    get_chat_name,
    get_folders_chat_ids,
    get_forward_message_text,
    get_message_url,
    mute_chats_from_folders,
    normalize_chat_ids,
    quoted_text,
    resolve_entities,
    word_in_text,
)
from .trace_ids import trace_ids

logger = logging.getLogger(__name__)

client: TelegramClient | None = None
config: dict = {}
instances: List[Instance] = []

langfuse = None

# Use shared stats tracker
stats = global_stats

# Per-instance/chat debounce batching (Feature B). Shared across all instances;
# keyed by (instance_name, chat_id) so instances and chats stay isolated.
debounce_manager = DebounceManager()

# Temporary chat subscriptions of claude-wt sessions; created in main().
connect_manager: connect.ConnectManager | None = None

NEGATIVE_REACTIONS = {"👎"}  # thumbs down
POSITIVE_REACTIONS = {"👍"}  # thumbs up

# Track messages already forwarded for reactions
forwarded_positive: set[tuple[int, int]] = set()
forwarded_negative: set[tuple[int, int]] = set()


def setup_logging(level: str = "info") -> None:
    """Configure logging for the application."""
    numeric_level = getattr(logging, level.upper(), logging.INFO)
    logging.basicConfig(level=numeric_level, format="%(levelname)s - %(message)s")
    logging.getLogger("telethon").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("openai").setLevel(logging.WARNING)
    logging.getLogger("langfuse").setLevel(logging.WARNING)
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    logging.getLogger("requests").setLevel(logging.WARNING)
    logging.getLogger("httpcore.http11").setLevel(logging.WARNING)
    logging.getLogger("httpcore.connection").setLevel(logging.WARNING)


async def update_instance_chat_ids(instance: Instance, first_run: bool = False) -> None:
    """Refresh chat IDs for a single instance."""
    folder_ids_raw = await get_folders_chat_ids(instance.folders)
    if instance.folders:
        folder_only = await normalize_chat_ids(set(folder_ids_raw))
        stats.set_folder_chats(instance.name, sorted(folder_only))
    else:
        stats.clear_folder_chats(instance.name)

    new_ids = set(folder_ids_raw)
    new_ids.update(instance.chat_ids)
    new_ids.update(await resolve_entities(instance.entities))
    instance.chat_ids = await normalize_chat_ids(new_ids)
    if instance.folder_mute:
        await mute_chats_from_folders(instance.folders)
        exit()
    if instance.folder_add_topic:
        await add_topic_from_folders(instance.folders, instance.folder_add_topic)
        exit()
    log_level = logging.INFO if first_run else logging.DEBUG
    logger.log(
        log_level,
        "Instance '%s': listening to %d chats from %d folders and %d entities",
        instance.name,
        len(instance.chat_ids),
        len(instance.folders),
        len(instance.entities),
    )


async def rescan_loop(instance: Instance, interval: int = 3600) -> None:
    """Periodically rescan folders for chat IDs."""
    global config
    while True:
        await asyncio.sleep(interval)
        config = load_config()
        prompts.config.update(config)
        categories.config.update(config)
        await update_instance_chat_ids(instance, False)


PROTECTED_MEDIA_NOTE = "[media from a protected chat: forwarding is disabled there]"


async def _forward_or_copy(msg, dest):
    """Forward ``msg`` to ``dest``; for a protected chat, send its text instead.

    Chats with forwarding disabled reject ``forward_to``. The copy keeps the
    text formatting; a message without text gets a short note. A message
    deleted in the source chat is not sent: the result is ``None``.
    """
    try:
        return await msg.forward_to(dest)
    except MessageIdInvalidError:
        logger.info("Message %s was deleted in the source chat, not sent", msg.id)
        return None
    except ChatForwardsRestrictedError:
        text = getattr(msg, "message", None) or getattr(msg, "raw_text", None)
        if not text:
            return await client.send_message(dest, PROTECTED_MEDIA_NOTE)
        return await client.send_message(
            dest, text, formatting_entities=getattr(msg, "entities", None)
        )


async def _drop_deleted(inst: Instance, messages: list) -> list:
    """Wait ``inst.delete_check_ms``, then keep the messages still in the chat.

    Antispam bots and moderators delete spam within seconds. When the check
    itself fails, every message is kept.
    """
    await asyncio.sleep(inst.delete_check_ms / 1000)
    chat_id = getattr(messages[0], "chat_id", None)
    try:
        fresh = await client.get_messages(chat_id, ids=[m.id for m in messages])
    except Exception as exc:  # pylint: disable=broad-except
        logger.warning("Deleted-message check failed, forwarding anyway: %s", exc)
        return messages
    alive = {m.id for m in fresh if m is not None}
    return [m for m in messages if m.id in alive]


async def _load_replied(inst: Instance, msg, batch_ids: set):
    """Message to forward before ``msg``: the one it replies to, or ``None``.

    ``None`` also when that message is already in the target chat: it is part of
    the batch, or its author is in ``inst.from_user_ids``.
    """
    parent_id = reply_parent_id(getattr(msg, "reply_to", None))
    if parent_id is None or parent_id in batch_ids:
        return None
    try:
        parent = await msg.get_reply_message()
    except Exception as exc:  # pylint: disable=broad-except
        logger.warning("Replied-to message of %s not loaded: %s", msg.id, exc)
        return None
    if parent is None:
        logger.info("Replied-to message of %s is unavailable", msg.id)
        return None
    if parent.sender_id in inst.from_user_ids:
        return None
    return parent


async def _forward_messages(
    inst: Instance,
    messages: list,
    *,
    trigger_message,
    used_word: str | None,
    used_prompt: Prompt | None,
    used_score: int,
    used_quote: str | None,
    used_reasoning: str | None,
    used_trace_id: str | None,
    used_category: CategoryMatch | None = None,
) -> bool:
    """Forward a batch of messages to every destination with a single header.

    The header is built from ``trigger_message`` and sent once per destination
    (unless ``inst.no_forward_message``); each message in ``messages`` is then
    forwarded in chronological order. The trigger's forwarded copy receives the
    ``trace_id`` and the webhook fires once for the trigger. With
    ``inst.forward_replied_to`` a reply is preceded by the message it answers
    (``target_chat``/``target_entity`` only).

    With ``inst.delete_check_ms`` the batch waits first and drops messages
    deleted in the meantime; a deleted trigger cancels the whole batch, header
    and webhook included. With ``inst.flush_check`` an external service may then
    drop the batch before any destination gets it. Returns ``False`` when nothing
    was sent for one of these reasons.
    """
    if inst.delete_check_ms > 0:
        messages = await _drop_deleted(inst, messages)
        if not any(m is trigger_message for m in messages):
            logger.info(
                "Message %s for %s was deleted within %s ms, not forwarded",
                trigger_message.id,
                inst.name,
                inst.delete_check_ms,
            )
            return False
    if inst.flush_check is not None and not await flush_check.check_batch(
        inst.flush_check, inst.name, messages, trigger_message
    ):
        stats.add_flush_check_dropped(inst.name)
        return False
    source_name = await get_chat_name(
        getattr(trigger_message, "chat_id", None), safe=True
    )
    text = None
    try:
        if not inst.no_forward_message:
            text = await get_forward_message_text(
                trigger_message,
                prompt=used_prompt,
                score=used_score,
                word=used_word,
                quote=used_quote,
                reasoning=used_reasoning,
                category=used_category,
                show_category=inst.forward_message_show_category,
                message_template=inst.message_template,
                show_trigger=inst.forward_message_show_trigger,
                show_source=inst.forward_message_show_source,
                prefix=inst.forward_message_prefix,
                suffix=inst.forward_message_suffix,
            )
        destinations = []
        dest_names = []
        if inst.target_chat is not None:
            destinations.append(inst.target_chat)
            dest_names.append(await get_chat_name(inst.target_chat, safe=True))
        if inst.target_entity:
            destinations.append(inst.target_entity)
            dest_names.append(await get_chat_name(inst.target_entity, safe=True))
        replied = {}
        if inst.forward_replied_to and destinations:
            batch_ids = {m.id for m in messages}
            for msg in messages:
                replied[msg.id] = await _load_replied(inst, msg, batch_ids)
        for dest, dname in zip(destinations, dest_names):
            if not inst.no_forward_message and text:
                await client.send_message(dest, text)
            for msg in messages:
                if replied.get(msg.id):
                    try:
                        await _forward_or_copy(replied[msg.id], dest)
                    except Exception as exc:  # pylint: disable=broad-except
                        logger.warning(
                            "Replied-to message of %s not forwarded to %s: %s",
                            msg.id,
                            dname,
                            exc,
                        )
                forwarded = await _forward_or_copy(msg, dest)
                if forwarded is None:
                    continue
                if msg is trigger_message and forwarded and used_trace_id:
                    trace_ids.set(forwarded.chat_id, forwarded.id, used_trace_id)
                f_url = get_message_url(forwarded) if forwarded else None
                logger.info(
                    "Forwarded message %s from %s to %s for %s (target url: %s)",
                    msg.id,
                    source_name,
                    dname,
                    inst.name,
                    f_url,
                )
    except Exception as exc:  # pylint: disable=broad-except
        logger.error("Failed to forward message: %s", exc)
    if inst.target_webhook is not None:
        await webhook.send_webhook(
            inst.target_webhook,
            trigger_message,
            category=used_category.category if used_category else None,
        )
    if inst.target_file is not None:
        await target_file.write_batch(inst.target_file, messages, trigger_message)
    if inst.target_bot is not None:
        await target_bot.send_batch(
            inst.target_bot, text, messages, proxy_url=config.get("proxy_url")
        )
    return True


async def _debounce_message(
    inst: Instance,
    chat_id: int,
    message,
    *,
    forward: bool,
    used_word: str | None,
    used_prompt: Prompt | None,
    used_score: int,
    used_quote: str | None,
    used_reasoning: str | None,
    used_trace_id: str | None,
    used_category: CategoryMatch | None = None,
) -> None:
    """Buffer ``message`` for debounced delivery (Feature B).

    Every message reaching this stage is buffered. A trigger (``forward`` True)
    activates the per-``(instance, chat)`` batch and captures the header context;
    after ``debounce_ms`` of silence the whole batch is delivered via
    :func:`_forward_messages` and the trigger's ``forwarded=True`` stats fire then.
    Non-trigger messages keep their immediate ``forwarded=False`` stats increment.
    """

    key = (inst.name, chat_id)
    header_ctx = {
        "trigger_message": message,
        "used_word": used_word,
        "used_prompt": used_prompt,
        "used_score": used_score,
        "used_quote": used_quote,
        "used_reasoning": used_reasoning,
        "used_trace_id": used_trace_id,
        "used_category": used_category,
    }

    async def flush_cb(batch: list, ctx: dict) -> None:
        if ctx["used_word"] is not None and not await _word_batch_allowed(
            inst, batch, ctx["used_prompt"]
        ):
            return
        forwarded = await _forward_messages(
            inst,
            batch,
            trigger_message=ctx["trigger_message"],
            used_word=ctx["used_word"],
            used_prompt=ctx["used_prompt"],
            used_score=ctx["used_score"],
            used_quote=ctx["used_quote"],
            used_reasoning=ctx["used_reasoning"],
            used_trace_id=ctx["used_trace_id"],
            used_category=ctx.get("used_category"),
        )
        stats.increment(
            inst.name,
            forwarded=forwarded,
            used_word=ctx["used_word"] is not None,
            used_prompt=ctx["used_prompt"] is not None,
            used_category=ctx.get("used_category") is not None,
        )

    debounce_manager.add_message(
        key,
        message,
        debounce_ms=inst.debounce_ms,
        is_trigger=forward,
        header_ctx=header_ctx,
        flush_cb=flush_cb,
    )

    # Trigger side effects (forwarded stats, webhook, trace) are deferred to the
    # flush above; non-trigger messages still count immediately as not forwarded.
    if not forward:
        stats.increment(
            inst.name,
            forwarded=False,
            used_word=used_word is not None,
            used_prompt=used_prompt is not None,
            used_category=used_category is not None,
        )


async def get_reply_text(message) -> str | None:
    """Text of the message ``message`` replies to (quotes marked), or ``None``."""
    if reply_parent_id(getattr(message, "reply_to", None)) is None:
        return None
    try:
        parent = await message.get_reply_message()
    except Exception as exc:
        logger.warning("Failed to load reply parent of %s: %s", message.id, exc)
        return None
    return (quoted_text(parent) or None) if parent else None


async def get_owner_context(
    chat_id: int, before_id: int, limit: int, max_age_hours: int = 24
) -> list[str]:
    """Last ``limit`` fresh outgoing texts of the chat before ``before_id``.

    Oldest first; ``[]`` when there are none or the request fails.
    """
    if limit <= 0:
        return []
    try:
        messages = await client.get_messages(chat_id, limit=20, max_id=before_id)
        threshold = datetime.now(timezone.utc) - timedelta(hours=max_age_hours)
        texts = []
        for m in messages:
            if m is None or not m.out or m.date < threshold:
                continue
            text = quoted_text(m)
            if text:
                texts.append(text)
    except Exception as exc:
        logger.warning("Failed to load owner context of chat %s: %s", chat_id, exc)
        return []
    return list(reversed(texts[:limit]))


async def gate_batch(inst: Instance, batch: list) -> tuple[bool, CategoryMatch | None]:
    """Run the ``after_words`` gate over a word-triggered batch.

    Returns ``(send, match)``. The gate only vetoes: it fails open (``send`` is
    True) when ``after_words`` is off, the batch carries an attachment without
    text, there is no text, or the classification failed. In ``shadow`` mode a
    rejection is only logged.
    """
    gate = inst.categories
    if not gate or not gate.after_words:
        return True, None
    chat_id = getattr(batch[0], "chat_id", None)
    ids = [m.id for m in batch]
    texts = []
    for m in batch:
        text = quoted_text(m) or ""
        if text.strip():
            texts.append(text)
        elif target_file.media_type(m) is not None:
            chat_name = await get_chat_name(chat_id, safe=True)
            logger.info(
                "gate bypassed: attachment without text in batch %s %s",
                chat_name,
                ids,
            )
            return True, None
    if not texts:
        return True, None
    chat_name = await get_chat_name(chat_id, safe=True)
    owner_previous = None
    if gate.owner_context > 0 and chat_id is not None:
        owner_previous = await get_owner_context(
            chat_id, batch[0].id, gate.owner_context
        )
    match = await match_categories(
        gate,
        "\n".join(texts),
        chat_name,
        owner_previous=owner_previous,
    )
    if match is None:
        return True, None
    stats.add_typesafe_tokens(inst.name, match.input_tokens)
    winner = top_category(match.probabilities)
    if match.forward:
        logger.info(
            "gate forwarded batch %s %s %s: %s p_forward=%.2f",
            inst.name,
            chat_name,
            ids,
            winner,
            match.p_forward,
        )
        return True, match
    logger.info(
        "gate %s batch %s %s %s: %s p_forward=%.2f probabilities=%s",
        "shadow: would reject" if gate.shadow else "rejected",
        inst.name,
        chat_name,
        ids,
        winner,
        match.p_forward,
        match.probabilities,
    )
    return gate.shadow, match


async def _word_batch_allowed(
    inst: Instance, batch: list, used_prompt: Prompt | None
) -> bool:
    """Run the ``after_words`` gate on a word-triggered batch.

    Fail-open: any error inside the gate step logs a warning and lets the batch
    through. On a veto the not-forwarded stats are counted and ``False`` returned.
    """
    try:
        send, _ = await gate_batch(inst, batch)
    except Exception as exc:  # pylint: disable=broad-except
        logger.warning(
            "gate failed for batch %s of %s, sending anyway: %s",
            [m.id for m in batch],
            inst.name,
            exc,
            exc_info=True,
        )
        return True
    if not send:
        stats.increment(
            inst.name,
            forwarded=False,
            used_word=True,
            used_prompt=used_prompt is not None,
            used_category=True,
        )
    return send


async def process_message(inst: Instance, event: events.NewMessage.Event) -> None:
    """Handle a new message for a specific instance."""
    message = event.message
    if not schedule.is_active(inst.schedule, inst.timezone):
        logger.debug(
            "Ignoring message %s for %s: outside its schedule", message.id, inst.name
        )
        return
    if inst.from_user_ids and message.sender_id not in inst.from_user_ids:
        return
    if message.raw_text and word_in_text(inst.ignore_words, message.raw_text):
        logger.debug(
            "Ignoring message %s for %s due to ignore_words",
            message.id,
            inst.name,
        )
        return
    if message.raw_text and word_in_text(inst.negative_words, message.raw_text):
        logger.debug(
            "Ignoring message %s for %s due to negative_words",
            message.id,
            inst.name,
        )
        return
    if inst.author_match is not None:
        # The author alone decides: no words, prompts or categories, no LLM cost.
        sent = await author_match.deliver(client, inst, event)
        stats.increment(inst.name, forwarded=sent, used_word=False, used_prompt=False)
        return
    chat_name = await get_chat_name(event.chat_id, safe=True)
    forward = False
    used_word: str | None = None
    used_prompt: Prompt | None = None
    used_score = 0
    used_quote: str | None = None
    used_reasoning: str | None = None
    used_trace_id: str | None = None
    used_category: CategoryMatch | None = None

    if inst.from_user_ids and not (inst.words or inst.categories or inst.prompts):
        forward = True  # the author alone is the rule, media without text included
    elif message.raw_text:
        w = find_word(inst.words, message.raw_text)
        if w:
            forward = True
            used_word = w
        elif inst.categories and not inst.categories.after_words:
            reply_to = (
                await get_reply_text(message) if inst.categories.reply_context else None
            )
            # Quotes are marked with "> " so the gate tells the author's text
            # from the quoted comment; words and prompts see the plain text.
            match = await match_categories(
                inst.categories, quoted_text(message), chat_name, reply_to=reply_to
            )
            if match:
                stats.add_typesafe_tokens(inst.name, match.input_tokens)
            if match and match.forward:
                forward = True
                used_category = match
        if not forward:
            for p in inst.prompts:
                res = await match_prompt(p, message.raw_text, inst.name, chat_name)
                sc = res.score
                trace_id = res.trace_id
                if sc > used_score:
                    used_score = sc
                    used_prompt = p
                    used_quote = res.quote
                    used_reasoning = res.reasoning
                    used_trace_id = trace_id
                if sc >= (p.threshold or 4):
                    forward = True
                    break
    chat_id = getattr(event, "chat_id", None)
    if forward and inst.once_per_chat:
        if chat_id is not None:
            now = datetime.now()
            if seen_chats.should_forward(inst.name, chat_id, now, inst.reset_hour):
                seen_chats.record(inst.name, chat_id, now)
            else:
                logger.debug(
                    "Suppressing message %s for %s: already forwarded from chat %s today",
                    message.id,
                    inst.name,
                    chat_id,
                )
                forward = False

    if inst.debounce_ms > 0 and chat_id is not None:
        await _debounce_message(
            inst,
            chat_id,
            message,
            forward=forward,
            used_word=used_word,
            used_prompt=used_prompt,
            used_score=used_score,
            used_quote=used_quote,
            used_reasoning=used_reasoning,
            used_trace_id=used_trace_id,
            used_category=used_category,
        )
        return

    if (
        forward
        and used_word is not None
        and not await _word_batch_allowed(inst, [message], used_prompt)
    ):
        return
    if forward:
        forward = await _forward_messages(
            inst,
            [message],
            trigger_message=message,
            used_word=used_word,
            used_prompt=used_prompt,
            used_score=used_score,
            used_quote=used_quote,
            used_reasoning=used_reasoning,
            used_trace_id=used_trace_id,
            used_category=used_category,
        )
    else:
        logger.debug(
            "Message %s from %s not forwarded for %s",
            message.id,
            chat_name,
            inst.name,
        )
    stats.increment(
        inst.name,
        forwarded=forward,
        used_word=used_word is not None,
        used_prompt=used_prompt is not None,
        used_category=used_category is not None,
    )


async def handle_reaction(update: "types.UpdateMessageReactions") -> None:
    """Forward reacted messages to true/false positive entities."""

    if not update or not hasattr(update, "reactions"):
        return

    emojis: list[str] = []
    for rc in getattr(update.reactions, "results", []):
        reaction = getattr(rc, "reaction", None)
        if isinstance(reaction, types.ReactionEmoji):
            emojis.append(reaction.emoticon)

    positive = any(e in POSITIVE_REACTIONS for e in emojis)
    negative = any(e in NEGATIVE_REACTIONS for e in emojis)
    if not (positive or negative):
        return

    peer_id = await telegram_utils.to_event_chat_id(update.peer)
    key = (peer_id, update.msg_id)

    if positive and key in forwarded_positive:
        logger.debug("Skip message %s already forwarded as positive", key)
        return
    if negative and key in forwarded_negative:
        logger.debug("Skip message %s already forwarded as negative", key)
        return

    for inst in instances:
        if not inst.target_entity:
            continue
        entity = await telegram_utils.get_entity(inst.target_entity)
        target_id = await telegram_utils.to_event_chat_id(entity)
        if peer_id != target_id:
            continue

        dest = None
        if positive:
            dest = inst.true_positive_entity
        elif negative:
            dest = inst.false_positive_entity
        if not dest:
            continue

        message = await client.get_messages(update.peer, ids=update.msg_id)
        if not message:
            return
        trace_id = trace_ids.get(peer_id, message.id)
        forwarded = await message.forward_to(dest)
        if forwarded and trace_id:
            trace_ids.set(forwarded.chat_id, forwarded.id, trace_id)
        if positive:
            forwarded_positive.add(key)
        elif negative:
            forwarded_negative.add(key)
        f_url = get_message_url(forwarded) if forwarded else None
        logger.info(
            "Forwarded message %s from %s to %s for %s (target url: %s)",
            message.id,
            inst.target_entity,
            dest,
            inst.name,
            f_url,
        )
        break


async def run_until_disconnected_resilient(
    tg_client: TelegramClient, backoff_seconds: float = 2.0
) -> None:
    """Run the Telethon update loop, restarting on unknown TL constructors.

    Telegram introduces new TL types continuously. If the installed Telethon
    version doesn't yet know one, the update loop raises ``TypeNotFoundError``
    via ``_updates_error`` and disconnects. Reconnect and keep listening so the
    bot stays up. All other exceptions propagate.
    """
    while True:
        try:
            await tg_client.run_until_disconnected()
            return
        except TypeNotFoundError as exc:
            logger.warning(
                "Telethon could not parse a TL object (%s); reconnecting. "
                "Upgrade telethon if this keeps happening.",
                exc,
            )
            # Telethon disconnects on _updates_error; clear and reconnect so
            # the next iteration can resume listening.
            try:
                tg_client._updates_error = None
            except AttributeError:
                pass
            await asyncio.sleep(backoff_seconds)
            connect = getattr(tg_client, "connect", None)
            is_connected = getattr(tg_client, "is_connected", None)
            if callable(connect) and (not callable(is_connected) or not is_connected()):
                await connect()


async def main() -> None:
    global client, instances, config, connect_manager
    config = load_config()
    prompts.config.update(config)
    categories.config.update(config)
    global langfuse
    langfuse = langfuse_utils.init_langfuse(config)
    prompts.langfuse = langfuse

    setup_logging(config.get("log_level", "info"))

    api_id, api_hash, session_name = get_api_credentials(config)

    proxy = parse_proxy(config["proxy_url"]) if config.get("proxy_url") else None
    client = TelegramClient(session_name, api_id, api_hash, proxy=proxy)
    telegram_utils.client = client
    await client.start()
    await telegram_utils.warm_entity_cache()

    prompts.stats = stats

    instances = await load_instances(config)
    await prompts.load_langfuse_prompts(instances)
    for inst in instances:
        await update_instance_chat_ids(inst, True)
        asyncio.create_task(rescan_loop(inst))

    @client.on(events.Raw(types.UpdateMessageReactions))
    async def reaction_event_handler(update) -> None:
        await handle_reaction(update)

    connect_manager = connect.ConnectManager(connect.ROOT, client)
    connect_task = asyncio.create_task(connect_manager.run())

    @client.on(events.NewMessage)
    async def handler(event: events.NewMessage.Event) -> None:
        # Before any ignore filter: a subscribed chat delivers every author.
        await connect_manager.handle(event)
        sender = getattr(event.message, "sender", None)
        if sender is None:
            try:
                sender = await event.get_sender()
            except Exception:  # pylint: disable=broad-except
                logger.debug(
                    "Failed to resolve sender for chat %s msg %s",
                    getattr(event, "chat_id", None),
                    getattr(event.message, "id", None),
                    exc_info=True,
                )
                sender = None
        username = getattr(sender, "username", None)
        user_id = getattr(sender, "id", None)
        if user_id and user_id in config.get("ignore_user_ids", []):
            logger.debug("Ignoring message from id %s", user_id)
            return

        is_bot = bool(username and username.lower().endswith("bot"))
        global_ignore_bots = config.get("ignore_bots", False)
        global_ignore = config.get("ignore_usernames", [])
        for inst in instances:
            if event.chat_id not in inst.chat_ids:
                continue
            # Checked before ignore_usernames: a bot never counts as an owner
            # reply, so it never cancels a debounce batch.
            ignore_bots = (
                inst.ignore_bots if inst.ignore_bots is not None else global_ignore_bots
            )
            if is_bot and ignore_bots:
                logger.debug("Ignoring bot @%s for instance %s", username, inst.name)
                continue
            effective_ignore = (
                inst.ignore_usernames_override
                if inst.ignore_usernames_override is not None
                else global_ignore
            )
            if username and username.lower() in [u.lower() for u in effective_ignore]:
                logger.debug(
                    "Ignoring message from @%s for instance %s", username, inst.name
                )
                if (
                    inst.cancel_on_owner_reply
                    and inst.debounce_ms > 0
                    and event.chat_id is not None
                ):
                    debounce_manager.cancel((inst.name, event.chat_id))
                continue
            if not username and effective_ignore:
                logger.debug(
                    "No username for sender id=%s in chat %s; ignore list not applied for instance %s",
                    user_id,
                    event.chat_id,
                    inst.name,
                )
            await process_message(inst, event)

    await run_until_disconnected_resilient(client)
    connect_task.cancel()
