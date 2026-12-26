# Instance options reference

Every key allowed under one entry of `instances:` in `data/config.yml`. Types,
defaults, and validation mirror `src/config.py` (`load_instances`) and the
matching logic in `src/app.py`. For each option: what it does, the value to
write, and the question to ask the user.

Only `name` is truly required; give an instance at least one **source** and one
**target** or it does nothing. Omit any option to accept its default.

## Identity

### `name`
- **Type:** string. **Default:** `"instance"`. **Effectively required** — must be
  unique across instances (used as the key in `data/seen_chats.json` and stats).
- **Ask:** "Name for this instance?"

## Sources — where to watch (need at least one)

### `entities`
- **Type:** list of strings (t.me links or `@username`). **Default:** `[]`.
- Specific chats/channels to monitor.
- **Ask:** "Which specific chats/channels? (t.me links or @usernames)"

### `folders`
- **Type:** list of strings (Telegram folder names). **Default:** `[]`.
- Monitors every chat currently in the named folders; re-resolved on startup and
  folder rescans. Pairs well with `once_per_chat`.
- **Ask:** "Which Telegram folders (by name)?"

### `chat_ids`
- **Type:** list of integers. **Default:** `[]` (stored as a set). Negative IDs are
  normal for groups/channels (e.g. `-1001234567890`).
- Numeric chat IDs to monitor, as an alternative to `entities`.
- **Ask:** "Any raw numeric chat IDs to watch?"

## Matching — which messages count

> `ignore_words` and `negative_words` are checked **first** and **suppress** the
> message entirely if any term appears. `words` and `prompts` are **OR with
> word-priority**: a `words` hit forwards immediately and prompts never run;
> prompts run only when no word matched. There is no keyword-AND-prompt gating.

### `from_user_ids`
- **Type:** list of integers (sender ids). **Default:** `[]` (any sender).
- Messages from other senders are skipped before words, categories and prompts.
  With none of `words` / `categories` / `prompts`, everything these senders post
  is forwarded, media without text included.
- **Ask:** "Only messages from particular people? Their numeric user ids?"

### `words`
- **Type:** list of strings. **Default:** `[]`. Substring match, case-insensitive.
- The trigger terms. Any one match forwards the message.
- **Ask:** "Which words/phrases should trigger a forward?"

### `negative_words`
- **Type:** list of strings. **Default:** `[]`.
- If any appears, the message is **skipped** (never forwarded). Use for "matches a
  word but is the wrong kind of match."
- **Ask:** "Any words that should cancel a match?"

### `ignore_words`
- **Type:** list of strings. **Default:** `[]`.
- Same suppression effect as `negative_words` (checked one step earlier). Convention
  only: use for noise/spam terms.
- **Ask:** "Any words that mark a message as noise to ignore?"

### `prompts`
- **Type:** list of prompt objects. **Default:** `[]`. Run **only when no `word`
  matched**. Each is scored by the LLM; the message forwards if any prompt's score
  `>= threshold`.
- Prompt object keys:
  - `name` — string label (used in stats/traces).
  - `prompt` — the instruction text sent to the model. **Define the scoring scale
    here** (e.g. "score 1–10 …") so the threshold is meaningful.
  - `threshold` — integer, **default `4`**. Forwards when the returned score `>=`
    this. There is no fixed scale — it matches whatever the prompt text says.
  - Optional Langfuse keys: `langfuse_name`, `langfuse_label` (default `"latest"`),
    `langfuse_version`, `langfuse_type` (default `"text"`), and `config` (a mapping
    like `{model: gpt-4o, temperature: 0.7}`).
- **Ask:** "Describe what the AI should score for, the scale to use, and the
  cutoff." Never invent the prompt text or threshold.

### `categories`
- **Type:** mapping, or omitted. **Default:** none. TypeSafe categories gate; runs
  after `words` and before `prompts`. Needs the global `typesafe_api_key`. Messages
  without text skip it; on an API error it counts as not fired.
  - `instructions` — **required** non-empty string; the question put to the model.
  - `forward` — **required** non-empty mapping `name -> description` (description
    may be `null`). Categories that trigger forwarding.
  - `reject` — optional mapping, same shape. Contrast categories that never forward.
  - `threshold` — number in `(0, 1]`, default `0.5`. Forwards when the summed
    probability of the `forward` categories is `>=` this.
  - `model` — non-empty string, default `jev-latest`.
  - `reply_context` — boolean, default `false`. When `true`, a reply also sends
    the text of the message it answers (first 1000 characters) as `reply_to`, so
    short replies like "me too, please" get context. Say in `instructions` that
    `reply_to` is only context. Costs one extra Telegram request per reply.
  - `after_words` — boolean, default `false`. When `true` the gate is a veto, not
    a trigger: it runs after `words` on the word-triggered (debounced) batch and a
    batch classified into a `reject` category (or below `threshold`) is not
    forwarded to any destination. Without it `words` and the gate are "or".
    Fails open on an API error or a batch with an attachment without text.
    `reply_context` is not used in this mode.
  - `shadow` — boolean, default `false`. With `after_words`: only log the verdict,
    forward anyway (for tuning).
  - `owner_context` — integer `>= 0`, default `0`. With `after_words`: send the
    last N messages of the chat owner (not older than 24 hours) as
    `owner_previous`; say in `instructions` that they are only context.
  - Names must match `[a-z0-9_]+` and be unique across `forward` and `reject`
    (invalid values are rejected at load). The most likely `forward` category
    becomes the `#name` hashtag in the header.
