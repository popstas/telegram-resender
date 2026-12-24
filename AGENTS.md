## Rules on new features:
- Before changing an area, read the decisions in `docs/adr/`. If you see a new major decision, propose an ADR to the head session or the user, do not write it yourself.
- Add tests for new features.
- Update README.md after features changes.
- If the Instance config type changes, update parsing/validation in `src/config.py` `load_instances` and document the keys in `README.md` and `config-example.yml`.

## Rules before commit
- Always run `pre-commit --all-files` before commit.
- Update AGENTS.md when project structure changes.

# Repository Overview

This project forwards Telegram messages that match specific rules to a target chat. The runtime logic lives in **src/app.py** while helper modules like `config`, `prompts`, `stats` and `telegram_utils` sit alongside it. The `src/main.py` module simply invokes `app.main()`. Configuration is stored in YAML under `data/config.yml` (see `config-example.yml` for reference).

```
├── src/
│   ├── app.py            # runtime logic
│   ├── main.py           # CLI entry point
│   ├── config.py         # config helpers
│   ├── prompts.py        # OpenAI prompts
│   ├── evals.py          # evaluation helpers
│   ├── run_deepeval.py   # run eval datasets
│   ├── stats.py          # stats tracking
│   ├── trace_ids.py      # trace ID storage
│   ├── seen_chats.py     # once_per_chat dedup state (data/seen_chats.json)
│   ├── debounce.py       # debounce_ms per-chat batching
│   ├── schedule.py       # schedule/timezone monitoring windows
│   ├── telegram_utils.py # Telegram helpers
│   ├── generate_evals.py # build eval datasets
│   ├── bulk.py           # bulk operations CLI
│   ├── webhook.py        # target_webhook HTTP delivery
│   ├── target_file.py    # target_file inbox-file delivery
│   ├── target_bot.py     # target_bot delivery via Telegram Bot API
│   ├── flush_check.py    # flush_check external HTTP check before delivery
│   ├── author_match.py   # author_match alerts for senders from a local contacts file
│   ├── connect.py        # temporary chat subscriptions for claude-wt (data/connect/)
│   ├── categories.py     # TypeSafe (Jev) categories gate
│   ├── run_categories_eval.py # categories gate eval: chat exports + gold, or --rows JSONL
│   └── __init__.py       # marks package
├── scripts/
│   └── test_webhook_server.py  # manual webhook listener (port 8002)
├── skills/
│   └── telegram-resender/ # interactive config.yml instance wizard (SKILL.md + instance-options.md)
│                          # symlinked from .claude/skills/telegram-resender for discovery
├── tests/                # pytest suite
├── README.md             # setup instructions
├── CHANGELOG.md          # generated from conventional commits by git-cliff
├── cliff.toml            # git-cliff changelog config
├── .github/workflows/    # test.yml (CI) + release.yml (git-cliff release notes)
├── pyproject.toml / requirements.txt  # dependencies
└── Dockerfile
```

## Development hints

- Create a virtual environment, install dependencies and copy the example config:
  ```bash
  pip install -r requirements.txt
  cp config-example.yml data/config.yml
  ```
- Run the bot:
  ```bash
  python -m src.main
  ```
- Tests are written with **pytest** and **pytest-asyncio**. Run them with:
  ```bash
  pytest
  ```
- Pre-commit hooks apply **black** and **isort**. Install them once:
  ```bash
  pre-commit install
  ```

You can inspect `.github/workflows/test.yml` for the CI workflow. The default branch runs the same `pytest` command and reports coverage to Coveralls.

