# Changelog

## 0.1.0a1

Initial alpha pre-release of `camosur`:

- Standard-library IRCv3 client (`camosur/irc/`) with TLS fingerprint pinning, SASL PLAIN, CTCP, ident, and `!botlist`/`!rollcall`.
- SQLite `items` bridge (`relay/`, `shared/`), single-process and split `--only relay|brain` execution (`runner/`), and `camosur init` / `camosur run` zero-config setup.
- Multi-provider LLM support (`anthropic`, `openai`, `ollama`, `bedrock`) with outbound guard screening, spend caps, and nightly reflection.
- Built-in activities: conversational chat, West Marches SRD 5.1 game master (`!dnd`), `!slap`, and `!help`.
