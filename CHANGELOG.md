# Changelog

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
