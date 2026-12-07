import pytest

import src.config as config


def test_load_config_success(tmp_path, monkeypatch):
    cfg_file = tmp_path / "cfg.yml"
    cfg_file.write_text("foo: 1")
    monkeypatch.setattr(config, "CONFIG_PATH", str(cfg_file))
    assert config.load_config() == {"foo": 1}


def test_load_config_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_PATH", str(tmp_path / "nonexistent.yml"))
    with pytest.raises(FileNotFoundError):
        config.load_config()


def test_get_api_credentials_success():
    cfg = {"api_id": "123", "api_hash": "hash", "session": "sess"}
    assert config.get_api_credentials(cfg) == (123, "hash", "sess")


def test_get_api_credentials_missing():
    with pytest.raises(RuntimeError):
        config.get_api_credentials({})


def test_config_path_env_override(tmp_path, monkeypatch):
    cfg = tmp_path / "env.yml"
    cfg.write_text("bar: 2")
    monkeypatch.setenv("CONFIG_PATH", str(cfg))
    import importlib

    cfg_module = importlib.reload(config)
    assert cfg_module.CONFIG_PATH == str(cfg)
    assert cfg_module.load_config() == {"bar": 2}


def test_parse_proxy_socks5():
    result = config.parse_proxy("socks5://127.0.0.1:1080")
    import python_socks

    assert result == (python_socks.ProxyType.SOCKS5, "127.0.0.1", 1080)


def test_parse_proxy_http():
    result = config.parse_proxy("http://proxy.example.com:8080")
    import python_socks

    assert result == (python_socks.ProxyType.HTTP, "proxy.example.com", 8080)


def test_parse_proxy_with_auth():
    result = config.parse_proxy("socks5://user:pass@127.0.0.1:1080")
    import python_socks

    assert result == (
        python_socks.ProxyType.SOCKS5,
        "127.0.0.1",
        1080,
        True,
        "user",
        "pass",
    )


def test_parse_proxy_unsupported_scheme():
    with pytest.raises(ValueError, match="Unsupported proxy scheme"):
        config.parse_proxy("ftp://127.0.0.1:21")


@pytest.mark.asyncio
async def test_load_instances_target_webhook_text_default():
    cfg = {
        "instances": [
            {
                "name": "inst",
                "words": [],
                "target_webhook": {"url": "http://localhost:8002/hook"},
            }
        ]
    }
    instances = await config.load_instances(cfg)
    assert instances[0].target_webhook is not None
    assert instances[0].target_webhook.url == "http://localhost:8002/hook"
    assert instances[0].target_webhook.format == "text"


@pytest.mark.asyncio
async def test_load_instances_target_webhook_json():
    cfg = {
        "instances": [
            {
                "name": "inst",
                "words": [],
                "target_webhook": {
                    "url": "http://localhost:8002/hook",
                    "format": "json",
                },
            }
        ]
    }
    instances = await config.load_instances(cfg)
    assert instances[0].target_webhook.format == "json"


@pytest.mark.asyncio
async def test_load_instances_target_webhook_invalid_format():
    cfg = {
        "instances": [
            {
                "name": "inst",
                "words": [],
                "target_webhook": {"url": "http://x", "format": "xml"},
            }
        ]
    }
    with pytest.raises(ValueError, match="target_webhook.format"):
        await config.load_instances(cfg)


@pytest.mark.asyncio
async def test_load_instances_target_webhook_missing_url():
    cfg = {
        "instances": [
            {
                "name": "inst",
                "words": [],
                "target_webhook": {"format": "text"},
            }
        ]
    }
    with pytest.raises(ValueError, match="target_webhook.url"):
        await config.load_instances(cfg)


@pytest.mark.asyncio
async def test_load_instances_target_webhook_absent_defaults_to_none():
    cfg = {"instances": [{"name": "inst", "words": []}]}
    instances = await config.load_instances(cfg)
    assert instances[0].target_webhook is None