- **Ask:** "Which categories should forward and which should be rejected, with a
  short description each, and the question for the model?" Never invent them.

## Target — where matches go (need at least one)

### `target_chat`
- **Type:** integer chat ID. **Default:** `null`.
- **Ask:** "Numeric chat ID to forward matches to?"

### `target_entity`
- **Type:** string (t.me link / `@username`). **Default:** `""`.
- Alternative to `target_chat` by name.
- **Ask:** "Or a chat by @username / t.me link?"

### `target_webhook`
- **Type:** mapping. **Default:** none. Runs **alongside** the Telegram target, not
  instead of it. Failures are logged and swallowed (10s timeout).
  - `url` — **required** when the block is present.
  - `format` — `"text"` (default) or `"json"`. Any other value is rejected at load.
    `text` = one line; `json` = object with `from_username`, `from_name`,
    `message_text`, `chat_id`, `message_id`, `message_url`, `timestamp`, `category` (name without `#`,
    `null` when another gate fired; `text` format unchanged).
- **Ask:** "POST matches to an HTTP endpoint too? URL and format (text/json)?"

### `target_file`
- **Type:** mapping. **Default:** none. Runs **alongside** the Telegram target, not
  instead of it. Write errors are logged and swallowed.
  - `dir` — **required**: inbox directory (path inside the container). Must exist.
  - One forwarded batch = one file `YYYY-MM-DD_HH-MM-SS_<login or chat>_<msg_id>.md`
    (UTC time). Content: the `Forwarded from: …` source line, then the message
    texts of the batch separated by blank lines. Attachments are not saved: a caption
    gets a `[вложение: <kind>]` line before it, an attachment without text becomes
    `[вложение без текста: <kind>, не сохранено]` (kind = Telethon: photo, video, voice, …).
    Written to `.<name>.tmp` and renamed (atomic); existing files are never touched.
- **Ask:** "Also save each match to a file for a watcher? Which directory?"

### `target_bot`
- **Type:** mapping. **Default:** none. Sends each forwarded batch **from a bot**, so
  the owner gets a notification (forwards from the own account do not notify).
  Can be the only target (no `target_chat` / `target_entity`). Errors are logged
  and swallowed; the token is masked in logs.
  - `chat_id` — **required**: int user/chat id or `@channel`. The user must have
    pressed Start in the bot.
  - `token` — optional; defaults to the global `bot_token`. Neither set → rejected at load.
  - The bot cannot forward the original: one plain-text message = preface, then each
    message text + link. Attachments are not sent; text is cut at 4096 chars.
    Goes through `proxy_url` when set.
- **Ask:** "Should the match arrive from a bot so you get a notification? Which chat_id?"

## Forwarding behavior — when to forward

### `schedule`
- **Type:** list of windows. **Default:** none (always on). Watch the instance only
  inside the windows (any one matches); outside them messages are skipped before any
  check and are not counted in stats.
  - window: `days` (list of `mon`..`sun`, omit = every day), `from` / `to` as
    `"HH:MM"`. `from` inclusive, `to` exclusive; `to` < `from` runs past midnight
    and belongs to the start day. `from` == `to`, bad times or days → rejected at load.
- **Ask:** "Watch only at certain times? Which days and from–to?"

### `timezone`
- **Type:** IANA zone string (`Europe/Belgrade`). **Default:** global `timezone`, else
  process local time (UTC in Docker). Used by `schedule`. Unknown zone → rejected at load.
- **Ask (with schedule):** "Which time zone are these times in?"

### `once_per_chat`
- **Type:** bool. **Default:** `false`. Forward only the **first** match per chat
  per day, then suppress until the reset hour. State in `data/seen_chats.json`
  survives restarts.
- **Ask:** "Forward only the first match per chat each day?"

### `reset_hour`
- **Type:** integer **0–23** (out of range is rejected). **Default:** `6`. Local
  hour each chat re-arms. Ignored when `once_per_chat` is false.
- **Ask:** "What hour (0–23) should the daily limit reset?"

### `debounce_ms`
- **Type:** integer `>= 0` (negative is rejected). **Default:** `0` (forward
  immediately). When `> 0`, buffers per-chat messages and forwards the whole batch
  after that many ms of silence; every new message resets the timer. Buffers are
  in-memory (lost on restart).
