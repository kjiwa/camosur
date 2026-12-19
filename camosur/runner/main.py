"""Runs the relay and the brain in one process on one SQLite database.

Usage:
  camosur init [--dir .] [--force]
  camosur check [--config camosur.toml]
  camosur review --db PATH --out DIR|s3://BUCKET/PREFIX [--since 24h] [--samples 3] [--config camosur.toml]
  camosur run [network ...] [--config camosur.toml] [--persona PATH] [--model PROVIDER:MODEL] [--nick NICK] [--fingerprint SHA256] [--only relay|brain] [--db camosur.db]
Logs carry counts and states, never message text or masks.
"""

import argparse
import asyncio
import json
import logging
import random
import shutil
import signal
import sqlite3
import sys
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from camosur.brain import activities, identity, llm, worker
from camosur.brain.app import App, build, ignore
from camosur.brain.config import Config as BrainConfig
from camosur.brain.review import artifact, judge
from camosur.brain.review.load import open_db, parse_since, read
from camosur.brain.store import Store as BrainStore
from camosur.brain.web.protocol import STATUS_OBJECT
from camosur.relay.config import Config as RelayConfig
from camosur.relay.store import Store as RelayStore
from camosur.relay.supervisor import Relay
from camosur.runner import web
from camosur.runner.cloudwatch import (
    FORMAT,
    CloudWatchHandler,
    metric_publisher,
    ship_logs,
)
from camosur.runner.config import (
    DEFAULT_CONFIG,
    Options,
    RunSpec,
    from_urls,
    init_dir,
    load,
    seed_startup,
)
from camosur.runner.maps import map_publisher
from camosur.runner.report import NOT_CONFIGURED, banner, render
from camosur.runner.review import (
    review_answer_dropper,
    review_answers,
    review_history,
    review_publisher,
    review_source,
)
from camosur.runner.review import write as write_review
from camosur.runner.store import open_store
from camosur.shared import aws
from camosur.shared.config import ConfigError
from camosur.shared.sqlite import Db

SIDES = ("relay", "brain")
LOG = logging.getLogger("brain")


def parse(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="camosur")
    commands = parser.add_subparsers(dest="command", required=True)

    init_parser = commands.add_parser(
        "init", help="create starter camosur.toml and persona.toml"
    )
    init_parser.add_argument("--dir", default=".", help="target directory (default .)")
    init_parser.add_argument(
        "--force", action="store_true", help="overwrite existing files"
    )

    check_parser = commands.add_parser(
        "check", help="validate the config and persona and print what they resolve to"
    )
    check_parser.add_argument("--config", default=None, help="camosur.toml or .json")

    review_parser = commands.add_parser(
        "review", help="measure a restored database and write the review artifact"
    )
    review_parser.add_argument("--db", required=True, help="restored camosur.db")
    review_parser.add_argument(
        "--out",
        required=True,
        help="the config's out: a directory or s3://bucket/prefix",
    )
    review_parser.add_argument(
        "--since", default="24h", help="window: 30m, 24h or 7d (default 24h)"
    )
    review_parser.add_argument(
        "--samples", type=int, default=3, help="random bot turns per channel"
    )
    review_parser.add_argument(
        "--config",
        default=None,
        help="config whose [routes] review names the judge (default: no judge)",
    )

    run_parser = commands.add_parser("run", help="run the relay, the brain or both")
    run_parser.add_argument(
        "urls",
        nargs="*",
        metavar="network",
        help="a host (TLS, port 6697) or ircs://host/#channel, irc://host:port/#channel",
    )
    run_parser.add_argument("--config", default=None, help="camosur.toml or .json")
    run_parser.add_argument("--persona", default=None, help="path to persona.toml")
    run_parser.add_argument("--model", default=None, help="override model provider:id")
    run_parser.add_argument("--nick", default=None, help="override bot nick")
    run_parser.add_argument(
        "--fingerprint", default=None, help="TLS leaf cert SHA-256 fingerprint"
    )
    run_parser.add_argument("--only", choices=SIDES, help="run one side (default both)")
    run_parser.add_argument("--db", default=None, help="default camosur.db")

    return parser.parse_args(argv)


def chat_model(config: BrainConfig) -> llm.ChatModel:
    """No model when offline, else the Converse proxy Lambda when configured, else
    Pydantic AI."""
    if config.offline:
        return llm.OfflineChatModel()
    if not config.aws.converse_function:
        return llm.PydanticAIChatModel(bedrock_region=config.aws.region)
    import boto3
    from botocore.config import Config as BotoConfig

    from camosur.brain.bedrock_proxy import ProxyClient

    # Retries off: a retried read timeout would bill Bedrock twice. The read
    # timeout exceeds the function's 120 s.
    boto_config = BotoConfig(
        connect_timeout=5,
        read_timeout=130,
        retries={"max_attempts": 0},
        use_dualstack_endpoint=True,
    )
    lambda_client = boto3.client(
        "lambda", region_name=config.aws.region, config=boto_config
    )
    return llm.ConverseChatModel(
        ProxyClient(lambda_client, config.aws.converse_function)
    )


