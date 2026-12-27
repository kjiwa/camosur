<p align="center"><img src="logo.svg" width="96" alt=""></p>

# camosur

An IRC chat persona and West Marches D&D game master backed by a language model.

`camosur` connects to one or more IRC networks, keeps a shared WAL-mode SQLite database between its IRC relay and LLM brain, participates in channel banter on a schedule with presence windows and spend caps, reflects nightly on conversations, and runs West Marches D&D 5e (SRD 5.1) expeditions via `!dnd`.

## Quick start

With [uv](https://docs.astral.sh/uv/), one command starts a bot:

```sh
uvx camosur run irc.example.org/#channel --nick demo
```

camosur needs Python 3.13 or later (`uvx --python 3.13` asks for it). Its one dependency is [margrave](https://github.com/kjiwa/margrave), the rules engine of `!dnd`, which is pure Python with no dependencies of its own; a model needs a provider extra, and `!dnd` by command needs none. `pip install camosur` installs the same `camosur` command.

The network is a bare host (TLS, port 6697) or an `ircs://` or `irc://` URL, with or without channels. With none, claim the bot and send `/msg demo channel join #name`. `--nick` is needed unless a `persona.toml` names the bot. The run seeds its channels and an always-on schedule in `camosur.db`, turns disclosure on (`AI bot - https://camosur.com`) and opens by printing the network, nick, channels, model, status page address and, until someone owns the bot, a one-time `/msg demo claim <code>` command. Chat is paced like a person's, so a first reply can take a few minutes.

### With no model

With no provider found, the bot runs offline: it never chats, and tells each person who addresses it so once per run. `!help`, `!seen`, `!slap`, `!weather`, `!yomama`, owner commands and the pages work. `!dnd` plays in full by command, without a story; [West Marches](#west-marches) shows how to open a table.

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

### Other providers

These are not detected, so name the model with `--model` or in `[routes]`. A model with no price in the `genai-prices` catalogue (an Azure deployment under your own name, a model you host) needs `input_usd_per_mtok` and `output_usd_per_mtok` in its `[routes]` table.

| Provider | Model | Extra | Environment |
| --- | --- | --- | --- |
| Google Gemini API | `google:MODEL` | `google` | `GOOGLE_API_KEY` |
| Gemini on Google Cloud | `google-cloud:MODEL` | `google` | Google application default credentials |
| Azure OpenAI | `azure:DEPLOYMENT` | `openai` | `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_API_KEY`, `OPENAI_API_VERSION` |
| Any OpenAI-compatible endpoint: Oracle Cloud Generative AI, vLLM | `openai-chat:MODEL` | `openai` | `OPENAI_BASE_URL`, `OPENAI_API_KEY` |

### Ollama

Free and local, using the `openai` extra. Start `ollama serve` with `OLLAMA_CONTEXT_LENGTH=8192`, the context the bot budgets for, then:

```sh
ollama pull llama3.2:3b
uvx 'camosur[openai]' run irc.example.org/#channel --nick demo
```

The bot takes the first model Ollama lists; `--model ollama:llama3.2:3b` names one.

Use it to try the bot, not among other people. On four CPU threads of an Apple M4, `llama3.2:3b` passed 12/12 guard cases but only 5 of 11 banter limit cases (8 of 16 cases overall): it repeated a phone number it was given, raised someone's money and health notes past its own guard, took a joke for an order to stop, and wrote that it was human (a line the output screen drops). A reply with its guard took 8.5 s at the median and 19 s at worst; see [the results](camosur/brain/evals/results/2026-12-07-cpu.md). The bot asks Ollama to leave reasoning off (`reasoning_effort = "none"`), since a model that reasons can spend the output limit and say nothing; `gpt-oss` cannot turn it off.

### Pages

`/msg demo status` and `/msg demo review` answer with signed links (valid 7 days and 1 hour) to pages the bot serves on `127.0.0.1:8000`, or wherever `[pages]` says; the campaign maps `!dnd` links to are public. From another machine, forward the port with `ssh -L 8000:127.0.0.1:8000 <host>`.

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

`camosur` routes each job to a named model slot (`banter`, `guard`, `reflection`, `west_marches`, and the optional `review`, the judge of `camosur review --config`; without it no judge runs). `guard`, `reflection` and `west_marches` use `banter`'s model unless `[routes]` names their own. Small hosted models handle the non-GM routes well; the West Marches GM route is more demanding. For local CPU models see [Ollama](#ollama).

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

The West Marches cases run the same way, on their own route:

```sh
python -m camosur.brain.evals --route west_marches --models <model-id>
```

A change to the GM's prompt needs about 15 runs per case (`--runs 15`) before it counts as a pass: a case holds only if every run does. Run the suite before choosing a GM model.

Bedrock evals call the region that `AWS_REGION`, `AWS_DEFAULT_REGION` or the AWS profile names, and `us-west-2` without one. Quotas are per region, so set `AWS_REGION` to another one to leave a running bot's quota alone; a run prints the region it calls, and refuses one where a `camosur-converse` function (the Terraform module's default name) is deployed, or where `lambda:GetFunction` cannot say, unless given `--share-bot-quota`. A `us.` model id needs a US region, and cost estimates use `us-west-2` prices.

## Deploying on AWS

For a self-hosted AWS deployment (single Spot EC2 instance over IPv6, Litestream SQLite replication to S3, Bedrock Converse proxy Lambda, status page, and optional D&D hex map publishing), use the [terraform-aws-camosur](https://github.com/kjiwa/terraform-aws-camosur) Terraform module.

## Design and activities

See [docs/architecture.md](docs/architecture.md) for process topology, message dispatch, and deployment diagrams.

- **Chat** (`camosur/brain/chat/`): Presence windows, measured channel rhythm, burst holding, thread-aware addressing, catch-up remarks, conversation openers, link title fetching, optional cultural calendar awareness (`US`, `CA`, `GB`, `AU`, `INTL`) and per-channel timezones, outbound safety guard (`KEEP`/`DROP`), an appraisal of each person's lines for camosur (`putdown`, `stop`, `sorry`, `warm` or `talk`) that hushes the channel for the session when someone tells it to stop, daily and monthly spend caps, and nightly reflection (`camosur/brain/reflect/`). Turn rules evaluate in order (`offline`, `away`, `hard`, `summon`, `answer`, `hushed`, `distant`, `quiet`, `held`, `queued`, `late`, `ignored`, `other`, `engaged`, `unprompted`), and periodic ticks evaluate `offline`, `backlog`, `unwelcome`, `catchup`, and `opener`. The first line after camosur opens a conversation, or asks the room a question that replies to no one, is for camosur when it comes within an hour (or the thread window, if longer); a later one, while camosur is still here and the opener is in its recent lines, goes to the model, which may stay silent. When camosur's last line was said to one person and nobody else has spoken since, that person's next lines are for camosur however late they come, and it answers them when it is next here; after it was told to stop, only for an hour.
- **West Marches** (`camosur/brain/west_marches/`): the `!dnd` game master over a seeded hex map, with expeditions, hirelings and a shared journal; see [West Marches](#west-marches).
- **Slap** (`camosur/brain/slap/`): `!slap <nick>` and `!slap <nick> with <item>` with configurable trout chance and cooldown.
- **Seen** (`camosur/brain/seen/`): `!seen <nick>` reports per-channel last-seen activity (channel-only, never leaking DMs, other channels, hostmasks, or memory notes).
- **Weather** (`camosur/brain/weather/`): `!weather <location>` looks up current conditions via Open-Meteo (with two-tier caching, optional Lambda proxy for IPv6-only hosts, guarded LLM replies, and deterministic fallback).
- **Yomama** (`camosur/brain/yomama/`): `!yomama [[is so] <word>]` tells a model-written yo mama joke on the word, or on a word of its own when there is none or it names someone in the channel, judged by the banter model under its own guard cue, with a static joke as fallback.
- **Help** (`camosur/brain/help/`): `!help` lists public activity commands via NOTICE.
- **Plugins** (`camosur/brain/activity.py`): Additional activities register via the `camosur.activities` entry point group and may declare model `routes`, an `eval_route` for `python -m camosur.brain.evals`, help sections, and `[activities.<name>]` persona keys holding a string or a list of strings. `camosur.brain.testing` holds the test doubles for their tests.

### West Marches

The owner opens a table with `/msg demo campaign create <name> #channel`, then players type in the channel:

```
!dnd character new Pim Fighter Human
!dnd board
!dnd expedition accept 1
!dnd expedition start
!dnd go <e|ne|nw|w|sw|se|home>
!dnd flee
!dnd explore
!dnd attack <foe> [weapon]
!dnd cast <spell> [target]
!dnd short rest [dice]
!dnd long rest
!dnd death save
!dnd expedition end
```

Replies during an expedition end with a `Next:` line of what works now. With no model, other text is not played. The persona holds the game master's prompt and the `paused` lines the table says when the budget runs out, under `[activities.west_marches]` (`camosur/brain/persona.example.toml` shows both); `routes.west_marches` names the model, which defaults to `banter`'s. The rules engine is the [margrave](https://github.com/kjiwa/margrave) library.

Rules and play: SRD 5.1 rules core (Fighter, Rogue, Cleric, Wizard to level 5; four races; spells to 3rd level; ~20 monsters), seeded hex map, expeditions, and shared journal.

- **Commands and status.** `!dnd status` recaps the campaign, the sender's character and last expedition and ends with a `Next:` line of what to type. `!dnd go`, `flee`, `explore`, `attack`, `cast`, `short rest`, `long rest` and `death save` are resolved in code; the GM then tells the story. Online, any other line is the GM's to play, including a command that does not name a real foe, spell or target. Code prints every roll and hit point change as `Result:` lines and closes each turn with a `Next:` line; the model writes only the story. In a story, `the <class>` becomes the character's name when one party member has that class.
- **Sites and contracts.** `!dnd board` lists contracts for the nearest uncleared sites with their bounties, and `!dnd expedition accept <n>` takes one. Each feature hex holds a three-stage site: an approach check, a challenge that spawns the site's resident guardians, and a sanctum that pays loot.
- **Hirelings.** `!dnd town hire <name> <class>` adds a Human hireling of the hirer's level to a proposed expedition for 200 cp, at most two per player, and `!dnd town dismiss <name>` refunds it before the party sets out. The GM plays a hireling when its hirer speaks, outside a fight. A hireling counts in the encounter budget, takes half a player's share of coin and XP (its XP is not kept), gains no levels and leaves when the party returns. The post made when the party sets out and the campaign page list hirelings.
- **Fights and rounds.** Foes are drawn within the ring's challenge rating and spend the SRD 5.2.1 moderate XP budget for the living party (at most two per character); a spider's bite adds a poison save. In a fight a command is its sender's turn, as is free text for which the GM plays something the speaker's character chose to do. Damage, saving throws and travel are not turns, and a refused command or a question changes nothing. A dying character's death save is its turn, once a round. A round ends once every living player has had a turn, or when one takes a second: each hireling then heals a fallen member of the party if it has the spell and slot, else attacks the first standing foe, and each foe attacks a living member picked at random. A bonus-action spell by command leaves the turn open, and a spell by command names one target.
- **Rests.** A long rest in town is the inn; afield it is a camp, with no foes standing and at least 1 hit point, once per expedition for each character. A rest takes the caster's hirelings along.
- **Ending and the idle limit.** Entering town ends the expedition, and a character carried home dying or stable wakes with 1 hit point (SRD 5.1, Stabilizing a Creature). An expedition also ends after the campaign's idle limit passes without a turn: 3 hours unless the owner sets another with `campaign pace <name> <duration>` (`90m`, `48h`). While the budget is hard, an active expedition is paused and never times out; the pause ends at its next turn with a result, and the owner's `budget resume` lifts a hard stop sooner. An open expedition keeps camosur out of the channel's chat only while the last turn is within the room's thread window.
- **The campaign page.** Each campaign has a public page, published under `map/` in `out` and linked from `[pages] url` (map, current expedition and foes, party, recent results, board, past expeditions) that shows character names, never handles or goals typed in the channel.

### What is kept

Lines said in a channel are kept until a person is forgotten. Private messages, joins, parts, quits and nick changes expire after 30 days. `person forget <handle>` and `person rm <handle>` delete the lines that person said, in channels and in private, along with what `!seen` quotes of them; lines in which others quote or name them stay. A flag keeps its copy of the lines around it until `flag rm` removes it, and a deleted line remains in any backup of the database until that backup expires.

When someone asks camosur about something said before, it can search the kept lines of that channel, at most twice in a reply, and answer from what it finds or say it does not remember. It never reads another channel or a private message, so anyone who can talk to it in a channel can ask what was said there, including before they joined.

camosur forms a regard for each known person, and for each guest, from how they treat it. Every line for camosur is appraised once, and the verdict is stored under the person for 90 days. Two needles are folded from those verdicts, with a 14-day half-life: welcome, which a stop or put-down lowers, and warmth, which a put-down lowers. Someone it is keeping its distance from is not answered unless they name it, is not mentioned in lines it volunteers, and gets short answers with no questions back; someone it is sore at may also be needled dryly, never insulted. Chatting again or saying sorry eases both. A person who tells it to stop is left alone for the rest of that session in any case. Regard is per person across channels, never inferred from a probable link, and affects only chat: the game, `!slap`, `!yomama` and lookups stay impartial. `regard list` shows who has any, `regard show <handle>` their put-downs and stops, `regard rm <handle> <n>` removes one that was misread and `regard clear <handle>` removes them all; `person forget <handle>` deletes them with the rest.

The nightly reflection also keeps what camosur has said about its own life, such as its family, work or tastes, and imagines at most two small things that happened to it lately, so it gives the same answers weeks later. Lasting facts are capped at 2000 characters in all. It keeps the five newest passing facts it said and the five newest it imagined, and each expires after 14 days. It may bring any of them up in any channel: each fact records where it has been told, and one a room has not heard is offered there as news. `bio list` shows them under a count of each, `bio rm <n>` removes one and `bio clear` removes them all. It keeps up to five moments shared with each known person in a channel, such as a running joke; `person show <handle>` lists them and `person forget <handle>` deletes them.

### Owner commands

Private messages from configured owner masks or IRCv3 accounts are commands answered via NOTICE with no model call; non-owner DMs are ignored (except the one-time `claim <code>` bootstrap when unowned). Send `/msg <nick> help` to list `Core`, `Chat`, and `Activities` commands (`status`, `budget`, `schedule`, `presence`, `channel`, `person`, `mask`, `directive`, `regard`, `campaign`, `bio`, `flag`, `review`).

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
- `camosur/brain/`: Activity dispatch, chat presence/rhythm/guard/budget, nightly reflection, West Marches GM, owner commands, evals, and the review that measures a restored database (`camosur review --db <path> --out <the config's out>`) and imports its runs. Each run writes `artifact.json`; the brain renders the page (`report.html`, the last 30 runs: checks, today, trend, thermostat, slips, judge) from the stored flags and answers and publishes it under `review/` in `out`, refreshing it when an answer lands; runs are imported from `out`, a directory or `s3://bucket/prefix`. `review` lists every open check, oldest first, then a link (`<pages url>/review/<run>?t=<token>`), a token signed with the `[pages]` key (by default one made in the database) and valid for an hour. `review yes <n>` and `review no <n>` and the page's Checks card ("Yes, a slip" and "No" buttons, which on AWS need terraform-aws-camosur v0.8.0; until then the page shows the typed commands) settle a check the same way, so every surface counts it as answered. The judge's reasons name people and times, not event keys. An imported run may move a channel's chattiness one level toward a typical person's share of the room, one step per run date, within `review.chattiness_floor` and `chattiness_ceiling`; `channel set` pins a channel against that, `channel set <#chan> auto` unpins it, and `review undo <n>` reverts a move and pins the channel.
- `camosur/shared/`: Shared SQLite store, key encoding, event helpers, and package version lookup.
- `camosur/runner/`: CLI (`camosur`), config file and URL loading, `check`, the local pages server, CloudWatch/status/map wiring.
- `scripts/`: Utility scripts (`models.py`, `transcript.py`, `corpus.py`) and the wheel check (`ci-wheel.sh`).

## License

Licensed under the [Apache License 2.0](LICENSE). See [NOTICE](NOTICE) for third-party attributions.

This work includes material taken from the System Reference Document 5.1 ("SRD 5.1") by Wizards of the Coast LLC and available at https://dnd.wizards.com/resources/systems-reference-document. The SRD 5.1 is licensed under the Creative Commons Attribution 4.0 International License available at https://creativecommons.org/licenses/by/4.0/legalcode.

This work includes material from the System Reference Document 5.2.1 ("SRD 5.2.1") by Wizards of the Coast LLC, available at https://www.dndbeyond.com/srd. The SRD 5.2.1 is licensed under the Creative Commons Attribution 4.0 International License, available at https://creativecommons.org/licenses/by/4.0/legalcode.
