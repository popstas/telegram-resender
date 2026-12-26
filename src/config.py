import os
import re
from dataclasses import dataclass, field
from typing import List, Optional, Set
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import yaml

from .prompts import Prompt
from .schedule import ScheduleWindow, parse_schedule, parse_timezone
from .telegram_utils import _safe_format

# Allow overriding config path via environment variable
CONFIG_PATH = os.environ.get("CONFIG_PATH", os.path.join("data", "config.yml"))


@dataclass
class FolderTopic:
    """Configuration for automatically created folder topics."""

    name: str
    message: str | None = None
    username: str | None = None


@dataclass
class TargetWebhook:
    """Configuration for forwarding matched messages to an HTTP webhook."""

    url: str
    format: str = "text"


@dataclass
class TargetFile:
    """Configuration for writing each forwarded batch to its own inbox file."""

    dir: str


@dataclass
class FlushCheck:
    """External HTTP check asked before a batch is delivered."""

    url: str
    timeout_ms: int = 10000


@dataclass
class TargetBot:
    """Configuration for sending matched batches through a Telegram bot."""

    chat_id: int | str
    token: str


@dataclass
class AuthorMatch:
    """Alert when the author of a message is on a local contacts list."""

    file: str
    exclude_file: str | None = None
    cooldown_days: int = 30


@dataclass
class CategoriesGate:
    """TypeSafe categories gate: classify a message into named categories."""

    instructions: str
    forward: dict[str, str | None]
    reject: dict[str, str | None] = field(default_factory=dict)
    threshold: float = 0.5
    model: str = "jev-latest"
    reply_context: bool = False
    after_words: bool = False
    shadow: bool = False
    owner_context: int = 0


@dataclass
class Instance:
    """Configuration for a single monitoring instance."""

    name: str
    words: List[str]
    negative_words: List[str] = field(default_factory=list)
    ignore_words: List[str] = field(default_factory=list)
    target_chat: int | None = None
    target_entity: str | None = None
    target_webhook: TargetWebhook | None = None
    target_file: TargetFile | None = None
    target_bot: TargetBot | None = None
    flush_check: FlushCheck | None = None
    false_positive_entity: str | None = None
    true_positive_entity: str | None = None
    folders: List[str] = field(default_factory=list)
    entities: List[str] = field(default_factory=list)
    from_user_ids: List[int] = field(default_factory=list)  # empty = any sender
    forward_replied_to: bool = False
    chat_ids: Set[int] = field(default_factory=set)
    folder_mute: bool = False
    no_forward_message: bool = False
    ignore_usernames_override: Optional[List[str]] = None
    ignore_bots: bool | None = None  # None = use the global ignore_bots
    once_per_chat: bool = False
    reset_hour: int = 6
    debounce_ms: int = 0
    delete_check_ms: int = 0
    message_template: str | None = None
    forward_message_show_trigger: bool = True
    forward_message_show_category: bool = True
    forward_message_show_source: bool = True
    forward_message_prefix: str = ""
    forward_message_suffix: str = ""
    cancel_on_owner_reply: bool = True
    prompts: List[Prompt] = field(default_factory=list)
    folder_add_topic: List[FolderTopic] = field(default_factory=list)
    categories: CategoriesGate | None = None
    author_match: AuthorMatch | None = None
    schedule: List[ScheduleWindow] = field(default_factory=list)
    timezone: ZoneInfo | None = None


def parse_proxy(proxy_url: str) -> Optional[tuple]:
    """Parse a proxy URL into a Telethon-compatible proxy tuple.

    Supported schemes: http, socks4, socks5.
    Returns (proxy_type, host, port) or (proxy_type, host, port, True, user, pass).
    """
    import python_socks

    scheme_map = {
        "http": python_socks.ProxyType.HTTP,
        "https": python_socks.ProxyType.HTTP,
        "socks4": python_socks.ProxyType.SOCKS4,
        "socks5": python_socks.ProxyType.SOCKS5,
    }

    parsed = urlparse(proxy_url)
    scheme = (parsed.scheme or "").lower()
    proxy_type = scheme_map.get(scheme)
    if proxy_type is None:
        raise ValueError(f"Unsupported proxy scheme: {scheme!r}")

    host = parsed.hostname or ""
    port = parsed.port or 1080

    if parsed.username:
        return (proxy_type, host, port, True, parsed.username, parsed.password or "")
    return (proxy_type, host, port)