def weather_proxy(config: BrainConfig) -> Callable[[dict], dict] | None:
    """Returns a Lambda-backed Open-Meteo proxy callable when configured."""
    if not config.aws.weather_function:
        return None
    import boto3
    from botocore.config import Config as BotoConfig
    from botocore.exceptions import ClientError

    boto_config = BotoConfig(
        connect_timeout=4,
        read_timeout=10,
        retries={"max_attempts": 0},
        use_dualstack_endpoint=True,
    )
    lambda_client = boto3.client(
        "lambda", region_name=config.aws.region, config=boto_config
    )
    function_name = config.aws.weather_function

    def invoke(request: dict) -> dict:
        try:
            result = lambda_client.invoke(
                FunctionName=function_name,
                InvocationType="RequestResponse",
                Payload=json.dumps(request).encode(),
            )
        except ClientError as err:
            code = err.response["Error"].get("Code", "")
            raise RuntimeError(f"weather proxy invoke failed: {code}") from err
        if "FunctionError" in result:
            raise RuntimeError(
                f"weather proxy function error: {result['FunctionError']}"
            )
        body = json.loads(result["Payload"].read())
        if not isinstance(body, dict):
            raise RuntimeError("weather proxy returned non-object payload")
        if "error" in body:
            err = body["error"]
            msg = (
                err.get("Message", "unknown error")
                if isinstance(err, dict)
                else str(err)
            )
            raise RuntimeError(f"weather proxy error: {msg}")
        return body

    return invoke


def aws_client(config: BrainConfig, service: str):
    return aws.client(service, region_name=config.aws.region or None)


def log_shipper(config: BrainConfig, side: str) -> CloudWatchHandler | None:
    group = config.aws.log_group
    return ship_logs(aws_client(config, "logs"), group, side) if group else None


def metric(config: BrainConfig, name: str) -> Callable[..., None]:
    """The CloudWatch publisher of `name` when a log group says AWS is wired, else a no-op."""
    if not config.aws.log_group:
        return ignore
    return metric_publisher(aws_client(config, "cloudwatch"), name)


def status_publisher(config: BrainConfig) -> Callable[[dict], None]:
    if not config.out:
        return ignore
    store = open_store(config.out, config.aws.region)

    def publish(document: dict) -> None:
        store.put(STATUS_OBJECT, json.dumps(document).encode(), "application/json")

    return publish


def load_app(
    config: BrainConfig,
    db: Db,
    persona_path: str | Path | None = None,
) -> tuple[App, CloudWatchHandler | None]:
    """Returns the app and its CloudWatch log shipper, if the config names a group."""
    shipper = log_shipper(config, "brain")
    app = build(
        config,
        BrainStore(db),
        chat_model(config),
        spend_today=metric(config, "SpendToday"),
        publish_status=status_publisher(config),
        persona_path=persona_path,
        publish_map=map_publisher(config),
        fetch_reviews=review_source(config),
        fetch_history=review_history(config),
        publish_review=review_publisher(config),
        fetch_answers=review_answers(config),
        drop_answer=review_answer_dropper(config),
        weather_proxy=weather_proxy(config),
    )
    return app, shipper


def load_relay(
    spec: RunSpec, db: Db, wake: asyncio.Event
) -> tuple[Relay, CloudWatchHandler | None]:
    """Returns the relay and its CloudWatch log shipper, if the config names a group."""
    shipper = log_shipper(spec.brain, "relay")
    site_up = metric(spec.brain, "SiteUp")
    return Relay(spec.relay, RelayStore(db), site_up, written=wake.set), shipper


def ensure_claim_code(store: BrainStore, config: BrainConfig) -> str | None:
    """A new one-time claim code when no owner masks or accounts exist."""
    runtime = store.runtime()
    if any(
        owner.masks or owner.accounts
        for net in config.networks
        for owner in (identity.effective_owner(config, runtime, store.auth(net), net),)
    ):
        return None
    code, code_hash = identity.generate_claim_code()
    store.update_runtime({"claim_hash": code_hash})
    return code


def serve_pages(
    config: BrainConfig, store: BrainStore
) -> tuple[BrainConfig, web.PagesServer | None]:
    """The pages server, and the config marked when it should run and cannot."""
    try:
        return config, web.start(config, store)
    except web.Unbound as err:
        return replace(config, pages_down=str(err)), None


def announce(relay: RelayConfig, config: BrainConfig, store: BrainStore) -> None:
    channels: dict[str, list[str]] = {}
    for item in store.joined_items(config.networks):
        channels.setdefault(item["network"], []).append(item["name"])
    claim = ensure_claim_code(store, config)
    width = shutil.get_terminal_size().columns
    text = banner(relay, config, channels, claim, width)
    print(text, file=sys.stderr, flush=True)
    if config.pages_down:
        LOG.warning(
            "pages not served: cannot listen on %s (%s); set [pages] listen",
            config.pages.listen,
            config.pages_down,
        )
    if config.offline:
        LOG.info(
            "model=none: %s, running offline",
            config.no_model or NOT_CONFIGURED,
        )