@pytest.mark.asyncio
async def test_load_instances_dedup_debounce_defaults():
    cfg = {"instances": [{"name": "inst", "words": []}]}
    instances = await config.load_instances(cfg)
    assert instances[0].once_per_chat is False
    assert instances[0].reset_hour == 6
    assert instances[0].debounce_ms == 0


@pytest.mark.asyncio
async def test_load_instances_dedup_debounce_values():
    cfg = {
        "instances": [
            {
                "name": "inst",
                "words": [],
                "once_per_chat": True,
                "reset_hour": 3,
                "debounce_ms": 60000,
            }
        ]
    }
    instances = await config.load_instances(cfg)
    assert instances[0].once_per_chat is True
    assert instances[0].reset_hour == 3
    assert instances[0].debounce_ms == 60000


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", [-1, 24, 100])
async def test_load_instances_reset_hour_out_of_range(bad):
    cfg = {"instances": [{"name": "inst", "words": [], "reset_hour": bad}]}
    with pytest.raises(ValueError, match="reset_hour"):
        await config.load_instances(cfg)


@pytest.mark.asyncio
async def test_load_instances_reset_hour_not_int():
    cfg = {"instances": [{"name": "inst", "words": [], "reset_hour": "6"}]}
    with pytest.raises(ValueError, match="reset_hour"):
        await config.load_instances(cfg)


@pytest.mark.asyncio
async def test_load_instances_debounce_negative():
    cfg = {"instances": [{"name": "inst", "words": [], "debounce_ms": -1}]}
    with pytest.raises(ValueError, match="debounce_ms"):
        await config.load_instances(cfg)


@pytest.mark.asyncio
async def test_load_instances_debounce_not_int():
    cfg = {"instances": [{"name": "inst", "words": [], "debounce_ms": "100"}]}
    with pytest.raises(ValueError, match="debounce_ms"):
        await config.load_instances(cfg)


@pytest.mark.asyncio
async def test_load_instances_forward_message_defaults():
    cfg = {"instances": [{"name": "inst", "words": []}]}
    instances = await config.load_instances(cfg)
    inst = instances[0]
    assert inst.message_template is None
    assert inst.forward_message_show_trigger is True
    assert inst.forward_message_show_source is True
    assert inst.forward_message_prefix == ""
    assert inst.forward_message_suffix == ""
    assert inst.cancel_on_owner_reply is True


@pytest.mark.asyncio
async def test_load_instances_message_template_parsed():
    cfg = {
        "instances": [
            {
                "name": "inst",
                "words": [],
                "message_template": "{trigger}\n{source}",
            }
        ]
    }
    instances = await config.load_instances(cfg)
    assert instances[0].message_template == "{trigger}\n{source}"


@pytest.mark.asyncio
async def test_load_instances_forward_message_block_parsed():
    cfg = {
        "instances": [
            {
                "name": "inst",
                "words": [],
                "forward_message": {
                    "show_trigger": False,
                    "show_source": False,
                    "prefix": "PRE",
                    "suffix": "SUF",
                },
            }
        ]
    }
    instances = await config.load_instances(cfg)
    inst = instances[0]
    assert inst.forward_message_show_trigger is False
    assert inst.forward_message_show_source is False
    assert inst.forward_message_prefix == "PRE"
    assert inst.forward_message_suffix == "SUF"


@pytest.mark.asyncio
async def test_load_instances_cancel_on_owner_reply_parsed():
    cfg = {"instances": [{"name": "inst", "words": [], "cancel_on_owner_reply": False}]}
    instances = await config.load_instances(cfg)
    assert instances[0].cancel_on_owner_reply is False


