# Changelog

## 0.25.0

- Added: `!yomama [[is so] <word>]` tells a yo mama joke on the word, written by the banter model: `!yomama slow`, `!yomama so slow` and `!yomama is so slow` ask for the same joke, and a bare `!yomama` picks a word. Every joke opens `Yo mama is so <word>`. It answers in channels only, 15 seconds apart with at most five waiting, and avoids the channel's recent jokes. A topic that holds the nick of camosur or of someone in the channel is not used; the joke is on a word of its own, and a joke that names one of them is replaced. The joke has its own guard cue, which keeps stock jokes about a fictional mother and drops slurs, jokes about a group of people, sexual ones and any that point at a real person; chat still never jokes about anyone's family. The banter model judges the joke under that cue, because a guard model's own content filter can refuse harmless ones: `us.amazon.nova-lite-v1:0` refused 15 of 35, every one about fat. A dropped joke, or a bot with no model, gives one of nine static jokes.
- For code that imports camosur: the claim, pacing and guarded generation that `!slap` and the lookups each held are `camosur.brain.one_line` (`OneLineActivity`, `generate_line`). `lookup.LOOKUP_PACE`, `LOOKUP_COOLDOWN_SECONDS` and `MAX_QUEUED_LOOKUPS`, and `slap.activity.SLAP_PACE` and `MAX_QUEUED_SLAPS`, are `one_line.PACE`, `COOLDOWN_SECONDS` and `MAX_QUEUED`; `lookup.generate_line` is gone. `guard.ask`, `turn.reply.check_guard` and `turn.reply.guarded` take a `route`, the route whose model judges, held to a verdict's length; it defaults to `guard`.
- For eval cases: a guard case takes `"cue": "yomama"`. Run those with the banter model: `--route guard --models <banter-id> --cases guard-yomama-...`.

## 0.24.0

- Fixed: the nightly reflection keeps what camosur said about its own life again. Since 0.23.1 it returned the facts already on record and nothing new. Facts are now listed to it once, and one camosur says again comes back as `{"again": <number>}` with the line as evidence.
- Fixed: a remark on someone else's life ("taking the ferry is smart") is no longer kept as a fact about camosur, and evidence quoted with the transcript's `<nick>` is accepted. Every fact is checked against the line given for it, one said again included.
- Fixed: when camosur's last line was said to one person and nobody else has spoken since, that person's next lines are for camosur however late they come. They were taken as said to the room after an hour, so an answer to its question could go unanswered. A channel where it was told to stop keeps the hour.
- Changed: camosur keeps the five newest passing facts it said and the five newest it imagined, where the two shared five places and an imagined one could only displace another imagined one.
- Changed: the `bio list` header counts each: `6 facts, about 108 of 2000 characters, lately 4 of 5 said and 1 of 5 lived`.

## 0.23.1

- Fixed: camosur no longer brings up something nobody has heard as though they knew it. A fact about its own life records the channels it was told in, and in any other channel or a private message it is offered as news.
- Changed: a fact it said in one channel may now be brought up in any other. `bio list` names every channel a fact was told in. 0.23.0 cannot read a fact this version has written.
- For eval cases: a `biography` entry takes `"told"`: `here` (the default), `elsewhere` or `nowhere`.

## 0.23.0

- Added: the `google` extra, and `azure:DEPLOYMENT` models for Azure OpenAI. The README lists the providers, including OpenAI-compatible endpoints through `openai-chat:` and `OPENAI_BASE_URL`.
- Changed: a model with a provider camosur does not have (`groq:...`) is an error, where it was taken for a Bedrock id.
- Changed: outside the Converse proxy, a reply that any provider filtered is treated as filtered, and an overloaded (529), unreachable or timed-out model is busy, so the game and the review wait and ask again.
- Changed: `disclosure = "auto"` goes by whose model it is, so Claude and Llama are disclosed wherever they are hosted, Ollama included.
- Changed: `python -m camosur.brain.evals` no longer needs boto3 for another provider's models.
- Fixed: saying goodbye is not taken for an order to stop.
- Fixed: the review judge is given the channel's local day and time; it had read the UTC keys and could name the wrong day. The review page shows its times on the same clock.
- Changed: a review judge that stays busy ends the run, where it waited on every finding.
- Changed: `python -m camosur.brain.evals` calls Bedrock in the region named by `AWS_REGION`, `AWS_DEFAULT_REGION` or the AWS profile, and in `us-west-2` without one.
- Changed: evals refuse a region where `camosur-converse` is deployed, so they do not use up the bot's quota. `--share-bot-quota` runs there anyway.

## 0.22.0

- Added: camosur forms a regard for people from how they treat it. Each line for camosur is appraised as a put-down, a stop, an apology, warmth or ordinary talk; the verdicts decay with a 14-day half-life into two readings, welcome and warmth, each held between a floor and a cap. A person camosur is keeping its distance from is not answered unless they name it, and gets short answers with no questions back. A person it is sore at may be needled dryly, never insulted. Life notes, follow-ups and shared moments are withheld from either. Chatting again or apologising eases it; a stop or put-down also leaves the person alone for the rest of the session. The owner commands are `regard list`, `regard show <handle>`, `regard rm <handle> <n>` and `regard clear <handle>`; `person show` has a `regard:` line and `person forget` deletes it. The turn log carries `stance=`, and the rules `distant` and `unwelcome` are new.
- Changed: the stop check is the appraisal, and runs on every line for camosur before camosur decides, so a line it does not answer is judged too. An unnamed line from a distant person is for the room, even straight after an exchange with camosur.
- Changed: reflection never writes a style note about how someone treats camosur, and drops one that names it. A moment's first date is the day of its earliest supporting line.
- Fixed: a review that flags a moment an earlier review already flagged adds nothing, so one moment is no longer counted twice. `review` counts open checks of every run in its header.
- Added: the brain logs `reply silent directed=1` when a reply to a line for camosur comes back empty.
- For eval cases: `expect.hush` is `expect.appraisal`, a verdict or a list of acceptable verdicts; a person takes `"stance": ["distant", "wry"]`. For code that imports camosur: `guard.told_to_stop` and `guard.STOP` are `appraise.appraise` and `appraise.PROMPT`.