def config_path(explicit: str | None) -> str | None:
    """`--config`, else `camosur.toml` in the working directory when there is one."""
    if explicit:
        return explicit
    return DEFAULT_CONFIG if Path(DEFAULT_CONFIG).exists() else None


def resolve_spec(options: argparse.Namespace) -> RunSpec:
    overrides = Options(
        options.persona,
        options.model,
        options.nick,
        options.db,
        relay_only=options.only == "relay",
    )
    if options.urls:
        if options.config:
            raise ConfigError("pass a network or --config, not both")
        return from_urls(options.urls, overrides, options.fingerprint)
    if options.fingerprint:
        raise ConfigError(
            "--fingerprint needs a network argument; in a file set it per server"
        )
    path = config_path(options.config)
    spec = load(path, overrides)
    if not spec.relay.networks:
        where = f"{path}: " if path else ""
        raise ConfigError(
            f"{where}no networks; add [networks.<name>] or pass an IRC URL"
        )
    return spec


def open_database(path: str, source: str | None) -> Db:
    try:
        return Db(path)
    except (OSError, sqlite3.Error) as err:
        where = f"{source}: " if source else ""
        raise ConfigError(f"{where}db {path}: {err}") from err


async def run(
    db: Db,
    stop: asyncio.Event,
    relay: Relay | None,
    app: App | None,
    wake: asyncio.Event,
) -> int:
    """Runs the chosen sides until `stop`; returns the relay's exit code, else 0."""
    jobs = []
    if relay:
        jobs.append(relay.run())
    if app:
        jobs.append(worker.run(app, db, stop, wake))
    try:
        results = await asyncio.gather(*jobs)
    finally:
        stop.set()
    return results[0] if relay else 0


async def serve(options: argparse.Namespace) -> int:
    # Loaded here so a broken built-in stops the process, not each pass.
    activities.activities()
    spec = resolve_spec(options)
    source = None if options.urls else config_path(options.config)
    db = open_database(spec.db_path, source)
    seed_startup(
        db,
        spec.channels,
        spec.seed_default_schedule,
        default_chattiness=spec.brain.default_chattiness_for,
    )
    wake = asyncio.Event()
    relay = app = pages = None
    shippers = []
    if options.only != "brain":
        relay, shipper = load_relay(spec, db, wake)
        shippers.append(shipper)
    if options.only != "relay":
        config, pages = serve_pages(spec.brain, BrainStore(db))
        app, shipper = load_app(config, db, persona_path=spec.persona_path)
        shippers.append(shipper)
        announce(spec.relay, config, BrainStore(db))
    stop = relay.stop if relay else asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(signum, stop.set)
    try:
        return await run(db, stop, relay, app, wake)
    finally:
        if pages:
            pages.stop()
        for shipper in filter(None, shippers):
            shipper.close()


def review(options: argparse.Namespace) -> int:
    until = time.time()
    try:
        since = until - parse_since(options.since).total_seconds()
        db = open_db(options.db)
        windows, drops = read(db, since, until)
    except (ValueError, OSError, sqlite3.Error) as err:
        print(f"error: {err}; restore a copy with litestream first", file=sys.stderr)
        return 1
    document = artifact.build(
        windows,
        drops,
        run=artifact.run_id(until),
        since=since,
        until=until,
        rng=random.Random(),
        samples=options.samples,
    )
    brain = load(options.config).brain if options.config else None
    if brain and judge.ROUTE in brain.routes:
        document = judged(document, brain, BrainStore(db).answers())
    print(write_review(options.out, document))
    return 0


def judged(document: dict, config: BrainConfig, answers: list[dict]) -> dict:
    """`document` with the review route's ruling on its findings, calibrated against the
    owner's past `answers`."""
    llm.use(chat_model(config))
    route = config.routes[judge.ROUTE]
    verdicts = judge.rule_all(
        route,
        document["findings"],
        zone=config.zone,
        max_calls=config.review.max_calls,
        per_minute=config.review.requests_per_minute,
    )
    return artifact.judged(
        document,
        verdicts,
        model_id=route.model_id,
        answers=answers,
        trust=config.review.trust,
        checks_per_day=config.review.checks_per_day,
    )


def check(options: argparse.Namespace) -> int:
    path = config_path(options.config)
    spec = load(path)
    width = shutil.get_terminal_size().columns
    print(render(spec, path or "none, all defaults", width))
    return 0


def init(options: argparse.Namespace) -> int:
    cfg, persona = init_dir(Path(options.dir), force=options.force)
    print(f"wrote {cfg} and {persona}")
    return 0


def start(options: argparse.Namespace) -> int:
    logging.basicConfig(level=logging.INFO, format=FORMAT)
    return asyncio.run(serve(options))


COMMANDS = {"init": init, "check": check, "review": review, "run": start}


def main(argv: list[str]) -> int:
    options = parse(argv)
    return COMMANDS[options.command](options)


def cli() -> None:
    try:
        code = main(sys.argv[1:])
    except ConfigError as err:
        print(f"error: {err}", file=sys.stderr)
        code = 1
    sys.exit(code)


if __name__ == "__main__":
    cli()