@pytest.mark.asyncio
async def test_load_instances_message_template_not_str():
    cfg = {"instances": [{"name": "inst", "words": [], "message_template": 5}]}
    with pytest.raises(ValueError, match="message_template"):
        await config.load_instances(cfg)


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", ["{trigger", "{0}", "{trigger.foo}"])
async def test_load_instances_message_template_malformed(bad):
    cfg = {"instances": [{"name": "inst", "words": [], "message_template": bad}]}
    with pytest.raises(ValueError, match="not a valid template"):
        await config.load_instances(cfg)


@pytest.mark.asyncio
async def test_load_instances_message_template_unknown_placeholder_ok():
    # Unknown placeholders are allowed (render as "" at runtime), so they must
    # not trip the load-time validation.
    cfg = {
        "instances": [
            {"name": "inst", "words": [], "message_template": "{unknown} {trigger}"}
        ]
    }
    instances = await config.load_instances(cfg)
    assert instances[0].message_template == "{unknown} {trigger}"


@pytest.mark.asyncio
async def test_load_instances_forward_message_show_trigger_not_bool():
    cfg = {
        "instances": [
            {
                "name": "inst",
                "words": [],
                "forward_message": {"show_trigger": "yes"},
            }
        ]
    }
    with pytest.raises(ValueError, match="forward_message.show_trigger"):
        await config.load_instances(cfg)


@pytest.mark.asyncio
async def test_load_instances_forward_message_show_source_not_bool():
    cfg = {
        "instances": [
            {
                "name": "inst",
                "words": [],
                "forward_message": {"show_source": 1},
            }
        ]
    }
    with pytest.raises(ValueError, match="forward_message.show_source"):
        await config.load_instances(cfg)


@pytest.mark.asyncio
async def test_load_instances_forward_message_prefix_not_str():
    cfg = {
        "instances": [{"name": "inst", "words": [], "forward_message": {"prefix": 1}}]
    }
    with pytest.raises(ValueError, match="forward_message.prefix"):
        await config.load_instances(cfg)


@pytest.mark.asyncio
async def test_load_instances_forward_message_suffix_not_str():
    cfg = {
        "instances": [
            {"name": "inst", "words": [], "forward_message": {"suffix": True}}
        ]
    }
    with pytest.raises(ValueError, match="forward_message.suffix"):
        await config.load_instances(cfg)


@pytest.mark.asyncio
async def test_load_instances_forward_message_not_mapping():
    cfg = {"instances": [{"name": "inst", "words": [], "forward_message": "nope"}]}
    with pytest.raises(ValueError, match="forward_message"):
        await config.load_instances(cfg)


@pytest.mark.asyncio
async def test_load_instances_cancel_on_owner_reply_not_bool():
    cfg = {
        "instances": [{"name": "inst", "words": [], "cancel_on_owner_reply": "true"}]
    }
    with pytest.raises(ValueError, match="cancel_on_owner_reply"):
        await config.load_instances(cfg)


@pytest.mark.asyncio
async def test_load_instances_folder_add_topic():
    cfg = {
        "instances": [
            {
                "name": "inst",
                "words": [],
                "folder_add_topic": [
                    {"name": "Topic", "message": "hello", "username": "user"}
                ],
            }
        ]
    }

    instances = await config.load_instances(cfg)
    assert instances[0].folder_add_topic
    topic = instances[0].folder_add_topic[0]
    assert topic.name == "Topic"
    assert topic.message == "hello"
    assert topic.username == "user"


def _cat_cfg(categories):
    return {"instances": [{"name": "inst", "words": [], "categories": categories}]}


@pytest.mark.asyncio
async def test_categories_parsed():
    cfg = _cat_cfg(
        {
            "instructions": "q",
            "forward": {"lead_direct": "a", "lead_weak": None},
            "reject": {"other": "b"},
        }
    )
    inst = (await config.load_instances(cfg))[0]
    assert inst.categories.instructions == "q"
    assert inst.categories.forward == {"lead_direct": "a", "lead_weak": None}
    assert inst.categories.reject == {"other": "b"}
    assert inst.categories.threshold == 0.5
    assert inst.categories.model == "jev-latest"


@pytest.mark.asyncio
async def test_categories_custom_threshold_and_model():
    cfg = _cat_cfg(
        {
            "instructions": "q",
            "forward": {"a": None},
            "threshold": 0.7,
            "model": "jev-x",
        }
    )
    inst = (await config.load_instances(cfg))[0]
    assert inst.categories.threshold == 0.7
    assert inst.categories.model == "jev-x"
    assert inst.categories.reject == {}


@pytest.mark.asyncio
async def test_categories_reply_context():
    base = {"instructions": "q", "forward": {"a": None}}
    inst = (await config.load_instances(_cat_cfg(base)))[0]
    assert inst.categories.reply_context is False
    inst = (await config.load_instances(_cat_cfg({**base, "reply_context": True})))[0]
    assert inst.categories.reply_context is True
    with pytest.raises(ValueError, match="reply_context"):
        await config.load_instances(_cat_cfg({**base, "reply_context": "yes"}))


@pytest.mark.asyncio
async def test_categories_after_words_shadow_owner_context_parsed():
    base = {"instructions": "q", "forward": {"a": None}}
    cfg = _cat_cfg({**base, "after_words": True, "shadow": True, "owner_context": 3})
    inst = (await config.load_instances(cfg))[0]
    assert inst.categories.after_words is True
    assert inst.categories.shadow is True
    assert inst.categories.owner_context == 3


@pytest.mark.asyncio
async def test_categories_new_flags_default_off():
    base = {"instructions": "q", "forward": {"a": None}}
    inst = (await config.load_instances(_cat_cfg(base)))[0]
    assert inst.categories.after_words is False
    assert inst.categories.shadow is False
    assert inst.categories.owner_context == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("key", ["after_words", "shadow"])
async def test_categories_after_words_must_be_bool(key):
    base = {"instructions": "q", "forward": {"a": None}}
    with pytest.raises(ValueError, match=key):
        await config.load_instances(_cat_cfg({**base, key: "yes"}))


@pytest.mark.asyncio
@pytest.mark.parametrize("value", ["yes", -1, True, 1.5])
async def test_categories_owner_context_must_be_non_negative_int(value):
    base = {"instructions": "q", "forward": {"a": None}}
    with pytest.raises(ValueError, match="owner_context"):
        await config.load_instances(_cat_cfg({**base, "owner_context": value}))


@pytest.mark.asyncio
async def test_categories_absent_is_none():
    cfg = {"instances": [{"name": "inst", "words": []}]}
    inst = (await config.load_instances(cfg))[0]
    assert inst.categories is None
    assert inst.forward_message_show_category is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad",
    [
        {"instructions": "q", "forward": {}},
        {"instructions": "q", "forward": {"Lead": None}},
        {"instructions": "q", "forward": {"a": None}, "reject": {"a": None}},
        {"instructions": "q", "forward": {"a": None}, "threshold": 0},
        {"instructions": "q", "forward": {"a": None}, "threshold": 1.5},
        {"forward": {"a": None}},
        {"instructions": "q", "forward": {"a": 5}},
        {"instructions": "q", "forward": {"a": None}, "model": ""},
    ],
)
async def test_categories_invalid_raises(bad):
    with pytest.raises(ValueError, match="categories"):
        await config.load_instances(_cat_cfg(bad))


