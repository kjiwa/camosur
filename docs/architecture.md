# Architecture

`camosur/relay/` and `camosur/brain/` do not import each other; they communicate only through the shared SQLite `items` table (`camosur/shared/sqlite.py`, `camosur/shared/keys.py`, `camosur/shared/events.py`) and an in-process `asyncio.Event` wake signal when run together.

## System and process topology

In production, a single Spot EC2 instance runs `relay.service` (`--only relay`) and `brain.service` (`--only brain`) against one WAL-mode SQLite database (`/var/lib/camosur/camosur.db`), while `litestream.service` replicates to S3 and `camosur-restore.service` restores on boot. Locally, `camosur run` defaults to one process running both sides.

```mermaid
flowchart LR
  IRC["IRC Networks (EFnet, tilde.chat, ...)"]
  subgraph EC2["Spot EC2 Instance (prod) / Local Process"]
    Relay["relay.service (--only relay: camosur/irc, botlist, IdentServer)"]
    DB[("WAL SQLite (items table)")]
    Brain["brain.service (--only brain: Feed, Worker, Activities, Reflect)"]
    Litestream["litestream.service / camosur-restore.service"]
  end
  DataBucket["S3 Data Bucket (Litestream replica)"]
  ProxyLambda["Converse Proxy Lambda (dual-stack)"]
  Bedrock["Amazon Bedrock"]
  LocalLLM["Without the proxy (PydanticAIChatModel: Anthropic, OpenAI, OpenAI-compatible, Azure, Google, Ollama, Bedrock; OfflineChatModel: none)"]
  Out["out: directory or S3 prefix (status/, map/, review/)"]
  StatusLambda["Status Page Lambda (terraform-aws-camosur)"]
  CloudFront["CloudFront / Route 53"]
  CloudWatch["CloudWatch Logs and Metrics (SiteUp, SpendToday)"]

  IRC <-->|"TLS / plain IRC + Ident"| Relay
  Relay <-->|"EV#, MEMBERS, OUTBOX, CHAN#/META, NET#/CTCP#, NET#/LINK, SELF/COMMANDS"| DB
  DB <-->|"EV#, SELF/*, NET#*, CHAN#*, PRIV#*, PERSON#, CAMPAIGN#, OUTBOX"| Brain
  DB <-->|"continuous replication / boot restore"| Litestream
  Litestream <--> DataBucket
  Brain -->|"aws.converse_function set"| ProxyLambda
  ProxyLambda --> Bedrock
  Brain -.->|"aws.converse_function unset"| LocalLLM
  Brain -->|"sections JSON, map HTML/SVG (on change), review pages"| Out
  Out -.->|"directory: camosur/runner/web.py on [pages] listen"| Browser["Owner's browser"]
  Out --> StatusLambda
  StatusLambda --> CloudFront
  Out -->|"OAC /map/*"| CloudFront
  Relay --> CloudWatch
  Brain --> CloudWatch
```

## Message and activity dispatch

Inbound IRC traffic is classified at the relay (`CTCP`, `!botlist`/`!rollcall`, or stored `EV#` rows). The brain processes each partition under a per-`pk` lock: DMs go straight to owner command handling, while channel batches flow through the activity pipeline in priority order.

