# Changelog

## Unreleased

- Breaking: the West Marches package is `brain/west_marches` (was `brain/game`), and its model route, activity entry point and guard cue are named `west_marches` (were `game`). Rename `routes.game` to `routes.west_marches` in the configuration.
- Breaking: a campaign always plays on the `west_marches` route. `campaign create` takes no route argument and refuses when that route is missing or does not speak.
- Eval cases that name an unknown route or cue fail at load.

## 0.4.1

- Fixed the outbound guard dropping `!weather`, `!seen` and `!slap` replies as off topic: the command being answered is now in the transcript it reviews.
- Channels on a network that is no longer configured are not ticked, reflected on or shown on the status page, and `channel list` reports them as `network not configured`. Stored rows are kept.
- `!weather` replies use normal capitalization and C/F units.

## 0.4.0

- Added `!weather <location>` channel activity (`brain/weather/`) backed by Open-Meteo geocoding and current conditions, with a two-tier in-memory TTL cache, optional `weather_function` Lambda proxy for IPv6-only hosts, guarded LLM replies, and deterministic ASCII fallback.

## 0.3.0

- Added `!seen <nick>` channel activity (`brain/seen/`) backed by a dedicated per-channel last-seen index (`CHAN#<net>#<chan>/SEEN#<nick>`) with strict channel-only privacy isolation, 1-hop `NICK` tracking, per-channel timezone formatting, guarded LLM replies, and deterministic fallback.

## 0.2.0

- Added pure-stdlib cultural observance calendars (`US`, `CA`, `GB`, `AU`, `INTL`) with a 3-day window (`Yesterday`, `Today`, `Tomorrow`) and full local calendar date in chat prompts (`brain/calendar.py`, `brain/context.py`).
- Added bot-level and per-network `calendars` configuration, plus per-channel `channel calendars` and `channel timezone` owner commands.

## 0.1.0

First public release of `camosur`:

- Constructed three-lune `logo.svg` mark with flat fills.
- Updated `pydantic-ai-slim` to `2.77.0` and removed unused `relay/requirements.txt`.

## 0.1.0a1

Initial alpha pre-release of `camosur`:

- Standard-library IRCv3 client (`camosur/irc/`) with TLS fingerprint pinning, SASL PLAIN, CTCP, ident, and `!botlist`/`!rollcall`.
- SQLite `items` bridge (`relay/`, `shared/`), single-process and split `--only relay|brain` execution (`runner/`), and `camosur init` / `camosur run` zero-config setup.
- Multi-provider LLM support (`anthropic`, `openai`, `ollama`, `bedrock`) with outbound guard screening, spend caps, and nightly reflection.
- Built-in activities: conversational chat, West Marches SRD 5.1 game master (`!dnd`), `!slap`, and `!help`.
