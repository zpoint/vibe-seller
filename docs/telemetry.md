# Telemetry

vibe-seller sends anonymous, aggregate usage events to help maintainers
understand adoption and reliability. **No business content is sent**:
no task titles, store/product names, error message text, screenshots,
chat content, email addresses, or credentials. Identification is by
an anonymous UUID
(`~/.vibe-seller/data/install_id`), never by user or email. Seats on a
multi-user install are counted with a one-way pseudonym
(`sha256(install_id:user_id)`, truncated) — the raw user id never
leaves the machine.

**One deliberate exception: custom AI provider labels.** Preset
providers are reported as a fixed enum (`deepseek`, `minimax`, …). For
a provider the user configured themselves, the name they gave it and
the HOSTNAME of its base URL are reported (e.g. `api.example.com`) so
the maintainers can see which custom endpoints people actually use.
The full base URL, its scheme, port, path, any key embedded in it, the
model, and the API key are never sent; a bare IP or `localhost` is
reported as `local`.

The same goes for the name an MCP client reports about itself when it
connects (e.g. `claude-code`): it is sent lowercased and cut to 40
characters, so the maintainers can see which agents drive vibe-seller.

The platform names of tasks and connected stores (e.g. `amazon`) are
also sent as entered, so the maintainers can see which platforms people
work on.

## Chat channels

A bot you chat with (Settings → Remote Control) reports only that it is used,
never what is said: message text, file names, chat ids and bot credentials are
not sent. Platform, chat type, outcome and reason are fixed lists; the person
is the same one-way pseudonym.

| Event | Properties |
| --- | --- |
| `chat_channel_connected` | `platform` |
| `chat_channel_disconnected` | `platform`, `reason` |
| `chat_user_bound` / `chat_user_unbound` | `platform`, `user_hash` |
| `chat_message_received` | `platform`, `chat_type`, `has_file`, `user_hash` |
| `chat_reply_sent` | `platform`, `chat_type`, `outcome`, `duration_bucket`, `sent_file` |

The daily heartbeat adds `chat_channel_platforms` and `chat_bound_user_count`.
The bot reaches Vibe Seller through a token of its own, which is not counted as
MCP or API-token use.

## Repeated events

An event that can repeat in a loop is counted, not sent each time, and
none is dropped: `calls` is the number of occurrences an event stands for
(sum it to count them) and `window_s` how long they were collected.

The MCP events are sent once an hour per key (`app/telemetry_rollup.py`).

`api_request_failed` (timeout, network error or 5xx) carries the route
shape, method, kind, status for a 5xx, the deadline of the first failure
(`timeout_ms`), and no names. The first failure of a method + route +
kind + status is sent at once; later ones are summarised after 5 minutes,
then at doubling intervals up to 1 hour, when the route answers again,
and when the page is closed (`frontend/src/lib/eventAggregator.ts`). After
an hour without one, the next failure is sent at once again.
`report` says why it was sent, and `first_at` / `last_at` / `duration_s`
give the span since the first failure. Each open tab counts on its own.

## Web access poll

Settings → Remote Control asks each user account once whether they
want remote web access and, if so, whether they would pay for it. The
feature does not exist yet: the answer only counts interest, is stored
on this machine (on the user's row) and is reported once. The poll
uses the same `telemetry.is_enabled()` gate as every other event:
while telemetry is off (the `VIBE_SELLER_TELEMETRY=0` env var, the
Settings toggle, or a built-in guard) it is hidden and nothing is
recorded or sent. Switching telemetry off while a card is open or
counting down hides the card at once (the `settings_changed` SSE
event); an answer that reaches the server while it is off is refused
(`recorded: false`) and changes nothing.

| Event | Properties |
| --- | --- |
| `web_access_poll_answered` | `wants_access`, `willing_to_pay` (`yes` / `no` / `unknown` / `not_asked`), `user_hash` |

`willing_to_pay` is `unknown` when the user said they want it but did
not answer the second question, and `not_asked` when they said they do
not want it.

## Opt out

Pick whichever fits:

- **Settings UI**: Settings → AI Agent → toggle "Anonymous usage
  telemetry" off.
- **Env var**: `VIBE_SELLER_TELEMETRY=0 ./start.sh`.

When off, no requests leave the machine.