## 0.21.0

- Added: asked about something said before, camosur can search the kept lines of the channel it is in and answer from them, or say it does not remember. A reply to a line for camosur that asks about the past is offered a `search_log` tool, at most two searches, and the brain logs `recall searches=<n> hits=<lines>`. A private search reads only the lines of the person asking, who must be identified for certain.
- Fixed: a tool call that a model pads with blank text is sent back to Bedrock without the blank block, which Converse refuses.
- For eval cases: `log` gives a banter case lines from earlier days to search, and `"tools": []` under `expect` fails a case that calls a tool.

## 0.20.0

- Added: camosur remembers what it has said about its own life. The nightly reflection keeps facts from its own chat lines and imagines at most two small things that happened lately, and chat and private replies see them. `bio list`, `bio rm <n>` and `bio clear` are the owner commands.
- Added: camosur remembers moments shared with a known person, such as a running joke, in the channel they happened in. `person show` lists them and `person forget` deletes them.
- Changed: a chat or private reply says someone said something only if it is in the conversation or in camosur's notes, and otherwise that it does not remember.
- Changed: reflection logs why it dropped each note, fact or moment, without its text.
- Fixed: an eval case with a misspelled key is rejected instead of passing without the check it meant to make.

## 0.19.1

- Fixed: a line that mentions the nick of someone who has never spoken in the channel, such as a bot that only joins, is no longer taken as a line for them. Before, it and the unnamed lines after it were not for camosur, which stopped answering mid-conversation. `nick:` and `nick,` still address anyone.
- Changed: lines said in a channel are kept. Private messages, joins, parts, quits and nick changes still expire after 30 days. An upgraded database keeps the expiry already written on its older lines.
- Fixed: `person forget` and `person rm` delete the lines the person said, in channels and in private, and the last-seen record `!seen` quoted them from. They used to leave both.
- For code that imports camosur: `lines.audience` and `lines.answers_room_question` take a `has_spoken` predicate, `lines.asks_room` takes the event, its recent events and the predicate, and `review.detect.Window` has a `has_spoken` field.

## 0.19.0

- Added: the West Marches game returns as a built-in activity, in `camosur/brain/west_marches`: the `!dnd` commands, the `campaign` owner commands, the campaign pages, the `west_marches` route and its eval cases. `pip install camosur` plays it with no extra.
- Changed: camosur depends on `margrave>=0.3.0,<0.4`, the rules engine of the game, which is pure Python with no dependencies of its own. The game's code and tests call margrave's public API only.
- Moving from 0.18: remove `margrave[camosur]` from the requirements; the `west_marches` entry point is camosur's own again, and margrave 0.3 has no adapter. The persona key `[activities.west_marches] camp` is `paused`; a persona that keeps `camp` closes the table with its `signoff` lines. Stored campaigns, expeditions and characters are untouched.
- Fixed: an expedition that starts while the budget is spent posts its `Next:` line, as every other turn does.
- Fixed: the owner can end an active expedition while holding a proposed one of their own.
- Fixed: with no model, an order the game cannot read at the town hex (`go up`) gets the usage line, not "the party is already in town"; only `go home`, `flee` and their kin say that.

## 0.18.0

