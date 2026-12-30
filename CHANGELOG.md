# Changelog

All notable changes to this project are documented here.


## Unreleased

### Features

- connect: Время своего сообщения в чате полем ownAt
- Subscribe to the chat of my latest message with chat "last"
- Filter by sender ids and forward the replied-to message
- Add author_match, alerts for senders from a local contacts list (#63)
- Temporary chat subscriptions for claude-wt sessions

### Bug Fixes

- Keep the "last" chat through a failed lookup and ignore service messages
- Refuse unknown chat forms and chats without membership, name unresolved authors by id

### Documentation

- Note on finding my latest chat with Telethon

## v0.9.0 - 2026-12-07

### Features

- Add flush_check, an external batch check before delivery (#62)

## v0.8.0 - 2026-11-27

### Features

- categories: After_words gate vetoes word-triggered batches (#61)

## v0.7.1 - 2026-11-27

### Features

- categories: Mark Telegram quotes with "> " for the gate and target_file (#60)

## v0.7.0 - 2026-11-16

### Features

- categories: Send the replied-to message as context

## v0.6.0 - 2026-11-08

### Features

- ignore_bots: Allow a per-instance override
- schedule: Watch an instance only inside time windows
- target_bot: Deliver forwarded batches through a Telegram bot

### Documentation

- skill: Mention bot_token for target_bot and ignore_bots override

## v0.5.0 - 2026-11-05

### Features

- target_file: Name the attachment kind instead of the protected-chat note
- Target_file inbox delivery, one file per forwarded batch
- Skip messages deleted before forwarding (delete_check_ms)
- Copy message text from chats with forwarding disabled
- stats: Track typesafe_input_tokens for categories gate
- {url} placeholder in message_template

### Bug Fixes

- Fetch full sender when {username} is missing

### Documentation

- skill: List target_file among instance targets

### Miscellaneous

- models: Default openai_model gpt-4.1-mini -> gpt-5.6-luna

## v0.4.0 - 2026-10-16

### Features

- Categories eval runner over telegram-download-chat exports
- Global ignore_bots option
- Run categories gate between words and prompts
- Category hashtag in forward header and webhook payload
- categories: TypeSafe Choice gate module
- config: Add categories gate, typesafe_api_key and ignore_bots keys
- skills: Interactive config.yml instance wizard (#56)
- bulk: Add --remove-user flag

### Bug Fixes

- Harden categories gate against SDK/client failures
- Categories eval acceptance fails on errors, empty labels and unknown gold labels

### Documentation

- Add typesafe categories gate implementation plan
- Add typesafe categories gate design
- Link telegram-download-chat alongside telegram-assistant
- Document config skill with instance examples in README
- Note project is read-only in README

## v0.3.0 - 2026-06-18

### Features

- Configurable forwarded message and cancel debounce batch on owner reply (#55)

### Documentation

- Update pyproject description to match new project scope
- Clarify project is a Telethon client and describe triggers/actions

### Build

- Add git-cliff changelog generation and release workflow

### Miscellaneous

- Rename project to telegram-resender

## v0.2.0 - 2026-06-17

### Features

- Document once_per_chat, reset_hour, debounce_ms
- Verify per-chat dedup and debounce acceptance criteria
- Wire DebounceManager into the message pipeline
- Add DebounceManager for debounce_ms batching
- Extract _forward_messages helper and integrate once_per_chat
- Add once_per_chat, reset_hour, debounce_ms config fields
- Add SeenChatStore persistence for per-chat dedup
- config: Add ignore_usernames_override per instance
- telegram: Include sender name in forward header
- Add target_webhook delivery for matched messages (#53)
- stats: Track input and output token usage
- stats: Add chats list for folder-backed instances
- proxy: Use proxy_url for Telegram API
- bulk: Add bulk CLI for folder operations
- Add --config to generate_evals (#49)
- Add no_forward_message option (#39)
- More verbose stats.json with forwarded count and tokens by day (#37)
- Add negative_words support (#36)
- Add ignore_user_ids (#35)
- Integrate Langfuse prompts (#33)
- Add Langfuse tracing support (#32)
- Add false positive reaction forwarding (#30)
- Format forwarded message with link, bold cite (#29)
- Add ignore_words support (#27)
- Add fragment citation in forward reason (#23)
- Add forward reason, extend prompt config (#22)
- Add proxy support and token stats (#21)
- Add llm message evaluation with openai (#19)
- Add message processing stats.json (#18)
- Add folder mute feature (#17)
- Better "Forwarded from" message (#16)
- Reload config hourly (#13)
- Add log_level option, display chats titles (#5)
- Add multi-instance monitoring and entities support (url instead of chat id) (#4)
- Add Dockerfile and periodic folder rescans (#3)
- Mvp: Add Telegram mention resender (#1)

### Bug Fixes

- telegram: Warm entity cache at startup to resolve folder PeerUsers
- review: Log exceptions from fire-and-forget debounce flush
- review: Use get_running_loop, test chat_id fallback, doc edge cases
- app: Await get_sender for ignore_usernames
- telegram: Survive unknown TL constructors
- bulk: Detect privacy and membership
- Add muted log
- Track daily token usage in stats (#50)
- Track forwarded stats at all levels (#48)
- Update prompt evaluation schema (#40)
- Avoid duplicate reaction forwards (#38)
- Collect all chat types from folder (#14)

### Documentation

- Add plan for per-chat dedup and debounce_ms batching

