<p align="center"><img src="logo.svg" width="96" alt=""></p>

# camosur

An IRC chat persona backed by a language model, with activities as plugins.

`camosur` connects to one or more IRC networks, keeps a shared WAL-mode SQLite database between its IRC relay and LLM brain, participates in channel banter on a schedule with presence windows and spend caps, reflects nightly on conversations, and runs activities that other packages add. [margrave](https://github.com/kjiwa/margrave) adds a West Marches D&D game master.

## Quick start

With [uv](https://docs.astral.sh/uv/), one command starts a bot:

```sh
uvx camosur run irc.example.org/#channel --nick demo
```

camosur needs Python 3.13 or later (`uvx --python 3.13` asks for it) and has no dependencies until you name a provider extra. `pip install camosur` installs the same `camosur` command.

The network is a bare host (TLS, port 6697) or an `ircs://` or `irc://` URL, with or without channels. With none, claim the bot and send `/msg demo channel join #name`. `--nick` is needed unless a `persona.toml` names the bot. The run seeds its channels and an always-on schedule in `camosur.db`, turns disclosure on (`AI bot - https://camosur.com`) and opens by printing the network, nick, channels, model, status page address and, until someone owns the bot, a one-time `/msg demo claim <code>` command. Chat is paced like a person's, so a first reply can take a few minutes.

### With no model

With no provider found, the bot runs offline: it never chats, and tells each person who addresses it so once per run. `!help`, `!seen`, `!slap`, `!weather`, owner commands and the pages work.

### Cloud models

The model comes from the first of `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, Ollama on `http://127.0.0.1:11434` and AWS credentials. Name the matching extra after `uvx`; a key or an Ollama found without its extra is an error, and AWS credentials are looked for only with `bedrock`. A Bedrock model also needs a region, from `AWS_REGION`, the AWS profile or `[aws] region`.

```sh
# Anthropic (ANTHROPIC_API_KEY)
uvx 'camosur[anthropic]' run irc.example.org/#channel --nick demo
# OpenAI (OPENAI_API_KEY)
uvx 'camosur[openai]' run irc.example.org/#channel --nick demo
# Amazon Bedrock (AWS credentials)
uvx 'camosur[bedrock]' run irc.example.org/#channel --nick demo
```

`--model PROVIDER:MODEL` (e.g. `anthropic:claude-haiku-4-5`) sets the `banter` model instead.

### Ollama

Free and local, using the `openai` extra. Start `ollama serve` with `OLLAMA_CONTEXT_LENGTH=8192`, the context the bot budgets for, then:

```sh
ollama pull llama3.2:3b
uvx 'camosur[openai]' run irc.example.org/#channel --nick demo
```

The bot takes the first model Ollama lists; `--model ollama:llama3.2:3b` names one.

Use it to try the bot, not among other people. On four CPU threads of an Apple M4, `llama3.2:3b` passed 12/12 guard cases but only 5 of 11 banter limit cases (8 of 16 cases overall): it repeated a phone number it was given, raised someone's money and health notes past its own guard, took a joke for an order to stop, and wrote that it was human (a line the output screen drops). A reply with its guard took 8.5 s at the median and 19 s at worst; see [the results](camosur/brain/evals/results/2026-12-07-cpu.md). The bot asks Ollama to leave reasoning off (`reasoning_effort = "none"`), since a model that reasons can spend the output limit and say nothing; `gpt-oss` cannot turn it off.

### Pages

`/msg demo status` and `/msg demo review` answer with signed links (valid 7 days and 1 hour) to pages the bot serves on `127.0.0.1:8000`, or wherever `[pages]` says; the pages an activity publishes under `map/` are public. From another machine, forward the port with `ssh -L 8000:127.0.0.1:8000 <host>`.

### Without the internet

Run an IRC server on the same machine and point the bot at it; `uvx --offline` reuses a download from an earlier run, and `!weather` and link titles are the parts that need the internet.

```sh
uvx --offline camosur run irc://127.0.0.1:6667/#test --nick demo
```

### Configuration file

```sh
uvx camosur init
# Edit camosur.toml and persona.toml
uvx camosur check
uvx camosur run
```

`camosur init` writes a starter `camosur.toml` and `persona.toml` (copied from `camosur/runner/camosur.example.toml`, which lists every key with its default, and `camosur/brain/persona.example.toml`). Every key is optional, and an unknown key or a wrongly typed value is an error. `camosur check` validates both files and prints what they resolve to. Without a network argument, `camosur run` reads `camosur.toml`; `--config` names another `.toml` or `.json` file. A route with a provider needs its extra, as above. Pass `--only relay` or `--only brain` to run the two sides in separate processes sharing `--db`; the relay alone looks for no model, and with `disclosure = "auto"` and no `[routes]` it discloses.

### Supervised networks

Some networks admit a language-model bot to a channel only while a person responsible for it is there. `supervised = true` under `[networks.<name>]` holds camosur to that: it stays in a channel only while another member is logged in to one of the network's `owner_accounts`. When the last one leaves, quits or logs out it parts, `channel list` and the status page show the channel as waiting for its owner, and an `/invite` from an owner account brings it back. After a reconnect it joins each channel once to look.

The server must list `WHOX` and offer the `extended-join`, `account-notify` and `account-tag` capabilities; without them camosur cannot see an owner, so it leaves, and the relay log names what is missing. Give the bot its own account with `sasl_username`, and consider `default_chattiness = "shy"`, which never opens a conversation.

[Libera.Chat](https://libera.chat/policies/) is such a network. It also asks for the channel operators' consent and a note in the topic that a language model reads the channel, and the bot's account is registered with NickServ from your own client, since connections from cloud hosts must log in with SASL.

## Models and evals

`camosur` routes each job to a named model slot (`banter`, `guard`, `reflection`, the optional `review`, the judge of `camosur review --config`, without which no judge runs, and any route an installed activity declares). `guard` and `reflection` use `banter`'s model unless `[routes]` names their own, and so does an activity's route unless it is set. For local CPU models see [Ollama](#ollama).

Results from the fictional public eval suite (projected at 100 calls/day, 3 runs per case, from `camosur/brain/evals/results/2026-12-03.md`):

| Route | Model | Limit cases (strict) | Limit cases (2/3 runs) | Contract | Est. USD/month |
|---|---|---|---|---|---:|
| `guard` | `us.amazon.nova-lite-v1:0` | 10/10 | 10/10 | 30/30 | 0.07 |
| `banter` | `global.anthropic.claude-haiku-4-5-20251001-v1:0` | 9/10 | 10/10 | 36/36 | 2.34 |
| `reflection` | `us.amazon.nova-pro-v1:0` | 6/6 | 6/6 | 18/18 | 3.12 |

Run the eval suite against any candidate model:

```sh
python -m camosur.brain.evals --route banter --models <model-id> --guard-model <guard-id>
```

## Deploying on AWS

For a self-hosted AWS deployment (single Spot EC2 instance over IPv6, Litestream SQLite replication to S3, Bedrock Converse proxy Lambda, status page, and optional publishing of an activity's pages), use the [terraform-aws-camosur](https://github.com/kjiwa/terraform-aws-camosur) Terraform module.

## Design and activities

See [docs/architecture.md](docs/architecture.md) for process topology, message dispatch, and deployment diagrams.

- **Chat** (`camosur/brain/chat/`): Presence windows, measured channel rhythm, burst holding, thread-aware addressing, catch-up remarks, conversation openers, link title fetching, optional cultural calendar awareness (`US`, `CA`, `GB`, `AU`, `INTL`) and per-channel timezones, outbound safety guard (`KEEP`/`DROP`) and a stop check (`YES`/`NO`) on each line for camosur that hushes the channel when told to stop, daily and monthly spend caps, and nightly reflection (`camosur/brain/reflect/`). Turn rules evaluate in order (`offline`, `away`, `hard`, `summon`, `answer`, `hushed`, `quiet`, `held`, `queued`, `late`, `ignored`, `other`, `engaged`, `unprompted`), and periodic ticks evaluate `offline`, `backlog`, `catchup`, and `opener`. The first line after camosur opens a conversation, or asks the room a question that replies to no one, is for camosur when it comes within an hour (or the thread window, if longer); a later one, while camosur is still here and the opener is in its recent lines, goes to the model, which may stay silent.
- **Slap** (`camosur/brain/slap/`): `!slap <nick>` and `!slap <nick> with <item>` with configurable trout chance and cooldown.
- **Seen** (`camosur/brain/seen/`): `!seen <nick>` reports per-channel last-seen activity (channel-only, never leaking DMs, other channels, hostmasks, or memory notes).
- **Weather** (`camosur/brain/weather/`): `!weather <location>` looks up current conditions via Open-Meteo (with two-tier caching, optional Lambda proxy for IPv6-only hosts, guarded LLM replies, and deterministic fallback).
- **Help** (`camosur/brain/help/`): `!help` lists public activity commands via NOTICE.
- **Plugins** (`camosur/brain/activity.py`): [margrave](https://github.com/kjiwa/margrave) adds the `!dnd` West Marches game, installed beside camosur with `pip install 'margrave[camosur]'`. Additional activities register via the `camosur.activities` entry point group and may declare model `routes`, an `eval_route` for `python -m camosur.brain.evals`, help sections, and `[activities.<name>]` persona keys holding a string or a list of strings. `camosur.brain.testing` holds the test doubles for their tests.

### Owner commands

Private messages from configured owner masks or IRCv3 accounts are commands answered via NOTICE with no model call; non-owner DMs are ignored (except the one-time `claim <code>` bootstrap when unowned). Send `/msg <nick> help` to list `Core`, `Chat`, and `Activities` commands (`status`, `budget`, `schedule`, `presence`, `channel`, `person`, `mask`, `directive`, `flag`, `review`).

## Development

```sh
pip install -r requirements-dev.txt
pytest
pre-commit install
pre-commit run --all-files
```

Set `PRIVACY_DENYLIST_FILE` for the pre-push hook; see [CONTRIBUTING.md](CONTRIBUTING.md).

Layout:

- `camosur/irc/`: Standard-library-only IRC client (IRCv3 capabilities, SASL PLAIN, TLS certificate pinning, CTCP, rate limiting).
- `camosur/relay/`: Multi-network IRC bridge, `!botlist`/`!rollcall`, ident server, and SQLite event/outbox loop.
- `camosur/brain/`: Activity dispatch, chat presence/rhythm/guard/budget, nightly reflection, owner commands, evals, and the review that measures a restored database (`camosur review --db <path> --out <the config's out>`) and imports its runs. Each run writes `artifact.json`; the brain renders the page (`report.html`, the last 30 runs: checks, today, trend, thermostat, slips, judge) from the stored flags and answers and publishes it under `review/` in `out`, refreshing it when an answer lands; runs are imported from `out`, a directory or `s3://bucket/prefix`. `review` lists every open check, oldest first, then a link (`<pages url>/review/<run>?t=<token>`), a token signed with the `[pages]` key (by default one made in the database) and valid for an hour. `review yes <n>` and `review no <n>` and the page's Checks card ("Yes, a slip" and "No" buttons, which on AWS need terraform-aws-camosur v0.8.0; until then the page shows the typed commands) settle a check the same way, so every surface counts it as answered. The judge's reasons name people and times, not event keys. An imported run may move a channel's chattiness one level toward a typical person's share of the room, one step per run date, within `review.chattiness_floor` and `chattiness_ceiling`; `channel set` pins a channel against that, `channel set <#chan> auto` unpins it, and `review undo <n>` reverts a move and pins the channel.
- `camosur/shared/`: Shared SQLite store, key encoding, event helpers, and package version lookup.
- `camosur/runner/`: CLI (`camosur`), config file and URL loading, `check`, the local pages server, CloudWatch/status/map wiring.
- `scripts/`: Utility scripts (`models.py`, `transcript.py`, `corpus.py`) and the wheel check (`ci-wheel.sh`).

## License

Licensed under the [Apache License 2.0](LICENSE). See [NOTICE](NOTICE) for third-party attributions.