def load_config() -> dict:
    """Load YAML configuration from CONFIG_PATH."""
    if not os.path.exists(CONFIG_PATH):
        raise FileNotFoundError(f"Config file not found: {CONFIG_PATH}")
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    return data or {}


def get_api_credentials(config: dict) -> tuple:
    """Retrieve Telegram API credentials from configuration."""
    try:
        api_id = int(config["api_id"])
        api_hash = config["api_hash"]
    except KeyError as exc:
        raise RuntimeError("api_id and api_hash must be set in config") from exc
    session = config.get("session", "data/session")
    return api_id, api_hash, session


_CATEGORY_NAME_RE = re.compile(r"^[a-z0-9_]+$")


def _parse_category_map(cfg: dict, key: str, required: bool) -> dict[str, str | None]:
    raw = cfg.get(key)
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError(f"categories.{key} must be a mapping, got {raw!r}")
    if required and not raw:
        raise ValueError(f"categories.{key} must be a non-empty mapping")
    result: dict[str, str | None] = {}
    for name, desc in raw.items():
        if not isinstance(name, str) or not _CATEGORY_NAME_RE.match(name):
            raise ValueError(
                f"categories.{key} name must be lowercase [a-z0-9_], got {name!r}"
            )
        if desc is not None and not isinstance(desc, str):
            raise ValueError(
                f"categories.{key}.{name} must be a string or null, got {desc!r}"
            )
        result[name] = desc
    return result


def _parse_categories(cfg: dict | None) -> CategoriesGate | None:
    if cfg is None:
        return None
    if not isinstance(cfg, dict):
        raise ValueError(f"categories must be a mapping, got {cfg!r}")
    instructions = cfg.get("instructions")
    if not isinstance(instructions, str) or not instructions.strip():
        raise ValueError("categories.instructions must be a non-empty string")
    forward = _parse_category_map(cfg, "forward", required=True)
    reject = _parse_category_map(cfg, "reject", required=False)
    dup = sorted(set(forward) & set(reject))
    if dup:
        raise ValueError(f"categories.forward and categories.reject overlap: {dup}")
    threshold = cfg.get("threshold", 0.5)
    if (
        not isinstance(threshold, (int, float))
        or isinstance(threshold, bool)
        or not 0 < threshold <= 1
    ):
        raise ValueError(
            f"categories.threshold must be a number in (0, 1], got {threshold!r}"
        )
    model = cfg.get("model", "jev-latest")
    if not isinstance(model, str) or not model.strip():
        raise ValueError(f"categories.model must be a non-empty string, got {model!r}")
    reply_context = cfg.get("reply_context", False)
    if not isinstance(reply_context, bool):
        raise ValueError(
            f"categories.reply_context must be a boolean, got {reply_context!r}"
        )
    after_words = cfg.get("after_words", False)
    if not isinstance(after_words, bool):
        raise ValueError(
            f"categories.after_words must be a boolean, got {after_words!r}"
        )
    shadow = cfg.get("shadow", False)
    if not isinstance(shadow, bool):
        raise ValueError(f"categories.shadow must be a boolean, got {shadow!r}")
    owner_context = cfg.get("owner_context", 0)
    if (
        not isinstance(owner_context, int)
        or isinstance(owner_context, bool)
        or owner_context < 0
    ):
        raise ValueError(
            f"categories.owner_context must be a non-negative integer, "
            f"got {owner_context!r}"
        )
    return CategoriesGate(
        instructions=instructions,
        forward=forward,
        reject=reject,
        threshold=float(threshold),
        model=model,
        reply_context=reply_context,
        after_words=after_words,
        shadow=shadow,
        owner_context=owner_context,
    )