@pytest.mark.asyncio
async def test_show_category_default_true_and_validated():
    ok = {"instances": [{"name": "i", "words": [], "forward_message": {}}]}
    assert (await config.load_instances(ok))[0].forward_message_show_category is True
    off = {
        "instances": [
            {
                "name": "i",
                "words": [],
                "forward_message": {"show_category": False},
            }
        ]
    }
    assert (await config.load_instances(off))[0].forward_message_show_category is False
    bad = {
        "instances": [
            {
                "name": "i",
                "words": [],
                "forward_message": {"show_category": "yes"},
            }
        ]
    }
    with pytest.raises(ValueError, match="forward_message.show_category"):
        await config.load_instances(bad)


@pytest.mark.asyncio
async def test_message_template_accepts_category_placeholder():
    cfg = {
        "instances": [
            {"name": "i", "words": [], "message_template": "{category}\n{trigger}"}
        ]
    }
    inst = (await config.load_instances(cfg))[0]
    assert inst.message_template == "{category}\n{trigger}"


@pytest.mark.asyncio
async def test_load_instances_delete_check_ms():
    cfg = {
        "instances": [
            {"name": "a", "words": []},
            {"name": "b", "words": [], "delete_check_ms": 10000},
        ]
    }
    instances = await config.load_instances(cfg)
    assert instances[0].delete_check_ms == 0
    assert instances[1].delete_check_ms == 10000


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", [-1, "10000", True])
async def test_load_instances_delete_check_ms_invalid(bad):
    cfg = {"instances": [{"name": "inst", "words": [], "delete_check_ms": bad}]}
    with pytest.raises(ValueError, match="delete_check_ms"):
        await config.load_instances(cfg)