- **Ask:** "Batch a burst of messages before forwarding? Silence window in ms?"

### `cancel_on_owner_reply`
- **Type:** bool. **Default:** `true`. Only matters when `debounce_ms > 0`. If an
  ignored username (account owner) posts during the window, the batch is dropped
  and nothing forwards. Set `false` to always deliver.
- **Ask:** "If you reply during a batch window, cancel that batch?"

### `forward_replied_to`
- **Type:** bool. **Default:** `false`. Before a forwarded reply, forward the
  message it answers to `target_chat` / `target_entity` (not webhook, file or
  bot). Skipped when its author is in `from_user_ids` or it is in the same
  debounce batch.
- **Ask:** "Also forward the message a reply answers?"

### `flush_check`
- **Type:** mapping. **Default:** none. Asks your own HTTP service before a batch is
  delivered; only HTTP 200 with `decision: "drop"` cancels the delivery to every
  target. Any error, timeout or other answer delivers it (fail-open).
  - `url` — **required** when the block is present.
  - `timeout_ms` — integer `> 0`, default `10000`; limit for the whole request.
  - Request: `POST {"instance": "<name>", "text": "<what target_file would write>"}`.
    Answer: `{"decision": "keep" | "drop", "reason": "<text>"}`.
- **Ask:** "Should an external service be able to cancel a batch before delivery? URL?"

### `author_match`
Decide by the author alone: a sender from a local contacts file is reported to
`target_chat` / `target_entity`, without words, prompts or LLM. Mapping: `file`
(required, JSON), `exclude_file` (optional, one id per line), `cooldown_days`
(default 30). See "Author alerts" in README.md.

## Forwarded-message preface

Precedence: `no_forward_message` → `message_template` → `forward_message` flags.

### `no_forward_message`
- **Type:** bool. **Default:** `false`. Suppresses the preface entirely; wins over
  the two below.
- **Ask:** "Send forwarded messages with no preface at all?"

### `message_template`
- **Type:** string or null. **Default:** `null`. Overrides the whole preface layout.
  Placeholders (missing values render as `""`, never error): `{trigger}`,
  `{source}`, `{username}`, `{name}`, `{chat}`, `{category}` (`#<name>` when the
  categories gate fired, else empty). Malformed templates (unbalanced
  braces, positional/attribute fields) are rejected at load.
- **Ask:** "Custom preface template? Placeholders: {trigger} {source} {username}
  {name} {chat} {category}."

### `forward_message`
- **Type:** mapping (used only when `message_template` is absent). Keys, each
  validated for type:
  - `show_trigger` — bool, default `true` (include the match reason).
  - `show_category` — bool, default `true` (hashtag line when the categories gate
    fired; independent of `show_trigger`).
  - `show_source` — bool, default `true` (include the `Forwarded from: …` line).
  - `prefix` — string, default `""` (prepended).
  - `suffix` — string, default `""` (appended).
- **Ask:** "Toggle the match reason / source line, or add prefix/suffix text?"

## Folder automation

### `folder_mute`
- **Type:** bool. **Default:** `false`. Mute the instance's folder chats.
- **Ask:** "Mute the chats in these folders?"

### `folder_add_topic`
- **Type:** list of topic objects. **Default:** `[]`. Ensures each topic exists in
  every folder chat; creates it if missing, sends an optional message in the new
  thread, invites an optional user. Entries without `name` are skipped.
  - `name` — **required** topic title.
  - `message` — optional text sent into the created thread.
  - `username` — optional user to invite to the chat.
- **Ask:** "Auto-create any topics in the folder chats? (name, optional activation
  message, optional user to invite)"

## Misc

### `ignore_bots` (global, overridable per instance)
- **Type:** bool in the top-level config, optional bool per instance. **Default:**
  `false`; an instance without the key inherits the global value. Drops messages
  when the sender username ends in "bot" (case-insensitive). Matches by username,
  **not** Telegram's bot flag, so `@abbot` is also dropped. Does not reset debounce
  batches.
- **Ask:** "Ignore messages from bots globally?" — and for an instance whose trigger
  is posted by a bot (e.g. `@radiot_superbot`): set `ignore_bots: false` on it.

### `typesafe_api_key` (global, not per instance)
- **Type:** string in the top-level config. Needed by `categories`; fallback is env
  `TYPESAFE_API_KEY`.

### `ignore_usernames_override`
- **Type:** list of strings, or omitted. **Default:** omitted (inherits the global
  `ignore_usernames`). If set — even to `[]` — this instance uses this list instead;
  `[]` means ignore nobody.
- **Ask:** "Override the global ignored-usernames list for this instance?"

### `false_positive_entity` / `true_positive_entity`
- **Type:** string. **Default:** `""`. Chats where you drop messages to label them
  as false/true positives, feeding eval-dataset generation.
- **Ask:** "Chats to collect false/true-positive examples for evals?"