```mermaid
flowchart TD
  Inbound["Inbound IRC Line"] --> RelaySession["camosur/relay/session.py"]
  RelaySession -->|"CTCP request"| CTCP["camosur/irc/ctcp.py -> rate-limited NOTICE + NET#/CTCP# item"]
  RelaySession -->|"!botlist or !rollcall"| Botlist["camosur/relay/botlist.py (reads SELF/COMMANDS) -> rate-limited NOTICE"]
  RelaySession -->|"Channel or DM"| EventStore["Write CHAN# or PRIV# EV# row + wake signal / 2s poll"]

  EventStore --> Feed["camosur/brain/worker.py + camosur/brain/feed.py (burst hold on chat; immediate on DMs and command-only batches)"]
  Feed --> Serve["camosur/brain/turn/serve.py (acquire per-pk lock)"]

  Serve -->|"PRIV# (DM)"| OwnerTurn["camosur/brain/turn/owner.py (via TransportProfile)"]
  OwnerTurn -->|"Unowned + claim &lt;code&gt;"| Claim["Bootstrap owner_handle and owner_accounts/owner_masks"]
  OwnerTurn -->|"Owner mask/account"| OwnerCmd["Owner command -> OUTBOX reply"]
  OwnerTurn -->|"Non-owner DM"| IgnoreDM["Mark answered and ignore"]

  Serve -->|"CHAN# (Channel)"| Dispatch["dispatch() in camosur/brain/turn/serve.py"]
  Dispatch --> Help["1. HELP (!help)"]
  Help -->|"unclaimed"| WestMarches["2. WEST_MARCHES (!dnd, over margrave's Repository: CampaignStore)"]
  WestMarches -->|"unclaimed"| Slap["3. SLAP (!slap, durable outbox pacing)"]
  Slap -->|"unclaimed"| Seen["4. SEEN (!seen, per-channel index)"]
  Seen -->|"unclaimed"| Weather["5. WEATHER (!weather, Open-Meteo)"]
  Weather -->|"unclaimed"| Yomama["6. YOMAMA (!yomama, banter model as guard)"]
  Yomama -->|"unclaimed"| Plugins["7. Installed camosur.activities entry points"]
  Plugins -->|"unclaimed"| Chat["8. CHAT (catch-all, ignores ignore_prefixes)"]

  WestMarches --> Pipeline["Route (banter/west_marches) -> guard (KEEP/DROP -> SELF/DROPPED#)"]
  Slap --> Pipeline
  Seen --> Pipeline
  Weather --> Pipeline
  Yomama --> Pipeline
  Chat --> Pipeline
  Pipeline -->|"KEEP"| Outbox["OUTBOX -> relay sends to IRC"]
```

A chat turn hears before it decides: `chat/stance.hear` appraises the lines for camosur once per person (`camosur/brain/appraise.py`, one `guard`-route call) and stores each verdict as an `APPRAISAL#` item under the person. `camosur/brain/regard.py`, pure, folds a person's verdicts into welcome and warmth and `stance` turns those into `distant` and `wry`. Only the rule table (`distant`, `unwelcome`), `chat/audience.py`, the people block and the screen read the stance; the game, slap, lookup and yomama prompts do not.

A chat reply to a line for camosur that asks about the past (`recall.asks`) is the one banter call with a tool: `search_log` (`camosur/brain/chat/recall.py`) over the pk's kept lines, run by the bounded loop in `camosur/brain/turn/tools.py` before the draft reaches the screen and the guard.

## Configuration and deployment

One loader (`camosur/runner/config.py`, keys and types in `camosur/runner/schema.py`) reads a `.toml` or `.json` file, or CLI URLs, into `RelayConfig` and `BrainConfig`. In production Terraform renders the file and it is synced atomically on the instance.

```mermaid
flowchart TD
  subgraph Prod["Production (terraform-aws-camosur + S3 + relay-sync)"]
    Tfvars["Module inputs (terraform.tfvars + locals.tf)"]
    Persona["persona.toml + requirements.txt"]
    Tfvars --> Render["Render config/camosur.json, config/persona.toml, converse.zip"]
    Persona --> Render
    Render --> ReleaseBucket["S3 Release Bucket"]
    ReleaseBucket -->|"relay-sync.timer"| Sync["relay-sync.sh (ETag hash check, pip --require-hashes)"]
    Sync -->|"atomic /opt/relay/current swap"| Restart["systemctl try-restart litestream relay brain"]
  end

  subgraph Local["Local (camosur run)"]
    Inputs["camosur run [url...] or camosur.toml + persona.toml"]
    Detect["camosur/brain/detect.py (Anthropic -> OpenAI -> Ollama -> AWS Bedrock -> offline)"]
    Inputs --> InMem["camosur/runner/config.py: RelayConfig and BrainConfig"]
    Detect --> InMem
    InMem --> SingleProc["Single-process runner on local SQLite"]
  end
```