def _parse_flush_check(cfg) -> FlushCheck | None:
    if cfg is None:
        return None
    url = cfg.get("url") if isinstance(cfg, dict) else None
    if not isinstance(url, str) or not url:
        raise ValueError(
            f"flush_check.url is required when flush_check is set, got {cfg!r}"
        )
    timeout_ms = cfg.get("timeout_ms", FlushCheck.timeout_ms)
    if (
        not isinstance(timeout_ms, int)
        or isinstance(timeout_ms, bool)
        or timeout_ms <= 0
    ):
        raise ValueError(
            f"flush_check.timeout_ms must be an integer > 0, got {timeout_ms!r}"
        )
    return FlushCheck(url=url, timeout_ms=timeout_ms)


def _parse_author_match(cfg) -> AuthorMatch | None:
    if cfg is None:
        return None
    path = cfg.get("file") if isinstance(cfg, dict) else None
    if not isinstance(path, str) or not path:
        raise ValueError(
            f"author_match.file is required when author_match is set, got {cfg!r}"
        )
    exclude_file = cfg.get("exclude_file")
    if exclude_file is not None and not isinstance(exclude_file, str):
        raise ValueError(
            f"author_match.exclude_file must be a string, got {exclude_file!r}"
        )
    days = cfg.get("cooldown_days", AuthorMatch.cooldown_days)
    if not isinstance(days, int) or isinstance(days, bool) or days < 0:
        raise ValueError(
            f"author_match.cooldown_days must be an integer >= 0, got {days!r}"
        )
    return AuthorMatch(file=path, exclude_file=exclude_file, cooldown_days=days)


def _parse_target_bot(cfg, bot_token: str | None) -> TargetBot | None:
    """Parse ``target_bot``; the token comes from it or from global ``bot_token``."""
    if cfg is None:
        return None
    chat_id = cfg.get("chat_id") if isinstance(cfg, dict) else None
    valid_int = isinstance(chat_id, int) and not isinstance(chat_id, bool)
    if not valid_int and not (isinstance(chat_id, str) and chat_id):
        raise ValueError(
            "target_bot.chat_id (int or @username) is required when target_bot "
            f"is set, got {cfg!r}"
        )
    token = cfg.get("token") or bot_token
    if not isinstance(token, str) or not token:
        raise ValueError(
            "target_bot needs a token: set global bot_token or target_bot.token"
        )
    return TargetBot(chat_id=chat_id, token=token)


