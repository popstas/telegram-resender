# telegram-resender

[![Coverage Status](https://coveralls.io/repos/github/popstas/telegram-resender/badge.svg?branch=main)](https://coveralls.io/github/popstas/telegram-resender?branch=main)

A Telegram client (built on [Telethon](https://github.com/LonamiWebs/Telethon),
running under your own user account — not a Bot API bot) that watches chats,
channels, and folders, then forwards matching messages to a target chat, topic,
or webhook.

**Triggers:** word lists (with negative/ignore words), OpenAI prompt matches, and
👍/👎 reactions (forwarding to true/false-positive chats).

**Actions:** forward with a link back to the source message (and a short reason
and quote for prompt matches), auto-create forum topics for folder chats,
debounce batching, once-per-chat dedup, and Langfuse tracing.

> **Read-only project.** This client only *watches* and *forwards* matching
> messages — it does not send messages on your behalf. If you need to send
> messages, create groups/topics, manage members and folders, look at
> [popstas/telegram-assistant](https://github.com/popstas/telegram-assistant).
>
> **Just want to download a chat's history once?** For a read-only export of any
> chat to JSON/TXT/HTML/PDF, see
> [popstas/telegram-download-chat](https://github.com/popstas/telegram-download-chat).

# Features

- Listen folders, chats, channels
- Multiple instances for different chats, words and targets
- Each instance has target chat
- Optional sender filter (`from_user_ids`): only messages from the listed user ids; without `words`, `categories` and `prompts` everything they post is forwarded, media included
- Optional reply context (`forward_replied_to`): a forwarded reply is preceded by the message it answers
- Forwarded messages include a link to the original message
- Prompt-triggered forwards include a short reason and quote from the message
- Reactions (👍/👎) forward messages to true/false positive chats once per message
- Langfuse trace IDs for forwarded messages are recorded
- Automatically create forum topics for chats collected from folders
- Optional per-chat first-match dedup (`once_per_chat`) with a daily reset hour
- Optional debounce batching (`debounce_ms`) that groups a conversation into one forward
- Optional cancel of a pending debounce batch when the account owner replies (`cancel_on_owner_reply`)
- Configurable forwarded-message preface (`message_template` / `forward_message` flags)
- Chats with forwarding disabled (protected content): the message text is sent as a copy with its formatting; media-only messages get a short note
- Optional deleted-message check (`delete_check_ms`): wait before forwarding and skip a message that was deleted in the meantime (spam removed by an antispam bot or moderators), header included
- Optional external batch check (`flush_check`): ask your own HTTP service whether a batch is still needed before delivering it (see [External batch check](#external-batch-check-flush_check))
- Optional author alerts (`author_match`): report messages written by people from your own local contacts list, without any LLM call (see [Author alerts](#author-alerts-author_match))

## Add instances with the config skill

Editing `data/config.yml` by hand is easy to get wrong. This repo ships a
[`telegram-resender`](skills/telegram-resender/SKILL.md) skill that runs an
interactive wizard.

Just describe what you want in plain language — the wizard asks for anything it
still needs:

- **Simplest one-liner:** `/telegram-resender resend messages contains "main"
  from t.me/chat1 to t.me/chat2` → an instance with `entities: [t.me/chat1]`,
  `words: ["main"]` and `target_entity: t.me/chat2`.
- **Watch a folder for your name:** *"Add an instance named `Work watcher` that
  watches the `Work` folder for the word `my username` and forwards matches to
  t.me/chat2, only the first match per chat per day."* → an instance with
  `folders: [Work]`, `words: ["my username"]`, `target_entity` and
  `once_per_chat: true`.
- **Batch a noisy chat:** *"Add `Support batcher` for t.me/chat1, trigger on
  `help` or `urgent`, but debounce for 60 seconds so a whole conversation
  forwards as one message."* → `entities`, `words`, `debounce_ms: 60000`.
- **AI-scored forwarding to a webhook:** *"Add `Leads` watching t.me/somechannel,
  no keyword — score each message with a prompt for buying intent and forward
  matches above threshold 4 to my webhook at http://127.0.0.1:8002/webhook as
  JSON."* → `entities`, a `prompts` entry with `threshold`, and a `target_webhook`.
- **Edit or remove:** *"Change the `Work watcher` instance to also ignore messages
  containing `spam`."* or *"Remove the `Leads` instance."* → the skill lists your
  instances, makes a surgical edit, and re-validates the config.

## Setup

1. Install Python 3.10+ and create a virtual environment.
2. Install dependencies:

```bash
pip install -r requirements.txt
```

3. Copy `config-example.yml` to `data/config.yml` and adjust the values:

- `api_id` – your Telegram API ID.
- `api_hash` – your Telegram API hash.
- `session` – path to your session file (default is `data/session`).
- `log_level` – logging level (default is `info`).
- `langfuse_public_key` – (optional) public key to enable Langfuse tracing.
- `langfuse_secret_key` – (optional) secret key for Langfuse.
- `langfuse_base_url` – (optional) custom Langfuse API URL.
- `proxy_url` – (optional) proxy URL for Telegram, OpenAI and TypeSafe API calls (SOCKS supported via `httpx2[socks]`; e.g. `socks5://127.0.0.1:1080` or `http://proxy:8080`).
- `ignore_usernames` – list of usernames to ignore when processing messages.
- `ignore_user_ids` – list of user IDs to ignore when processing messages.
- `typesafe_api_key` – (optional) TypeSafe API key for the `categories` gate
  (fallback: environment variable `TYPESAFE_API_KEY`).
- `bot_token` – (optional) Telegram bot token used by instances with `target_bot`
  (see [Bot delivery](#bot-delivery-target_bot)).
- `timezone` – (optional) IANA time zone for instance `schedule` windows, e.g.
  `Europe/Belgrade`. Default: the process local time (UTC in the Docker image).
- `ignore_bots` – (optional, default `false`) drop messages from bots in every
  instance; an instance can set its own `ignore_bots` to override it (e.g.
  `ignore_bots: false` to watch a bot's announcements). The rule matches by sender **username ending in "bot"**
  (case-insensitive), not by Telegram's bot flag, so e.g. `@abbot` is also dropped.
  It is checked separately from `ignore_usernames`, so a bot message never counts
  as an owner reply and never cancels a debounce batch.
- `instances` – list of monitoring instances. Each instance may contain
  `folders`, `chat_ids`, `entities`, `from_user_ids`, `forward_replied_to`, `words`, `negative_words`, `ignore_words`, `target_chat`,
  `target_entity`, `target_webhook`, `target_file`, `target_bot`, `folder_mute`, `folder_add_topic`, `false_positive_entity`, `true_positive_entity`,
  `no_forward_message`, `once_per_chat`, `reset_hour`, `debounce_ms`, `delete_check_ms`, `ignore_usernames_override`, `ignore_bots`,
  `message_template`, `forward_message`, `cancel_on_owner_reply`, `categories`, `flush_check`, `author_match`, `schedule` and `timezone`.
- `from_user_ids` (per instance) – list of integer sender ids (default `[]`, any
  sender). When set, messages from everyone else are skipped before words,
  categories and prompts, so they cost no LLM calls. If the instance has no
  `words`, `categories` or `prompts`, every message of these senders is
  forwarded, media without text included. `ignore_words`, `negative_words`,
  `schedule`, `debounce_ms` and `once_per_chat` still apply.
- `forward_replied_to` (per instance, default `false`) – before a forwarded reply,
  forward the message it answers to `target_chat` / `target_entity` (not to
  webhook, file or bot). It is skipped when its author is in `from_user_ids` or it
  is already part of the same debounce batch. If it is deleted or cannot be
  forwarded, this is logged and the reply is still forwarded.
- `ignore_usernames_override` (per instance) – if defined, this instance ignores the
  global `ignore_usernames` and uses its own list instead. An empty list (`[]`) means
  the instance ignores no usernames. Omit the key to inherit the global list.

## Per-chat dedup and debounce batching

Two optional, per-instance forwarding features control *when* matches forward.
Both default to off, so existing instances are unaffected.

### First match per chat per day (`once_per_chat`)

When `once_per_chat: true`, the instance forwards only the **first** match per
chat, then suppresses further matches in that chat until the daily reset hour.
This is handy for folder-backed instances: each chat in the folder triggers at
most once per day.

- `reset_hour` (default `6`) – local server hour (0–23) at which each chat
  re-arms. With the default, a chat that matched at 14:00 can match again after
  06:00 the next day. Ignored when `once_per_chat` is false.
- State persists across restarts in `data/seen_chats.json`
  (`{instance: {chat_id: last_forward_epoch}}`), so a restart does not
  re-forward an already-seen chat.

```yaml
instances:
  - name: Folder watcher
    folders: [Work]
    words: ["my username"]
    once_per_chat: true
    reset_hour: 6
```

### Debounce batching (`debounce_ms`)

When `debounce_ms > 0`, a trigger does not forward immediately. Instead the
instance keeps a rolling per-chat buffer of recent messages; every new message
(any sender) resets the timer, and after `debounce_ms` of silence the whole
batch is forwarded under a single match header — capturing conversation context
before and after the trigger. Buffers are in-memory only, so pending batches are
lost on restart.

If several triggers land in one batch, the header from the **first** trigger
wins. Default is `0` (forward immediately).

Example timeline with `debounce_ms: 60000` (60s):

```
10:00:00  "anyone around?"          -> buffered (pre-trigger context)
10:00:30  "my username, help!"      -> trigger, batch starts, timer set
10:00:50  "actually figured it out" -> buffered, timer reset
10:01:50  (60s of silence elapsed)  -> all three forwarded together
```

```yaml
instances:
  - name: Conversation batcher
    chat_ids: [-1001234567890]
    words: ["my username"]
    debounce_ms: 60000
```

`once_per_chat` and `debounce_ms` can be combined: a suppressed trigger does not
start a batch, but messages still buffer for any active batch. Messages without a
resolvable chat ID bypass both features and forward immediately.

### Cancel a debounce batch when you reply (`cancel_on_owner_reply`)

When `debounce_ms > 0` and one of the ignored usernames (the account owner, from
the global `ignore_usernames` or the per-instance `ignore_usernames_override`)
posts in the chat during the debounce window, the accumulated batch is dropped and
**nothing is forwarded** — the conversation is considered already handled.

This is gated by `cancel_on_owner_reply`, which defaults to `true` (opt-out). Set
it to `false` to keep delivering the batch even after you reply. It has no effect
when `debounce_ms` is `0`.

```yaml
instances:
  - name: Conversation batcher
    chat_ids: [-1001234567890]
    words: ["my username"]
    debounce_ms: 60000
    cancel_on_owner_reply: true   # default; set false to always deliver
```

## Monitoring windows (`schedule`)

An instance with `schedule` watches its chats only at the given times. Outside
every window its messages are skipped before any check: no words, prompts or
categories run, nothing is forwarded or counted in stats. Without `schedule`
the instance is always on.

```yaml
timezone: Europe/Belgrade        # global; an instance can override it
instances:
  - name: radiot
    schedule:
      - days: [sat]              # mon tue wed thu fri sat sun; omit = every day
        from: "20:55"            # inclusive
        to: "21:30"              # exclusive
```

- Times are read in the instance `timezone`, else the global `timezone`, else the
  process local time. The Docker image runs in UTC, so set `timezone` when you
  think in local time.
- Several windows may be listed; any one of them makes the instance active.
- A window with `to` earlier than `from` runs past midnight and belongs to the
  day it starts on: `days: [fri], from: "23:00", to: "01:00"` covers Friday
  23:00 to Saturday 01:00.
- Malformed times, unknown days or zones, and `from` equal to `to` are rejected at
  config load.

## Categories gate (TypeSafe)

An instance may classify each message into named categories with the TypeSafe
API (`typesafe_api_key`, see Setup). Gate order per instance:
`words` → `categories` → `prompts`; once a gate fires, later ones are not called.
Messages without text skip the gate.

```yaml
instances:
  - name: Leads
    entities: ["@example_chat"]
    words: []
    categories:
      model: jev-latest      # default
      threshold: 0.5         # in (0, 1], default 0.5
      reply_context: false   # default; true sends the replied-to message too
      after_words: false     # default; true: the gate vetoes word-triggered batches
      shadow: false          # default; true: only log the verdict
      owner_context: 0       # default; last N owner messages go into the context
      instructions: >-
        We help clients with web development. Which category does the chat
        message belong to?
      forward:
        lead_direct: "The author asks for what we sell or looks for a contractor"
        lead_weak: "Early stage: unsure the service fits, asks about price"
      reject:
        competitor: "Contractor ads and offers of own services"
        other: "Process questions, news, off-topic, thanks"
```

- `forward` and `reject` map `name -> description` (description may be `null`).
  Both groups are sent as options of one question, so `reject` categories act as
  explicit contrast.
- Validation: `instructions` required; `forward` non-empty; names match
  `[a-z0-9_]+` and are unique across both groups; `threshold` in `(0, 1]`.
- `p_forward` is the sum of probabilities of all `forward` categories; the message
  is forwarded when `p_forward >= threshold`. The most likely `forward` category
  becomes the hashtag, e.g. `#lead_direct`.
- The trigger reads `category: lead_direct 0.82`. The hashtag is shown as its own
  line in the default header (controlled by `forward_message.show_category`,
  default `true`, independent of `show_trigger`) and is available as
  `{category}` in `message_template`. For `words`/`prompts` matches the header is
  unchanged and `{category}` is empty.
- `target_webhook` with `format: json` gets a `category` field (name without `#`,
  `null` when the gate did not fire).
- On a TypeSafe API error the gate is treated as not fired and `prompts` run.
- `reply_context: true` adds the text of the message being replied to (first
  1000 characters) to the TypeSafe state as `reply_to`, so short replies like
  "me too, please" can be classified. The state then is
  `{chat, reply_to, message}`; the category is still about `message`, so say in
  `instructions` how to use `reply_to`. In forum topics a message that only
  belongs to a topic is not a reply. Costs one extra Telegram request per reply.
  `run_categories_eval` does the same when the parent is in the export.
- `after_words: true` makes the gate a veto that runs after `words` when a
  debounced batch is flushed: a batch classified into a `reject` category (or
  below `threshold`) is not forwarded. Without it `words` and the gate are
  alternatives ("or"). `shadow: true` only logs the verdict and forwards the
  batch anyway, for tuning. `owner_context: N` adds the last N messages of the
  chat owner (not older than 24 hours) to the gate context; `0` disables it.
  With `after_words` the gate never forwards a message on its own (without a
  word); it only vetoes word-triggered batches (with `debounce_ms` the whole
  batch, otherwise the single trigger message). It sees the texts of the batch
  joined by newlines. It is skipped (the batch is forwarded) when the batch has
  an attachment without text (photo, sticker, ...) or no text at all, and fails
  open on a TypeSafe error. A rejection blocks every destination (chat,
  webhook, `target_file`, `target_bot`). Batches opened by a `prompt` are not
  gated. The owner's messages go into the state as `owner_previous` (a list,
  oldest first); say in `instructions` that they are context only.
  `reply_context` is not used in this mode: the gate does not get `reply_to`.
  Every verdict is logged at info with the instance, chat, message ids and the
  winning category (the most likely one over `forward` and `reject`); a
  rejection also logs `p_forward` and the probabilities, and in `shadow` mode
  the line says `shadow` and the batch is sent. Caveat: with `once_per_chat` a
  batch rejected by the gate still consumes the chat's daily slot.
- Credentials are masked before anything is sent to TypeSafe (`message`,
  `reply_to`, `owner_previous`): `user:pass@` in URLs, the value after
  `логин`/`login`/`пароль`/`password`/`токен`/`token` (after `:`, `=`, a dash,
  or a space when the value has a digit or a symbol), and a password-like line
  (one token, 8-64 characters, with a digit) together with the e-mail line above
  it all become `<секрет>`. `ключ` is not a keyword, so VPN keys are kept.
- Quotes are marked. Telegram sends a quote block (plain or expandable) as a
  `MessageEntityBlockquote` entity, so the plain text mixes the author's answer
  with the quoted comment. The gate gets the text with every quote line
  prefixed by `> ` (an empty quote line becomes `>`, a quote always starts on a
  new line); `reply_to` is marked the same way. Say in `instructions` that
  `>` lines are the quoted comment. `words`, `ignore_words`, `negative_words`
  and `prompts` still see the plain text, and a message without quotes is not
  changed.

  ```text
  Ann Smith:
  ok
  > The draft looks good.
  > Please add a summary.

  Task: Blog post
  ```

## External batch check (`flush_check`)

Before a batch is delivered, resender can ask your own HTTP service whether it is
still needed. Rules that depend on the source of the messages live in that
service; resender only follows its answer.

```yaml
instances:
  - name: Support
    words: ["help"]
    debounce_ms: 60000
    flush_check:
      url: http://127.0.0.1:8003/check
      timeout_ms: 10000   # optional, default 10000
```

- `url` – required when `flush_check` is set.
- `timeout_ms` – integer above 0, default `10000`. The limit for the whole
  request.

Request: `POST` with a JSON body.

```json
{"instance": "Support", "text": "Forwarded from: …\n\nfirst message\n\nsecond message\n"}
```

`text` is exactly what `target_file` would write for the batch: the
`Forwarded from: …` source line, then the message texts, with quote lines marked
by `> ` and attachments named by kind. The instance does not need `target_file`.

Response: JSON.

```json
{"decision": "drop", "reason": "already handled"}
```

`decision` is `keep` or `drop`.

- Only HTTP 200 with `decision` equal to `drop` drops the batch. The whole
  delivery is cancelled: chats, webhook, file and bot. It is not counted as
  forwarded; `flush_check_dropped` in the statistics counts it. The log gets the
  instance name, the message IDs and the first 200 characters of `reason`, never
  the batch text.
- The check **fails open**: a connection error, a timeout, another status,
  invalid JSON, any other answer or a failure to build the text delivers the
  batch and logs a warning.
- It runs at delivery time: after the `debounce_ms` window and after
  `delete_check_ms`.
- With `once_per_chat`, a dropped batch still counts as the chat's match until
  the next reset.

## Author alerts (`author_match`)

An instance with `author_match` decides by the author alone: when somebody from a
local contacts list writes in one of its chats, `target_chat` / `target_entity`
get one message with the contact name, username, chat title, text, message link
and contact card link. `words`, `prompts`, `categories`, `debounce_ms` and the
other targets are not used; `ignore_words`, `negative_words`, `ignore_usernames`,
`ignore_bots` and `schedule` still apply. No LLM is called.

```yaml
  - name: contacts-watch
    chat_ids: [-1001234567890]
    target_chat: -1009876543210
    author_match:
      file: data/contacts.json
      exclude_file: data/contacts-exclude.txt
      cooldown_days: 30
```

- `file` – required. JSON written by your own export:
  `{"contacts": [{"id": 1, "name": "Jane Doe", "url": "https://crm.example/contact/1",
  "usernames": ["jane_doe"], "user_ids": [123456]}]}`. A sender matches by numeric id
  or by username (case-insensitive). If the Telegram name does not look like
  `name`, the alert asks to check that it is the same person.
- `exclude_file` – optional, one contact `id` per line, `#` starts a comment.
- `cooldown_days` – at most one alert per contact in this many days, default 30.
  Kept in `data/author_match_seen.json`, so it survives a restart.
- Both files are re-read when they change, no restart needed. A missing, broken or
  empty contacts file only logs a warning; other instances keep working.
- Only messages written after the start are reported, never the history.
- Keep both files out of git (`data/` already is).

## Configurable forwarded message

Before each forwarded message the bot sends a preface describing *why* the message
matched and *where* it came from. By default this is the historical layout:

```
word: my username

Forwarded from: private @username, Name: User Name
```

This preface is configurable per instance, which is useful when the target is an
agent (e.g. Hermes) that needs the source details in a specific shape. **With no
new config the output is byte-identical to the default above.**

`no_forward_message: true` still suppresses the preface entirely and takes
precedence over every option below.

### Option 1 — full template (`message_template`)

Set `message_template` to a string with placeholders. When present it overrides
the layout completely. Available placeholders (unknown placeholders and missing
values render as an empty string, never an error):

- `{trigger}` – the match reason (e.g. `word: my username` or `prompt name: 4/5`).
- `{source}` – the full `Forwarded from: …` source line.
- `{username}` – the sender `@username` (or empty).
- `{name}` – the sender full name (or empty).
- `{chat}` – the chat title/type.
- `{url}` – the message link `https://t.me/c/<chat_id>/<msg_id>` (empty for
  private chats).
- `{category}` – `#<name>` when the categories gate fired, otherwise empty.

```yaml
instances:
  - name: Hermes feed
    words: ["my username"]
    message_template: "{trigger}\n{source}"
```

A lead card that keeps the sender visible even when the forwarded copy hides
the author:

```yaml
    message_template: "{category}\n{trigger}\n\nForwarded from: {chat}, {url}\nReferral: chats\nName: {name}\nTelegram: {username}"
```

### Option 2 — flags + wrap (`forward_message`)

When `message_template` is absent, the preface is assembled from the
`forward_message` block:

- `show_trigger` (default `true`) – include the match reason.
- `show_category` (default `true`) – include the `#<category>` hashtag line when the
  categories gate fired. Independent of `show_trigger`.
- `show_source` (default `true`) – include the `Forwarded from: …` line.
- `prefix` (default `""`) – free text prepended to the preface.
- `suffix` (default `""`) – free text appended to the preface.

With both `show_trigger` and `show_source` enabled the original
`{trigger}\n\n{source}` spacing is preserved.

```yaml
instances:
  - name: Source only
    words: ["my username"]
    forward_message:
      show_trigger: false
      show_source: true
      prefix: "🔔 "
      suffix: ""
```

Precedence: `no_forward_message` → suppress; else `message_template` if set; else
the `forward_message` flags with `prefix`/`suffix`.

`folder_add_topic` is a list of topics that should exist in every chat inside the
instance folders. When a topic is missing, the client will create it, send an
optional activation message inside the new thread, and invite an optional
`username` to the chat.

## Running

```bash
python -m src.main
```

The application will listen to new messages in all configured instances and
forward those containing any of the specified words to their target chats.

Statistics about processed messages are stored in `data/stats.json` and include
overall, per-instance and per-day counters. Besides the total processed
messages, the file tracks how many were forwarded in total, due to word matches
or prompt matches, and token usage in each scope: `input_tokens` (prompt),
`output_tokens` (completion), and `tokens` (total from the API when available,
otherwise the sum of input and output). The `categories` gate adds
`typesafe_input_tokens` (TypeSafe/Jev input tokens per request), kept separate
from the OpenAI counters so the two can be priced independently. `flush_check_dropped`
counts the batches dropped by `flush_check`. With `debounce_ms`, the forwarded count
for a triggering message is recorded when the batch flushes, not when the trigger
arrives; context messages pulled into a batch are still counted as not forwarded.
Instances
that use Telegram `folders` also get a `chats` field: a sorted list of normalized
chat IDs currently resolved from those folders (updated on startup and on each
folder rescan). If you have
a file in the old format (without the `stats` section), it will be automatically
converted on startup using the new `Stats` structure. Trace IDs for forwarded
messages are saved in `data/trace_ids.json`, grouped by chat ID.

## Bulk operations

Use the `bulk` CLI to perform batch operations on all chats in a folder:

```bash
# Mute all chats in a folder
python -m src.bulk --folder MyFolder --mute

# Add a user to all chats in a folder
python -m src.bulk --folder MyFolder --add-user @username

# Remove a user from all chats in a folder (kick, user can rejoin later)
python -m src.bulk --folder MyFolder --remove-user @username

# Combine actions
python -m src.bulk --folder MyFolder --mute --add-user @username
```

## Webhook delivery (`target_webhook`)

In addition to forwarding matched messages to a Telegram chat, an instance can
POST each match to an HTTP endpoint. This runs alongside the existing
`target_chat` / `target_entity` delivery — it does not replace it. Webhook
failures are logged and swallowed, so they never block Telegram forwarding or
raise out of the handler. Requests use a short 10-second timeout and non-2xx
responses are logged.

Configure it under any instance:

```yaml
instances:
  - name: Example (text)
    words: [hello]
    target_webhook:
      url: http://127.0.0.1:8002/webhook
      format: text   # default

  - name: Example (json)
    words: [hello]
    target_webhook:
      url: http://127.0.0.1:8002/webhook
      format: json
```

Payload formats:

- `text` (default): one line, e.g.
  `From: @user, Name: John Doe, Message: Hello, how are you?`
- `json`: an object with `from_username`, `from_name`, `message_text`,
  `chat_id`, `message_id`, `message_url`, `timestamp`, `category` (category
  name without `#`, `null` when another gate fired).
  The `text` format is unchanged.

Only `text` and `json` are accepted; any other value is rejected at config
load time.

## Inbox files (`target_file`)

An instance can also write every forwarded batch to its own Markdown file in
an inbox directory. A watcher can then pick up each new file, for example to
start an agent on it. Like `target_webhook`, this runs alongside
`target_chat` / `target_entity` and never blocks them: write errors are logged
and swallowed.

```yaml
instances:
  - name: Inbox
    words: [hello]
    debounce_ms: 120000
    target_entity: https://t.me/some_bot
    target_file:
      dir: /vault/incoming-telegram   # path inside the container
```

- One batch = one file. Without `debounce_ms` a batch is the single matched
  message; with it, the trigger plus the messages of the same chat collected
  during the debounce window.
- File name: `YYYY-MM-DD_HH-MM-SS_<login or chat>_<msg_id>.md`. The time is the
  trigger's date in **UTC**, `<login>` is the sender's username (else the chat
  username, else `chat<id>`), `<msg_id>` is the trigger's message id. Only
  `[A-Za-z0-9_.-]` is used, so the name is safe in shell arguments and window
  titles. An existing name gets a `_2`, `_3`, … suffix.
- Content: the first line is the `Forwarded from: …` source line (the
  `{source}` placeholder of `message_template`), then the text of every message
  in the batch in order, separated by blank lines. Quote lines start with `> `,
  as in the categories gate. Attachments are not saved,
  only their Telethon kind (`photo`, `video`, `document`, `voice`, `sticker`, …):
  a caption is preceded by a `[вложение: <kind>]` line, an attachment without
  text becomes `[вложение без текста: <kind>, не сохранено]`. Link previews are
  not attachments. `message_template` and
  `forward_message` do not apply to the file.
- Atomic: the file is written to `.<name>.tmp` in the same directory, synced to
  disk and renamed, so a file under its final name is always complete. Watchers
  should ignore dot files.
- The resender never edits or deletes inbox files; moving processed files is
  the consumer's job. The directory must exist: a missing one is logged as an
  error and nothing is written (so files never land in a non-mounted path).

## Bot delivery (`target_bot`)

Forwards made from your own account do not notify you. An instance with
`target_bot` sends each forwarded batch through a Telegram bot instead, so the
message arrives from the bot and your phone rings. It runs alongside
`target_chat` / `target_entity`; leave those out to get the match only from the
bot.

```yaml
bot_token: "123456:ABC..."        # global, from @BotFather
instances:
  - name: radiot
    entities: [https://t.me/radio_t_chat]
    words: ["Вещание началось. Приобщиться можно тут"]
    target_bot:
      chat_id: 241225329          # your user id: start a chat with the bot first
      # token: "654321:XYZ..."    # optional, overrides the global bot_token
```

- `chat_id` is required: a numeric id or a `@channel` username. A user must
  have pressed **Start** in the bot once, otherwise Telegram answers
  `chat not found`.
- The token is `target_bot.token`, else the global `bot_token`; a `target_bot`
  without either is rejected at config load.
- The bot is not a member of the source chat, so it cannot forward the
  original. It sends one plain-text message per batch: the usual preface
  (`message_template` / `forward_message` / `no_forward_message` apply), then
  each message's text and its link (`t.me/<chat>/<id>` for a public chat,
  `t.me/c/<id>/<msg>` otherwise). Attachments are not sent. Longer than 4096
  characters is cut.
- Requests go through `proxy_url` when it is set. Errors are logged (the token
  is masked) and swallowed.

## Chat subscriptions for Claude Code sessions

`claude-wt telegram connect <chat>` (see the claude-wt docs) delivers the
messages of one chat into a running Claude Code session. The resender's part is
to watch the subscriptions and write message batches; there is nothing to
configure in `data/config.yml`, and it is independent of instances: ignore lists
and `ignore_bots` do not apply, and a failure does not affect forwarding.

Files live in `data/connect/` (`<sid>` is the session UUID in lower case):

| File | Written by | Content |
|---|---|---|
| `subs/<sid>.json` | claude-wt | `{v, sessionId, chat, topic, delaySec, requestId}`; its mtime is the sign of life |
| `state/<sid>.json` | resender | `{v, requestId, ok, chatId, title, topic, error, ownAt}` |
| `out/<sid>/<unix ms>-<first id>.json` | resender; claude-wt removes | `{v, chatId, title, topic, messages: [{id, name, username, own, date, text, replyTo, media}]}` |

- `chat` is `@login`, a `t.me/...` link (`t.me/c/<id>/<topic>` too), an invite
  link, or a numeric id. Other text is refused: it is never searched by name. So
  is a chat the account is not a member of.
- `chat: "last"` (`claude-wt telegram connect last`) is the chat where you wrote
  your latest message, looked for in the 200 most recent dialogs (100 latest
  messages of a chat; joins, pins, calls and other service messages do not
  count). Bots, Saved Messages, broadcast channels and chats
  you are not a member of are skipped. In a forum the topic of that message is
  taken; `topic` in the subscription wins over it. The choice is kept across
  restarts of the resender; connecting again searches anew.
- The number in a link (`?thread=N` wins over the path) is a topic only in a
  forum; `topic` on a chat without topics is an error.
- The folder is checked every 2 seconds. A batch is written after `delaySec`
  (default 10) of silence, at most 120 seconds after its first message. Your own
  messages start a batch like anybody else's (claude-wt drops the ones the
  session sent itself). Edits, reactions, joins and pins do not.
- `ownAt` is the time (unix seconds) of your latest own message in the chat (in
  the topic) since `connect`, `null` before it. claude-wt compares it with the
  time of the session's open question. It survives a restart of the resender.
- A subscription not touched for 24 hours is removed with its `state` and `out`.
- Messages that arrive while the resender is down are not delivered.

## Manual webhook testing

A tiny HTTP listener is provided for manual end-to-end testing of an
instance's `target_webhook`. It binds to port 8002 by default, prints every
incoming request (method, headers, body) to stdout, and responds with
`200 OK` and a small JSON ack:

```bash
python scripts/test_webhook_server.py            # listens on 127.0.0.1:8002
python scripts/test_webhook_server.py --host 0.0.0.0 --port 9000
```

Point an instance's `target_webhook.url` at `http://localhost:8002/` (or any
path) and trigger a matching Telegram message to confirm delivery.

## Generate evaluation datasets

Build evaluation tasks from collected true and false positive messages:

```bash
python -m src.generate_evals --suffix run1
```

Use `--config` to provide a custom path to `config.yml` if needed.

Datasets and configuration files will be written to `data/evals/` with the
provided suffix. Each line in `messages.jsonl` also contains a `trace_id`
linking back to the corresponding Langfuse trace.

## Run evaluations

After generating datasets, run them with [DeepEval](https://github.com/confident-ai/deepeval):

```bash
python -m src.run_deepeval --instance "Inst" --prompt "Prompt" --suffix run1
```

Use `--config` to provide a custom path to `config.yml` if needed.
The command exits with status code `1` if accuracy is below 80%.

To evaluate using OpenAI's Evals API:

```bash
python -m src.run_openai_evals --instance "Inst" --prompt "Prompt" --suffix run1
```

The runner respects any `model` or `temperature` options defined in the prompt
configuration and forces JSON responses that match the `EvaluateResult` schema.

### Categories gate evaluation

Compare the TypeSafe categories gate with a gold labeling over
[telegram-download-chat](https://github.com/popstas/telegram-download-chat)
JSON exports:

```bash
python -m src.run_categories_eval --instance "Inst" \
  --export data/exports/chat1/messages.json --export data/exports/chat2/messages.json \
  --gold data/evals/gold.json --label baseline
# or a standalone gate file (model, threshold, instructions, forward, reject):
python -m src.run_categories_eval --categories gate.yml --export ... --gold ...
```

`--instance` reads the instance's `categories` block from `data/config.yml`
without connecting to Telegram; `--categories` only needs `TYPESAFE_API_KEY`.
Gold is a JSON list of `{"chat_id", "message_id", "label", "is_bot"}` (extra
keys such as `note` are ignored). Messages with `is_bot: true` are skipped
(mimics `ignore_bots`), messages without a gold row count as `unlabeled`, and
messages whose API call failed count as `errors`. Quotes in the export
(`MessageEntityBlockquote` in `entities`) are marked with `> ` the way the live
gate sees them. Options: `--out DIR`
(default `data/evals`), `--concurrency N` (default 4), `--label NAME`.

Stdout shows forwarded/total per label, precision/recall, the acceptance checks
and the misses (ids only, no message text). The full report with texts is
written to `<out>/categories-eval-<label>.json`.

#### `--rows`: JSONL input with owner context

For a gate that sees the account owner's earlier messages (`owner_context`),
pass ready-made rows instead of `--export`/`--gold` (the two modes are mutually
exclusive):

```bash
python -m src.run_categories_eval --instance "Inst" --rows data/evals/rows.jsonl --label dm-gate
```

One JSON object per line; `text` goes to the gate as is (for a debounce batch
it is the messages joined by `\n`), `owner_previous` (list of strings) and
`chat` (string, the chat name the live gate sends as `chat`) are optional:

```json
{"id": "r1", "text": "Need a quote for the project", "owner_previous": ["Sent you the price list"], "label": "forward"}
```

`label` is `forward` or `reject` (a gate category name is accepted too);
unknown labels abort the run, as does a malformed or wrongly typed row
(the error names `path:line`). Acceptance in this mode: no errors, at most one
missed `forward` row, and at least 60% of `reject` rows not forwarded. The
report and stdout refer to rows by `id`.

### Langfuse tracing

Set `langfuse_public_key` and `langfuse_secret_key` in the config to enable
tracing with [Langfuse](https://langfuse.com). Optionally specify
`langfuse_base_url` if using a self-hosted instance.
The client uses the Langfuse OpenAI integration, so all OpenAI calls are
automatically traced. Each request is tagged with the instance name and chat
name to make debugging easier.

#### Langfuse prompts

Prompts used for LLM evaluation can be stored in Langfuse. Set
`langfuse_name`, `langfuse_label`, `langfuse_version`, or `langfuse_type`
under a prompt entry in the config to fetch the text from Langfuse at startup.
When the local text differs from Langfuse, a new version is automatically
created and `langfuse_version` updated. The optional `config` field is forwarded
to Langfuse when creating versions. See `config-example.yml` for an example.
The compiled prompt is linked to Langfuse generations via `update_current_generation`.

## Development

It is built using [Telethon](https://github.com/LonamiWebs/Telethon).

Install pre-commit hooks:

```bash
pre-commit install
```

This will automatically run `black` and `isort` before each commit.

### Changelog and releases

The changelog is generated from [conventional commits](https://www.conventionalcommits.org/)
with [git-cliff](https://git-cliff.org/) (`cliff.toml`). The pre-commit hook keeps
[`CHANGELOG.md`](CHANGELOG.md) up to date; regenerate it manually with:

```bash
git-cliff -o CHANGELOG.md
```

`task:`, `chore: release` and merge commits are excluded from the changelog.

To cut a release, bump `version` in `pyproject.toml`, then tag and push:

```bash
git tag vX.Y.Z && git push origin vX.Y.Z
```

The [`release` workflow](.github/workflows/release.yml) generates the release notes for the
tag with git-cliff and publishes the GitHub release automatically.