@pytest.mark.asyncio
async def test_load_instances_target_file():
    cfg = {
        "instances": [
            {"name": "inst", "words": [], "target_file": {"dir": "/vault/inbox"}}
        ]
    }
    instances = await config.load_instances(cfg)
    assert instances[0].target_file == config.TargetFile(dir="/vault/inbox")


@pytest.mark.asyncio
async def test_load_instances_target_file_absent_defaults_to_none():
    cfg = {"instances": [{"name": "inst", "words": []}]}
    instances = await config.load_instances(cfg)
    assert instances[0].target_file is None


@pytest.mark.asyncio
@pytest.mark.parametrize("value", [{}, {"dir": ""}, {"dir": 5}, "/vault/inbox"])
async def test_load_instances_target_file_requires_dir(value):
    cfg = {"instances": [{"name": "inst", "words": [], "target_file": value}]}
    with pytest.raises(ValueError, match="target_file.dir"):
        await config.load_instances(cfg)


@pytest.mark.asyncio
async def test_load_instances_target_bot_global_token():
    cfg = {
        "bot_token": "123:abc",
        "instances": [
            {"name": "inst", "words": [], "target_bot": {"chat_id": 241225329}}
        ],
    }
    instances = await config.load_instances(cfg)
    assert instances[0].target_bot == config.TargetBot(
        chat_id=241225329, token="123:abc"
    )


@pytest.mark.asyncio
async def test_load_instances_target_bot_instance_token_wins():
    cfg = {
        "bot_token": "123:global",
        "instances": [
            {
                "name": "inst",
                "words": [],
                "target_bot": {"chat_id": "@channel", "token": "456:own"},
            }
        ],
    }
    instances = await config.load_instances(cfg)
    assert instances[0].target_bot == config.TargetBot(
        chat_id="@channel", token="456:own"
    )


@pytest.mark.asyncio
async def test_load_instances_target_bot_absent_defaults_to_none():
    cfg = {"bot_token": "123:abc", "instances": [{"name": "inst", "words": []}]}
    instances = await config.load_instances(cfg)
    assert instances[0].target_bot is None


@pytest.mark.asyncio
@pytest.mark.parametrize("value", [{}, {"chat_id": ""}, {"chat_id": True}, 5])
async def test_load_instances_target_bot_requires_chat_id(value):
    cfg = {
        "bot_token": "123:abc",
        "instances": [{"name": "inst", "words": [], "target_bot": value}],
    }
    with pytest.raises(ValueError, match="target_bot.chat_id"):
        await config.load_instances(cfg)


@pytest.mark.asyncio
async def test_load_instances_target_bot_requires_token():
    cfg = {"instances": [{"name": "inst", "words": [], "target_bot": {"chat_id": 1}}]}
    with pytest.raises(ValueError, match="bot_token"):
        await config.load_instances(cfg)