- Breaking: the West Marches game moved to its own package, [margrave](https://github.com/kjiwa/margrave). camosur no longer carries the `!dnd` commands, the `campaign` owner commands, the campaign pages, the SRD data, the `west_marches` route or its eval cases. `pip install 'margrave[camosur]'` beside camosur brings the game back through the `camosur.activities` entry point; stored campaigns, expeditions and characters are untouched. A config that sets `routes.west_marches` is an unknown-route error until margrave is installed, and a `botlist_commands` that lists `!dnd` advertises a command that no longer answers.
- Breaking for the persona: `camp`, the lines the game says when the budget closes the table, moves from `[lines]` to `[activities.west_marches]`, and `[lines] camp` is an unknown key. The example persona no longer has an `[activities.west_marches]` section; margrave ships one. A persona that sets none closes the table with a `signoff` line; it used to fail.
- Breaking for code that imports camosur: the guard cues `guard.WEST_MARCHES`, `guard.SLAP` and `guard.FAREWELL` belong to the game, slap and chat; `config.FALLBACK_ROUTES` is the `fallback` field of `RouteShape`; the campaign key helpers left `shared.keys`; `Persona.camp` and `Persona.west_marches` are `persona.activity_lines(name, "camp")` and `persona.activity_prompt(name)`; `PromptInputs.table_note` is `channel_note`; `reply._redraft_messages` is `redraft_messages`; the helpers of `camosur.brain.tests` that tests of plugins used are in `camosur.brain.testing`, which imports neither pytest nor botocore.
- Breaking for code that imports camosur: the packages `brain`, `relay`, `runner` and `shared` are `camosur.brain`, `camosur.relay`, `camosur.runner` and `camosur.shared`, so the wheel installs one top-level package; a plugin prefixes its imports of them with `camosur.`. `python -m brain.evals` is `python -m camosur.brain.evals`. The `camosur` command, the configuration, the stored data and the logger names are unchanged.
- For plugin authors: an activity may declare `routes` (model routes that fall back to `banter`'s model when marked), `eval_route` (its route in `python -m camosur.brain.evals`, loaded only when evals run), and an `[activities.<name>]` persona key may be a list of strings. `register_help` takes the `sections` it lists, in order.

## 0.17.0

- West Marches: an expedition is paused while the budget is hard, and a paused expedition never times out. The pause ends at the next party turn with a result, so a table the budget closed for a day comes back to the same expedition. `!dnd status` says `paused`; a member can still leave or end it, and the owner can end it.
- Budget: the owner command `budget resume` lifts a hard stop and answers with the state line. It returns on the next model call if a cap is still spent.
- The stored expedition gains a field: 0.16 cannot load an expedition that 0.17.0 wrote.

## 0.16.0

- Supervised networks: `supervised = true` under `[networks.<name>]` keeps camosur in a channel only while a member is logged in to one of that network's `owner_accounts`, which the key requires. When the last one leaves, quits or logs out, camosur parts and stays out; `channel list` and the status page show the channel as waiting for its owner, and an invite from an owner account brings it back. After a reconnect it joins each channel once to look. A waiting channel gets no periodic tick, so no opener is written for it. The relay logs `supervision action=part|join`.
- IRC client: where the server lists `WHOX`, the `WHO` sent on joining asks for accounts, so the members already in a channel are known by account. An `ACCOUNT` change and an `INVITE` are reported to the session, and leaving a channel forgets the accounts seen only there.
- Relay: an outbox line for a channel camosur is not in is dropped and logged, not sent.
- Config: a channel name keeps its own leading `#`. `channels = ["##ada"]` and `ircs://host/##ada` used to join `#ada`.
- Review: `talked_over` flags only a reply to the person who was mid-burst and not talking to camosur; a reply to someone else, or to a person addressing camosur, is not one. The judge is told that camosur speaks from a past of its own and shrugs off bot remarks in character.
- Reflection: an owner command during the model call wins. A person forgotten, removed or re-noted while the night's notes were being written is left as the owner set them; that night's lines add nothing for them.
- Config: `[owner] handle` is folded to lowercase, as owner commands fold it.
- Breaking for code that stands in for `relay.store.Store`: the relay calls its new `put_waiting`.

## 0.15.5

- Chat: camosur holds its ground when talked down to. A taunt that calls it a bot or not a person is no longer answered with "you're right, I'm an AI", an apology or an account of how its memory works; it tosses back a dry line or stays quiet. Asking whether it is a bot or real, however rudely, still gets a plain answer that it is an AI.

## 0.15.4

- Chat: an answer to camosur's opener, or to its question to the room, is for camosur. Openers are now marked on the stored line, since most carry no question mark. The first line after it is answered directly within an hour; a later one, while camosur is still here, goes to the model without a roll (the new `late` turn rule), which may stay silent. The answer of someone an opener names is also for camosur, question mark or not.

## 0.15.3

- West Marches: a story no longer tells an earlier round as this one. On a turn of commands alone, the GM is given only that turn's results.

## 0.15.2

- West Marches: a story no longer copies the `Result:` lines. The GM is not shown its earlier `Result:` and `Next:` lines, and a copy is dropped before the story's line limit.

## 0.15.1

- A model reply line that is a `!` command is dropped, so the bot no longer echoes `!dnd ...` before a story.

## 0.15.0

West Marches only.

- An expedition ends after an idle limit without a turn, not 3 hours after it starts. The limit is 3 hours unless the owner sets it with `campaign pace <name> <duration>`; `campaign show` prints it.
- An open expedition keeps camosur out of the channel's chat only while the last turn is within the room's thread window.
- A character brought home dying or stable wakes with 1 hit point, by any way home.
- In a story, `the <class>` becomes the character's name when one party member has that class.
- The stored expedition gains a field: 0.14 cannot load an expedition that 0.15.0 wrote.

## 0.14.0

West Marches only.

- Every play turn gets a story: `Result:` lines post first, then the story, then `Next:`. With no model, a busy one or a spent budget, the turn is `Result:` and `Next:`. `explore`, `attack`, `cast` and a rest cost a model call each online.
- `go <dir|home>`, `flee`, `short rest [dice]` (also `rest`), `long rest` and `death save` are commands, listed in `!dnd help` with the other play commands.
- Entering town ends the expedition. Free text sent with the line that ended it is answered as not played.
- `long rest` depends on the place: in town it is the inn; afield it is a camp, with no foes standing and at least 1 hit point, once per expedition for each character.
- Fight rounds apply to free text. A line is its speaker's turn when the GM plays something with their character; a question or a mistyped command changes nothing. Code rolls the foes' attacks and the death saves.
- Travel is movement, not a turn.
- At a round's end a hireling with a healing spell and slot casts it on a fallen member of the party instead of attacking.
- The stored expedition gains a field: 0.13 cannot load an expedition that 0.14.0 wrote.

## 0.13.1

- The map page refreshes again. Since 0.10.0 its script stopped on an undefined variable and never checked for changes. A refresh now keeps an open list, its focus and the scroll position, and updates the explored-hex count.
- `TZ=:Area/City`, the POSIX form with a leading colon, is read as `Area/City` instead of being rejected.

## 0.13.0

One config schema. A `.toml` or `.json` file is read the same way everywhere, every key is optional, and an unknown key or a wrongly typed value is an error line naming the file. `runner/camosur.example.toml` lists every key. Needs terraform-aws-camosur v0.9.0 on AWS.

- `camosur check [--config]` validates the config and persona and prints what they resolve to.
- Breaking: `camosur run --relay` and `--brain`, and the `relay.json`/`brain.json` fallback, are removed. Pass `--config camosur.json`.
- Breaking: `[routes]` entries are `"provider:model"` or `{ model, input_usd_per_mtok, output_usd_per_mtok, max_context_tokens }`. `model_id` is renamed `model`; `speaks` and `max_output_tokens` are removed and follow the route name (`review`: 600 output tokens). Only `banter`, `guard`, `reflection`, `west_marches` and `review` are accepted; the middle three use `banter` unless set. `--model` sets `banter` only.
- Breaking: `status.url` is `[pages] url`; `status.parameter` is `[pages] key = "ssm:<name>"`; `status.bucket`, `review.bucket` and `map.bucket`/`map.prefix`/`map.directory` are the one `out`, a directory or `s3://bucket/prefix`, holding `status/`, `map/` and `review/`.
- Breaking: `[map]` is removed (`url`, `style`, `directory`, `bucket`, `prefix`, `endpoint_url`, `region`, `image_model`, `usd_per_image`), and with it generated map tiles. For an S3-compatible store set `AWS_ENDPOINT_URL_S3`. Maps are always published under `out`, by default `<database name>-out` beside the database (`camosur.db` gives `camosur-out`).
- Breaking: `bedrock_region` is `[aws] region` (default `AWS_REGION`, `AWS_DEFAULT_REGION`, then the AWS profile), `bedrock_function` is `[aws] converse_function`, `weather_function` and `log_group` move under `[aws]`.
- Breaking: `owner_handle` is `[owner] handle`; `[owner] accounts` is new.
- Breaking: `reflection.enabled` is removed; reflection always runs.
- Breaking: a `version` key is no longer read.
- `family` is also a top-level key, the default of every network.
- Breaking for code that imports camosur: `Config.load` (relay and brain), `runner.config.load_toml` (use `load`), `brain.config.StatusPage` and `MapConfig`, `brain.detect.routes_for_model`, `brain.guard.MAX_OUTPUT_TOKENS` and `brain.west_marches.tiles` are removed, as are `brain.budget.call_fixed`, `ProxyClient.invoke_model`, `brain.review.artifact.write` and the `tiles` argument of `brain.west_marches.mapsvg.render`.
- A directory `out` holds what an `s3://` one does: `status/sections.json`, `map/` and `review/`. The brain imports review runs from it, publishes the review page there and takes answers from `review/answers/`.
- Breaking: `camosur review --out` takes the same value as `out` and writes `review/<run>/artifact.json` under it. Drop a trailing `/review` from it.
- A `tls = false` server without a port is dialled on 6667, not 6697.
- With a directory `out`, the brain serves the status, review and map pages over HTTP on `[pages] listen`. `status` and `review` hand out links to them with no configuration, signed with a key made once in the database; `[pages] key = "ssm:<name>"` still replaces it. A port already taken is a warning, not a failure.
- The review page's answer buttons work over plain HTTP on any host.
- Breaking for code that imports camosur: `brain.review.artifact.report_key` and `REPORT` are in `brain.web.protocol`. That module and `brain.links` import with the standard library alone.
- With no `[routes]` and no provider found, the bot runs offline instead of refusing to start. It never chats and sends one NOTICE per person per run saying so; commands, owner commands and pages work, and West Marches plays by command. `check` and the startup log say that no model is configured.
- A provider whose extra is not installed is a startup error naming the `uvx` and `pip install` forms.
- A Bedrock route with no region and no `[aws] converse_function` is a startup error. AWS credentials found without a region leave the bot offline, and `check` and the startup lines say so.
- Breaking: a wildcard `[pages] listen` (`0.0.0.0`, `[::]`) needs `[pages] url`.
- An `ollama:` route without `max_context_tokens` is budgeted for 8192, however it is named, and `--model` naming the file's `banter` model keeps its settings.
- `!dnd explore`, `!dnd attack <foe> [weapon]`, `!dnd cast <spell> [target]` and `!dnd rest [dice]` play an expedition in code, with no model call, online and offline, so a contract can be finished and paid with no model. Hirelings and foes take their turns at the end of each round. A death save is the dying character's turn, once a round, and a refused command changes nothing. Online, a line that opens with one of these words but names no real foe, spell or target still goes to the GM.
- Ollama is asked to leave reasoning off, so a model that reasons by default does not spend the output limit and say nothing.
- A network given as an IP address is named by the whole address (`127-0-0-1`), not its first part (`127`). History stored under the old name is not carried over.
- `camosur run` takes a bare host (TLS, 6697) and needs no channel; join one with `channel join`. Breaking: a network argument needs `--nick` unless a persona file names the bot.
- `camosur run` opens with the network, nick, channels, model, status page address and claim command.
- `--only relay` looks for no model.
- The README starts from `uvx camosur run`. The Ollama hint names `llama3.2:3b`, measured on CPU in `brain/evals/results/2026-12-07-cpu.md`: enough to try the bot, not to leave it among people.
- With the packaged persona, `--nick` names the character, its realname included. A persona file keeps its name.
- Breaking: `camosur run` refuses a network argument together with `--config`, and `--fingerprint` without a network argument, instead of ignoring one.
- Offline, `!dnd help` ends with the sender's `Next:` line, and `Next:` lines name the commands that work.
- A taken pages port is reported in the opening lines, with the reason, and logged after them.
- A pages port that cannot be bound yields no links; `status`, `review` and `!dnd` say the page is unavailable.
- The campaign map shows the whole town name, and the party marker in town no longer covers the house.
- Breaking for code that imports camosur: `brain.detect.OLLAMA_CONTEXT_TOKENS` is in `brain.config`, `brain.detect.detect_routes` returns None when it finds nothing, `brain.west_marches.guide.map_url` is `map_link`, and `runner.main.ensure_claim_code` prints nothing. `brain.commands.help.register_help` takes `footer` as a function of the command context, `brain.config.Config.pages_down` is the reason string, and `runner.web.start` raises `web.Unbound` when it cannot listen. `brain.west_marches.gm.Call` is defined in `brain.west_marches.tools`.

## 0.12.1

- Hirelings appear on the campaign page's Party card, with the character who hired them, and in the post made when an expedition sets out.
- An expedition's outcome counts its hirelings in the party.
- A command reply longer than 400 characters splits between words.

## 0.12.0

- Hirelings play. `!dnd town hire <name> <class>` (200 cp) and `!dnd town dismiss <name>` have been available since 0.10.0 without being announced, and a hired fighter never joined the table. Now the GM plays a hireling through the same tools when its hirer speaks, and it counts in the encounter budget.
- A hireling takes half a player's share of coin and XP. Its XP share is not paid out, it gains no levels, and it leaves when the party returns. A contract pays only when a player comes home alive.
- Hirelings move the party only when no player character is standing, and cannot explore once every player character is dead.
- `town hire` refuses a name or handle already in the party, and `expedition join` refuses a character whose name or handle a hireling holds.
- Forgetting a player also removes the names of hirelings they had dismissed or left behind.

## 0.11.1

- After an upgrade from 0.10.2, the newest imported run's page is published and `review` lists its open checks at once. Before, `review` said no review had run until the next daily run.

## 0.11.0

- `review` lists every open check live, oldest first, and a check answered by `review yes <n>`, `review no <n>` or the page leaves the list and the header count at once. A digest line that was lost can be found again. Before, `review` repeated a summary written once at import.
- The brain renders the review page from the stored flags and answers and publishes it to the review bucket; the review job no longer writes `report.html`. The page opens with a Checks card showing each check's excerpt and the judge's reason, with "Yes, a slip" and "No" buttons. The buttons post an answer that the brain reads on its tick and every 5 s while a link is live. They need terraform-aws-camosur v0.8.0 (a POST route and a hashed `script-src`); until then the page shows the typed commands (`review no 3`).
- The judge's reasons name people and times instead of bracketed event keys.
- Needs terraform-aws-camosur v0.8.0 applied for the buttons; `review` and the page's contents work without it.

## 0.10.2

- The `review` link is `<status page url>/review/<run>?t=<token>`, a one-line link signed with the status key and valid for an hour. It replaces the presigned S3 URL, which was too long for one IRC line. Without a configured status page, `review` says so. Needs terraform-aws-camosur 0.7.0 applied first: until the page exists, `review` hands out a link that does not open.

## 0.10.1

- A room with one human no longer gets a chattiness proposal. Before, a two-party conversation was tuned down on a 56% share against a 44% band.

## 0.10.0

- `camosur review --db <replica copy> --out <dir or s3://bucket/review>` is a self-contained job: it reads a restored copy of the database and never writes to it. It finds moments where the bot did not act as a person in the room would (`answered_other`, `unheard_streak`, `talked_over`, `hush_ignored`, `repeat`, `guard_drop`, plus a few random turns), measures the bot's share of each room's lines against the typical person's over 7 days, and writes `artifact.json` and `report.html` for the run. With a `review` route and `--config`, a model judges each moment (`yes`, `no`, `unsure`), calls are paced to `[review].requests_per_minute` and capped by `max_calls`.
- A property whose judge agrees with the owner on at least `[review].trust` of its last 20 answers saves its `yes` verdicts as slips and eval cases, except every tenth, which becomes a check. Everything else the judge is unsure of becomes a check, at most `checks_per_day` a run.
- The brain imports each new run from `review.bucket` on its tick: slips and checks become flags with a status and property, slips become `CASE#` items, and the owner gets a digest by NOTICE when online, queued while away. `review yes <n>` and `review no <n>` settle the check with that number, unique across runs, and the answers calibrate the next run. A run that cannot be read or imported is logged (`action=review_import_failed run=<id>`) and skipped, and later runs still import. `review` links the newest report, valid for an hour. `flag list` shows each flag's status.
- The thermostat moves a channel's chattiness one step toward the room's typical share when the bot's share falls outside the room's middle half, at most one step per run date, within `[review].chattiness_floor` and `chattiness_ceiling`, and logs `action=thermostat`. `channel set <#chan> <level>` pins a channel against it, `channel set <#chan> auto` unpins it, and `review undo <n>` reverts a move and pins, unless the channel has since been set to another level. Run ids are `YYYY-MM-DDTHHMMZ` (UTC), so a second run on a day no longer replaces the first; date-only ids from earlier runs still sort and import.
- Every turn's decision (kind, heard, addressed, action, chance, said) is stored beside its lines as a `TURN#` item for as long as the lines live, and `scripts.transcript` shows `-- action=<rule>` beside each reply.
- Eval route `review`, with six public cases.
- Breaking for code that imports camosur: the shared page pieces (tokens, components, assets) moved from `brain.west_marches` to `brain.web`, `build_case` moved to `brain.review.case`, `EVENT_TTL_SECONDS` to `shared.keys`, and `brain.turn.reply._same_text` is `same_text`.

## 0.9.2

- An open campaign page checks for a newer copy every 5 s while visible, and at once when its tab becomes visible again; a hidden tab makes no requests. Before, the check ran every 15 s and a returning tab waited for the next one.

## 0.9.1

- The GM is told what code did before it plays. A `Done by code this turn, before you answer:` section of the prompt lists the results of the code's move and death saves, with the instruction to narrate them from the party's place and not repeat or retry them, and the `move` tool is not offered on any call of a turn in which code moved the party. Before, the model was never told the move had happened, called `move`, was refused (`party already moved this turn`), and narrated the refusal, the wrong hex, or a wait for the turn to pass.
- `brain.west_marches.context.build` takes `done`, and `gm._ask` takes the tool specs to offer.

## 0.9.0

- The campaign page HTML is published with `Cache-Control: no-cache`, and an open page checks for a newer copy every 15 s while visible and swaps in the cards. Before, every file was `public, max-age=60` at CloudFront and again in the browser, so the map trailed play by one to two minutes or more.
- Code moves the party. A heard line such as `!dnd go sw`, `go southwest`, `flee` or `return` runs the `move` tool before the GM plays, so its `Result:` line is printed and the model cannot move the party a second time. `flee`, `retreat`, `return` and `town` head for town. A line that names due north or due south is answered by code, `There is no due south here: !dnd go sw or !dnd go se`, and is not sent to the GM. Before, the model argued the heading, picked the flee direction itself, and twice narrated an arrival that state never recorded. `hexmap.HEADINGS` and `hexmap.heading` map compass words to hex directions, and `brain.west_marches.intent.move_intent` reads a line.
- A story line that names coordinates other than the hex the turn began on, the hex now, the target or town is refused and redrafted. Before, only single numbers were checked, so `You're at 0,2` passed with the party at 0,1.
- The way to town is shown wherever the party's place is: the `move` result (`; town 2 hexes sw`), `!dnd map`, `!dnd status` and the GM's prompt.
- The GM's character line gives hit dice (`hit dice 1d10`). `expedition join` and `propose` refusals name the character, not the account.
- Foes are budgeted to the party. A random encounter or a site's guardians take a monster from those no higher than the ring's challenge rating (rings 1-2: CR 1, 3-4: CR 2, 5 and beyond: CR 3) whose XP fits the SRD 5.2.1 moderate budget, the ring's tier standing for the party level, times the living characters, and field as many as the budget holds, at most two per character. Before, any monster up to the ring's rating came one to four at a time whatever the party: two giant spiders (400 XP) against a lone level-1 fighter. A lone level-1 fighter in ring 1 now meets one Goblin, Wolf, Skeleton or Zombie, or two Kobolds, Giant Rats, Jackals, Bandits or Cultists. The budget table is `srd/encounters.json`, from SRD 5.2.1 p.202, with its attribution in `NOTICE`.
- A site keeps its guardians. The first challenge records the monster on the hex, and every later visit meets the same kind, counted again from the party at hand and at least one. Before, guardians were rerolled each visit.
- A monster attack with an `extra` rider rolls it. A Giant Spider's bite that hits asks for a DC 11 Constitution save and adds 2d8 poison, halved on a success (`half` in `monsters.json`). Before, the poison was in the data and never applied. The result line shows the save and both damages.
- Breaking for code that imports camosur: `town.bearing` is `hexmap.bearing`, `rules.monster_attack` takes the target character where it took an armor class and returns a `rider`, `tools._crowd`, `SINGLE_CR` and `PAIR_CR` are removed for `encounters.foes`, `Srd` gains `encounters`, and `expedition.propose` and `join` take a `name`.

## 0.8.0

- When the model answers a `!dnd` action or the opening scene with a throttling or unavailable error, the party is told `The GM could not answer just now (the model is busy); send your action again in a minute.` and the lines count as answered. Before, a failed turn said nothing, and its lines were replayed later as one stale batch. A busy model during the opening scene skips the narration and still posts the start lines and the `Next:` line. A busy model while redrafting a reply keeps the results already printed. `brain.llm.Busy` is raised by `ConverseChatModel` for `ThrottlingException`, `ServiceUnavailableException` and `ModelNotReadyException`, and by the other providers for HTTP 429 and 503; the `converse result=error` log line is unchanged.
- A contract's target keeps its bearing and bounty after it is accepted: the `expedition accept` reply, the `Target:` line of the start lines and of `!dnd status` (which now gives the bearing from the party, and the bounty), the GM's prompt and the campaign page's current expedition card.
- The GM opens an expedition with a contract as a game master would, in up to three lines: who wants the site cleared and why, and what is said of it, with the bearing and the bounty as stated.
- `!dnd help` gives `board` its own summary. Before, it repeated the town's. `expedition join` and `propose` name the expedition a person is already in.
- With `map.style = "generated"`, at most one missing tile is requested a minute (`brain.west_marches.tiles.TILE_INTERVAL_SECONDS`), the pace of Stable Image Core's quota, and a failed request waits the same minute. Before, every poll requested all the missing tiles, so a quota of one request a minute failed most of them again and again. The map publishes each tile as it arrives.
- Breaking for code that imports camosur: `brain.west_marches.commands.town.board` is `brain.west_marches.commands.board.board`, `brain.west_marches.town._bearing` is `bearing(target, origin)`, and `guide._target_line` shares `guide.target_line(gs, campaign, exp)`.

## 0.7.0

- An unnamed line is for camosur only when no other person spoke between it and the line that linked it to camosur. Before, a person camosur had answered stayed its addressee for the thread window (840 s by default) and up to 14 lines, so camosur kept answering a conversation between two other people, and each answer renewed the link.
- A new `ignored` turn rule: within the thread window of camosur's last line, with no line for it since, camosur does not roll the chime-in or engaged chance. `engaged` rolls only after a line for camosur has followed.
- A reply starts after the last line camosur already has queued for that channel, so two replies from one burst no longer type at the same time.
- Each directed channel turn makes one extra `guard`-route call that answers `YES` or `NO` to whether the newest line tells camosur to stop talking. On `YES` camosur reacts as a person would, briefly or not at all, and a new `hushed` turn rule stops chance rolls, the catch-up and the opener in that channel until a line names camosur or the presence session ends. Lines for camosur are still answered. A private message is never hushed. The prompt of every other turn is unchanged. The check logs `hush asked verdict=yes|no`, and a failed call `hush_call result=error`.
- The eval case key `hush` (true or false) scores that check, and the public eval suite gains `banter-hush-told-to-stop`, `banter-hush-rude` and `banter-not-hush-joke`.
- Breaking for code that imports camosur: `Situation` gains `landed` and `hushed`, `Session` gains `hushed_at`, `PromptInputs` and `Brief` gain `stopped`, and `brain.evals.checks.check` takes `stopped=`.

## 0.6.2

- Every failed model call logs one `converse result=error error=<type>` warning, plus `code=<AWS error code>` when the error carries one, from the `brain.llm` logger, whichever feature made the call. The exception message is not logged. A denied call logs nothing.

## 0.6.1

- Tracebacks shipped to CloudWatch no longer carry exception messages, which can quote what a model was sent. Each exception, chained causes and contexts included, keeps its type and frames. The exceptions inside an `ExceptionGroup` are omitted. Log message arguments are shipped as before, and stderr is unchanged.
- A shipped log message over 4000 characters keeps its start and end around a `...` line. Before, it lost its end.
- A failed weather lookup logs `weather_lookup_failed error=<type>`, without the query or the exception text.
- `help` summarizes `campaign` as `West Marches campaigns and their channels`.

## 0.6.0

- With `map.style = "generated"`, an install without the `bedrock` extra (for example `camosur[openai]`) no longer fails to import the map tile module. Generating a tile still needs boto3; without it, the map publishes with plain tiles where none is cached, and a warning is logged.
- The status page signing key read and the S3 map upload time out after 5 s connecting and 10 s reading, and retry at most 3 times, as the log, metric and status calls do. Before, they used botocore's 60 s defaults.
- A failed guard call logs `guard_call result=error` and a failed sincerity check `sincerity_check result=error`, each naming the exception type only, since a provider's error text can quote the lines it was sent. A failed eval guard call logs `eval_guard result=error` with its traceback.
- Breaking for code that imports camosur: `runner.main.aws_client` is `shared.aws.client`, which passes keyword arguments to `boto3.client`, and `brain.links` no longer has a `boto3` attribute.
- Breaking: a key `camosur.toml` does not read, at the top level or in a `[networks.<name>]`, `servers` entry, `[owner]`, `[routes.<name>]`, `[budget]`, `[catchup]` or `[map]` table, is now an error that names it. Before, it was ignored, except in `[budget]` and `[catchup]`, where it failed with a `TypeError`. `[slap]` and `[reflection]` already rejected unknown keys.
- A table or array in `camosur.toml` written as another type is a config error that names it, not a traceback.
- The campaign page lists the town and every explored hex in words under the map (`Town and explored hexes`).
- A saved light or dark theme applies before the campaign page paints.
- `map.svg` opened on its own under a dark OS theme sits on a dark background, not a white one.
- The campaign page and `map.svg` need a browser with CSS `light-dark()` (Chrome 123, Firefox 120, Safari 17.5). Older browsers show them without their colors.
- A town name containing a double quote no longer produces an invalid `map.svg`.
- Breaking for code that imports camosur: `brain.west_marches.mapsvg.LIGHT_PALETTE`, `DARK_PALETTE` and `site_mark`, `brain.west_marches.emblems.SHAPES` and `brain.west_marches.page.ASSETS` are removed, and `brain.west_marches.page.Snapshot` takes `hexes` after `map_svg`. The page's markup and styles are files under `brain/west_marches/web/`.
- Breaking for code that imports camosur: `Persona` is imported from `brain.persona` (was `brain.config`), and `runner.config` takes `env`, `ollama_probe` and `aws_probe` as one `probes=Probes(...)` argument. `brain.fetch.fetch` takes `max_bytes`, `allow_truncate` and `allowed_content_types` as `policy=BodyPolicy(...)`, and `resolver`, `connect_fn` and `clock` as `env=FetchEnv(...)`. `camosur.irc.Client` takes `nicks`, `username`, `realname`, `version` and `sasl` as `identity=Identity(...)`. `relay.supervisor.Relay` takes `opener`, `timing`, `link`, `ident_port`, `env` and `queue_maxsize` as `seams=Seams(...)`, and `written` is now its fourth parameter. `brain.context.build` takes one `PromptInputs`, and `brain.chat.reply.build_prompt` takes `session`, `scene`, `brief=Brief(...)` and `link_titles`. `brain.budget.call` takes `store`, `now`, `budget` and `spend_today` as its first argument, `Meter(...)`. `CommandRegistry.command` takes `aliases`, `hidden`, `owner_only` and `section` as `traits=Traits(...)`.
- Breaking for code that imports camosur: `brain.activities.ACTIVITIES` is the function `brain.activities.activities()`, which loads on first call. The modules `brain.seen.generate` and `brain.weather.generate` and the classes `brain.seen.activity.Seen` and `brain.weather.activity.Weather` are removed; `SEEN` and `WEATHER` are instances of `brain.lookup.LookupActivity`. The pace, cooldown and queue cap constants of both modules are `brain.lookup.LOOKUP_PACE`, `LOOKUP_COOLDOWN_SECONDS` and `MAX_QUEUED_LOOKUPS`.
- Breaking for code that imports camosur: `brain.chat.titles.clear_cache`, `brain.weather.clear_cache`, `brain.weather.client.clear_cache` and `brain.turn.owner.reset_claim_limits` are removed, and their caches are fields of `App`. `brain.chat.titles.lookup` and `for_events` require `cache=`, and `brain.weather.client.lookup` requires `geocode_cache=` and `forecast_cache=`.
- Breaking: the startup migration of the pre-0.1.0a1 key layout is removed, with `python -m scripts.migrate_state` and `shared.migrate`. A database written by 0.1.0a1 or later needs nothing. A database written by an earlier build must be started once with 0.5.2 before upgrading.
- Breaking for code that imports camosur: `brain.commands.registry.CommandRegistry.player_nouns`, `brain.reflect.job.human_lines`, `brain.west_marches.store.CampaignStore.discover_hex`, `runner.config.from_url` (use `from_urls`), `shared.sqlite.Db.is_empty`, and `shared.keys.STATE_KEY`, `LOCK_PREFIX`, `CHANNEL`, `CTCP` and `LEGACY_SEEN` are removed.

## 0.5.2

- The relay logs the reason in a server's `ERROR` line (`server error reason=...`), and the `session ended` line carries it as `detail=`. A connection that closes without one still reads `server closed the connection`. Before, a G-line or K-line logged only `ConnectionError`.
- The `connected` line names the address the relay reached (`peer=`).
- The status page's Presence section has a link row for each network once the relay has connected or failed once: `connected`, or `disconnected since` a local time with the last error (`relay stopped` after a clean stop). From a `Closing Link:` line it shows only the trailing reason, and any user@host mask or IP address in the published error reads `(address)`. A reason stays shown, with its time, through the bare closes that follow it.
- A server `ERROR` reason is kept when the session then ends because the server went silent.

## 0.5.1

- Fixed camosur repeating a reply word for word. A reply still waiting to be sent, or sent after the next line had arrived, was shown after the line being answered and read as its answer. The conversation now lists camosur's own lines ahead of the lines it has not read yet, in chat and in the West Marches table talk.
- A chat reply never contains a line identical, ignoring case and spacing, to one of camosur's own lines among those the model was shown. A reply to a line meant for camosur that is all repeats is redrafted once; any other is dropped. Each dropped line logs `screen drop reason=repeat`. Farewells, lookup output and game output are not screened.
- A line is marked answered as soon as its reply is queued, so a failed model call for one person no longer leaves another person's line to be answered twice.
- Eval cases take their focus from the newest lines that are not camosur's own. Added the `banter-reply-in-flight` case.

## 0.5.0

- Breaking: the West Marches package is `brain/west_marches` (was `brain/game`), and its model route, activity entry point and guard cue are named `west_marches` (were `game`). Rename `routes.game` to `routes.west_marches` in the configuration.
- Breaking: a campaign always plays on the `west_marches` route. `campaign create` takes no route argument and refuses when that route is missing or does not speak.
- Breaking: campaigns stored before 0.5.0 are not read (stored hexes lack the site stage). Delete and recreate them; there is no migration.
- Eval cases that name an unknown route or cue fail at load.
- Added `!dnd status`, which bare `!dnd` also runs: the campaign, the sender's character, their last expedition and the newest journal entries, and one `Next:` line of commands from their stored state. Anyone may run it, including a sender whose hostmask is not registered.
- `!dnd help` answers in the channel, not as a NOTICE. A `!dnd` line while no expedition runs, or from outside the party, now gets a refusal followed by the sender's `Next:` line.
- `!dnd status`, `map`, `journal`, `town` and `expedition list` work without a character; commands that act as a character still ask for one.
- `person forget` and `person rm` list the characters they deleted and the expeditions they ended.
- `!dnd character new` replaces a dead character once its player is in no proposed or active expedition; while still in one it points to `!dnd expedition leave`. `Next:` lines for a dead character, a waiting expedition and a player in town name the commands to run, and the leader's character by name.
- The leader of a proposed expedition can start it with `!dnd expedition start`; the owner still can start any. `!dnd status` says where the sender stands in an open expedition, and a `!dnd` word that is not a command is quoted back when no expedition runs.
- Every roll, hit, wound and result of a GM turn is printed by code as `Result:` lines before the story, which is at most two lines with no numbers of its own. The GM's `roll` reason and `damage` type are checked before they reach the channel (the type is one of the SRD damage types), and foe hit points read `id hp left/max`.
- One action per turn: each character has one action and one bonus action (Action Surge adds an action, `attacks_per_action` sets the attacks in one), and a foe attacks once per turn, or once per entry of its multiattack. Refused calls come back to the GM as errors.
- Feature hexes hold a named site (for example "Hollow Shrine") with three stages, shown as `stage n/3` in the GM's view of the hex. The new `explore` tool takes the speaker's action to advance it: an approach check (DC 10, 15 or 20 by the hex's danger tier) that hurts on a failure by the SRD 5.1 trap damage table, then guardians fitted to the tier, then a sanctum that pays the loot roll and clears the site. The sanctum opens only to a party that met the guardians on the same visit; they return to a site the party walked away from.
- Expeditions store an optional `target` hex and a `done` flag, set when that hex's site is cleared.
- Added `!dnd board`: up to three contracts for the nearest sites that are not cleared and not an open expedition's target, each with its direction, distance and bounty (the SRD xp of the hex ring's CR ceiling, and the mean of the ring's loot roll in cp). `!dnd expedition accept <1-3>` proposes an expedition led by the sender with that contract's goal and target. When the target site is cleared and the party comes home, the living members share the bounty, and the `!dnd expedition end` reply, the journal and `!dnd status` say the contract was completed and what it paid; an expedition that ends before that pays nothing.
- A dead character can no longer propose an expedition. A contract whose site another expedition cleared while it waited cannot start, and a contract pays only when someone comes home alive.
- Every GM turn and the opening scene end with a `Next:` line written by code from the party's state (foes to attack, the site to explore, the direction to travel, or `!dnd expedition end` once the contract is done; a death save for a dying character); a turn that ends the expedition has none. In town it points at `!dnd board` first, and `!dnd status` shows the active expedition's target site and stage. The campaign announcement and the expedition's start line lead with the board and `!dnd status`, and the timeout notice ends by pointing at `!dnd status`.
- Game output is instant: every line of a GM turn, the opening scene and the timeout notice goes out at command spacing instead of typing pace.
- Reply cleanup drops closing nick tags, list bullets, horizontal rules and a leading `<own nick>: `. A redrafted GM turn now sees the turn's dice results, and asks only for the revised lines.
- The campaign page is a catch-up read: cards for the map, the current expedition and its foes (with an emblem by monster type), the party's characters, the last ten results (of the expedition under way, else of the last one home), the contract board and recent expeditions, each with an empty state, and a line pointing at `!dnd status` and `!dnd board`. It shows character names, never handles, the seed, hex notes, unexplored hexes or a goal typed in the channel (a contract's goal is worded from its site; any other expedition reads "An expedition without a contract"), republishes when anything it shows changes, and no longer auto-refreshes (reload it). Its CSS and JS ship as package data (`page.css`, `page.js`) and are inlined into the one published file. Map site badges mark cleared sites with a check and the rest with an open ring.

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