async def load_instances(config: dict) -> List[Instance]:
    """Parse instance configurations from config."""
    bot_token = config.get("bot_token")
    global_tz = parse_timezone(config.get("timezone"))
    if "instances" not in config:
        config = {
            "instances": [
                {
                    "name": "default",
                    "folders": config.get("folders", []),
                    "chat_ids": config.get("chat_ids", []),
                    "entities": config.get("entities", []),
                    "words": config.get("words", []),
                    "negative_words": config.get("negative_words", []),
                    "ignore_words": config.get("ignore_words", []),
                    "target_chat": config.get("target_chat"),
                    "target_entity": config.get("target_entity"),
                    "false_positive_entity": config.get("false_positive_entity"),
                    "true_positive_entity": config.get("true_positive_entity"),
                    "no_forward_message": config.get("no_forward_message", False),
                }
            ]
        }

    parsed_instances: List[Instance] = []
    for inst_cfg in config.get("instances", []):
        raw_prompts = inst_cfg.get("prompts", [])
        parsed_prompts: List[Prompt] = []
        for p in raw_prompts:
            if isinstance(p, dict):
                parsed_prompts.append(
                    Prompt(
                        name=p.get("name"),
                        prompt=p.get("prompt"),
                        threshold=p.get("threshold", 4),
                        langfuse_name=p.get("langfuse_name"),
                        langfuse_label=p.get("langfuse_label", "latest"),
                        langfuse_version=p.get("langfuse_version"),
                        langfuse_type=p.get("langfuse_type", "text"),
                        config=p.get("config"),
                    )
                )
            else:
                parsed_prompts.append(Prompt(prompt=p))

        folder_topics: List[FolderTopic] = []
        for topic_cfg in inst_cfg.get("folder_add_topic", []):
            if not isinstance(topic_cfg, dict):
                continue
            name = topic_cfg.get("name")
            if not name:
                continue
            folder_topics.append(
                FolderTopic(
                    name=name,
                    message=topic_cfg.get("message"),
                    username=topic_cfg.get("username"),
                )
            )

        target_webhook_cfg = inst_cfg.get("target_webhook")
        target_webhook: TargetWebhook | None = None
        if isinstance(target_webhook_cfg, dict):
            url = target_webhook_cfg.get("url")
            if not url:
                raise ValueError(
                    "target_webhook.url is required when target_webhook is set"
                )
            fmt = target_webhook_cfg.get("format", "text")
            if fmt not in ("text", "json"):
                raise ValueError(
                    f"target_webhook.format must be 'text' or 'json', got {fmt!r}"
                )
            target_webhook = TargetWebhook(url=url, format=fmt)

        target_file_cfg = inst_cfg.get("target_file")
        target_file: TargetFile | None = None
        if target_file_cfg is not None:
            file_dir = (
                target_file_cfg.get("dir")
                if isinstance(target_file_cfg, dict)
                else None
            )
            if not isinstance(file_dir, str) or not file_dir:
                raise ValueError(
                    "target_file.dir is required when target_file is set, "
                    f"got {target_file_cfg!r}"
                )
            target_file = TargetFile(dir=file_dir)

        target_bot = _parse_target_bot(inst_cfg.get("target_bot"), bot_token)

        reset_hour = inst_cfg.get("reset_hour", 6)
        if not isinstance(reset_hour, int) or isinstance(reset_hour, bool):
            raise ValueError(f"reset_hour must be an integer, got {reset_hour!r}")
        if not 0 <= reset_hour <= 23:
            raise ValueError(f"reset_hour must be between 0 and 23, got {reset_hour!r}")

        debounce_ms = inst_cfg.get("debounce_ms", 0)
        if not isinstance(debounce_ms, int) or isinstance(debounce_ms, bool):
            raise ValueError(f"debounce_ms must be an integer, got {debounce_ms!r}")
        if debounce_ms < 0:
            raise ValueError(f"debounce_ms must be >= 0, got {debounce_ms!r}")
        delete_check_ms = inst_cfg.get("delete_check_ms", 0)
        if (
            not isinstance(delete_check_ms, int)
            or isinstance(delete_check_ms, bool)
            or delete_check_ms < 0
        ):
            raise ValueError(
                f"delete_check_ms must be an integer >= 0, got {delete_check_ms!r}"
            )

        message_template = inst_cfg.get("message_template")
        if message_template is not None:
            if not isinstance(message_template, str):
                raise ValueError(
                    f"message_template must be a string, got {message_template!r}"
                )
            # Catch malformed templates (unbalanced braces, positional or
            # attribute fields) at load time rather than silently dropping
            # forwards at runtime. Missing keys still render as "" via
            # _safe_format, so only structural errors surface here.
            try:
                _safe_format(
                    message_template,
                    {
                        "trigger": "",
                        "source": "",
                        "username": "",
                        "name": "",
                        "chat": "",
                        "category": "",
                    },
                )
            except (ValueError, IndexError, KeyError, AttributeError) as exc:
                raise ValueError(
                    f"message_template is not a valid template ({exc}): "
                    f"{message_template!r}"
                ) from exc

        fm_cfg = inst_cfg.get("forward_message", {})
        if fm_cfg is None:
            fm_cfg = {}
        if not isinstance(fm_cfg, dict):
            raise ValueError(f"forward_message must be a mapping, got {fm_cfg!r}")

        fm_show_trigger = fm_cfg.get("show_trigger", True)
        if not isinstance(fm_show_trigger, bool):
            raise ValueError(
                "forward_message.show_trigger must be a boolean, "
                f"got {fm_show_trigger!r}"
            )
        fm_show_category = fm_cfg.get("show_category", True)
        if not isinstance(fm_show_category, bool):
            raise ValueError(
                "forward_message.show_category must be a boolean, "
                f"got {fm_show_category!r}"
            )
        fm_show_source = fm_cfg.get("show_source", True)
        if not isinstance(fm_show_source, bool):
            raise ValueError(
                "forward_message.show_source must be a boolean, "
                f"got {fm_show_source!r}"
            )
        fm_prefix = fm_cfg.get("prefix", "")
        if not isinstance(fm_prefix, str):
            raise ValueError(
                f"forward_message.prefix must be a string, got {fm_prefix!r}"
            )
        fm_suffix = fm_cfg.get("suffix", "")
        if not isinstance(fm_suffix, str):
            raise ValueError(
                f"forward_message.suffix must be a string, got {fm_suffix!r}"
            )

        cancel_on_owner_reply = inst_cfg.get("cancel_on_owner_reply", True)
        if not isinstance(cancel_on_owner_reply, bool):
            raise ValueError(
                "cancel_on_owner_reply must be a boolean, "
                f"got {cancel_on_owner_reply!r}"
            )

        ignore_bots = inst_cfg.get("ignore_bots")
        if ignore_bots is not None and not isinstance(ignore_bots, bool):
            raise ValueError(f"ignore_bots must be a boolean, got {ignore_bots!r}")

        from_user_ids = inst_cfg.get("from_user_ids", [])
        if not isinstance(from_user_ids, list) or not all(
            isinstance(i, int) and not isinstance(i, bool) for i in from_user_ids
        ):
            raise ValueError(
                f"from_user_ids must be a list of integers, got {from_user_ids!r}"
            )
        forward_replied_to = inst_cfg.get("forward_replied_to", False)
        if not isinstance(forward_replied_to, bool):
            raise ValueError(
                f"forward_replied_to must be a boolean, got {forward_replied_to!r}"
            )

        author_match = _parse_author_match(inst_cfg.get("author_match"))
        if author_match and not (
            inst_cfg.get("target_chat") or inst_cfg.get("target_entity")
        ):
            raise ValueError("author_match needs target_chat or target_entity")

        instance = Instance(
            name=inst_cfg.get("name", "instance"),
            folders=inst_cfg.get("folders", []),
            chat_ids=set(inst_cfg.get("chat_ids", [])),
            entities=inst_cfg.get("entities", []),
            from_user_ids=from_user_ids,
            forward_replied_to=forward_replied_to,
            words=inst_cfg.get("words", []),
            negative_words=inst_cfg.get("negative_words", []),
            ignore_words=inst_cfg.get("ignore_words", []),
            target_chat=inst_cfg.get("target_chat"),
            target_entity=inst_cfg.get("target_entity"),
            target_webhook=target_webhook,
            target_file=target_file,
            target_bot=target_bot,
            flush_check=_parse_flush_check(inst_cfg.get("flush_check")),
            false_positive_entity=inst_cfg.get("false_positive_entity"),
            true_positive_entity=inst_cfg.get("true_positive_entity"),
            folder_mute=inst_cfg.get("folder_mute", False),
            no_forward_message=inst_cfg.get("no_forward_message", False),
            ignore_usernames_override=(
                inst_cfg["ignore_usernames_override"]
                if "ignore_usernames_override" in inst_cfg
                else None
            ),
            ignore_bots=ignore_bots,
            once_per_chat=inst_cfg.get("once_per_chat", False),
            reset_hour=reset_hour,
            debounce_ms=debounce_ms,
            delete_check_ms=delete_check_ms,
            message_template=message_template,
            forward_message_show_trigger=fm_show_trigger,
            forward_message_show_category=fm_show_category,
            forward_message_show_source=fm_show_source,
            forward_message_prefix=fm_prefix,
            forward_message_suffix=fm_suffix,
            cancel_on_owner_reply=cancel_on_owner_reply,
            prompts=parsed_prompts,
            folder_add_topic=folder_topics,
            categories=_parse_categories(inst_cfg.get("categories")),
            author_match=author_match,
            schedule=parse_schedule(inst_cfg.get("schedule")),
            timezone=(
                parse_timezone(inst_cfg["timezone"])
                if "timezone" in inst_cfg
                else global_tz
            ),
        )
        parsed_instances.append(instance)
    return parsed_instances