@pytest.mark.asyncio
async def test_load_instances_schedule_and_instance_timezone():
    from datetime import time
    from zoneinfo import ZoneInfo

    from src.schedule import ScheduleWindow

    cfg = {
        "timezone": "UTC",
        "instances": [
            {
                "name": "radiot",
                "words": [],
                "schedule": [{"days": ["sat"], "from": "20:55", "to": "21:30"}],
                "timezone": "Europe/Belgrade",
            }
        ],
    }
    inst = (await config.load_instances(cfg))[0]
    assert inst.schedule == [
        ScheduleWindow(days=frozenset({5}), start=time(20, 55), end=time(21, 30))
    ]
    assert inst.timezone == ZoneInfo("Europe/Belgrade")


@pytest.mark.asyncio
async def test_load_instances_timezone_falls_back_to_global():
    from zoneinfo import ZoneInfo

    cfg = {"timezone": "Europe/Belgrade", "instances": [{"name": "i", "words": []}]}
    inst = (await config.load_instances(cfg))[0]
    assert inst.schedule == []
    assert inst.timezone == ZoneInfo("Europe/Belgrade")


@pytest.mark.asyncio
async def test_load_instances_no_timezone_defaults_to_none():
    inst = (await config.load_instances({"instances": [{"name": "i", "words": []}]}))[0]
    assert inst.timezone is None


@pytest.mark.asyncio
async def test_load_instances_rejects_bad_global_timezone():
    cfg = {"timezone": "Nowhere/Land", "instances": [{"name": "i", "words": []}]}
    with pytest.raises(ValueError, match="timezone"):
        await config.load_instances(cfg)


@pytest.mark.asyncio
async def test_load_instances_ignore_bots_override():
    cfg = {
        "instances": [
            {"name": "a", "words": [], "ignore_bots": False},
            {"name": "b", "words": []},
        ]
    }
    a, b = await config.load_instances(cfg)
    assert a.ignore_bots is False
    assert b.ignore_bots is None


@pytest.mark.asyncio
async def test_load_instances_ignore_bots_must_be_bool():
    cfg = {"instances": [{"name": "a", "words": [], "ignore_bots": "no"}]}
    with pytest.raises(ValueError, match="ignore_bots"):
        await config.load_instances(cfg)


@pytest.mark.asyncio
async def test_load_instances_flush_check():
    cfg = {
        "instances": [
            {"name": "a", "flush_check": {"url": "http://127.0.0.1:8003/check"}},
            {
                "name": "b",
                "flush_check": {"url": "http://example.test/c", "timeout_ms": 250},
            },
            {"name": "c"},
        ]
    }
    a, b, c = await config.load_instances(cfg)
    assert a.flush_check == config.FlushCheck(
        url="http://127.0.0.1:8003/check", timeout_ms=10000
    )
    assert b.flush_check == config.FlushCheck(
        url="http://example.test/c", timeout_ms=250
    )
    assert c.flush_check is None


@pytest.mark.parametrize(
    "value,error",
    [
        ("http://example.test/c", "flush_check.url"),
        ({}, "flush_check.url"),
        ({"url": ""}, "flush_check.url"),
        ({"url": 5}, "flush_check.url"),
        ({"url": "http://x", "timeout_ms": 0}, "flush_check.timeout_ms"),
        ({"url": "http://x", "timeout_ms": -1}, "flush_check.timeout_ms"),
        ({"url": "http://x", "timeout_ms": 1.5}, "flush_check.timeout_ms"),
        ({"url": "http://x", "timeout_ms": "100"}, "flush_check.timeout_ms"),
        ({"url": "http://x", "timeout_ms": True}, "flush_check.timeout_ms"),
        ({"url": "http://x", "timeout_ms": None}, "flush_check.timeout_ms"),
    ],
)
@pytest.mark.asyncio
async def test_load_instances_flush_check_invalid(value, error):
    cfg = {"instances": [{"name": "a", "flush_check": value}]}
    with pytest.raises(ValueError, match=error):
        await config.load_instances(cfg)
