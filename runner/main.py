"""Runs the relay and the brain in one process on one SQLite database.

Usage:
  camosur init [--dir .] [--force]
  camosur review --db PATH --out DIR|s3://BUCKET/PREFIX [--since 24h] [--samples 3] [--config camosur.toml]
  camosur run [url ...] [--config camosur.toml] [--persona PATH] [--model PROVIDER:MODEL] [--nick NICK] [--fingerprint SHA256] [--only relay|brain] [--db camosur.db] [--relay relay.json] [--brain brain.json]
Logs carry counts and states, never message text or masks.
"""

import argparse
import asyncio
import json
import logging
import random
import signal
import sqlite3
import sys
import time
from collections.abc import Callable
from pathlib import Path

from brain import activities, identity, llm, worker
from brain.app import App, build, ignore
from brain.config import Config as BrainConfig
from brain.review import artifact, judge
from brain.review.load import open_db, parse_since, read
from brain.store import Store as BrainStore
from relay.config import Config as RelayConfig
from relay.store import Store as RelayStore
from relay.supervisor import Relay
from runner.cloudwatch import FORMAT, CloudWatchHandler, metric_publisher, ship_logs
from runner.config import (
    RunSpec,
    from_urls,
    init_dir,
    load_toml,
    resolve_persona_path,
    seed_startup,
)
from runner.maps import map_publisher
from runner.review import (
    review_answer_dropper,
    review_answers,
    review_history,
    review_publisher,
    review_source,
)
from runner.review import write as write_review
from shared import aws
from shared.sqlite import Db

SIDES = ("relay", "brain")
STATUS_OBJECT = "status/sections.json"


def _has_flag(argv: list[str], *flags: str) -> bool:
    return any(arg == f or arg.startswith(f"{f}=") for arg in argv for f in flags)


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

    review_parser = commands.add_parser(
        "review", help="measure a restored database and write the review artifact"
    )
    review_parser.add_argument("--db", required=True, help="restored camosur.db")
    review_parser.add_argument(
        "--out", required=True, help="directory for the run, or s3://bucket/prefix"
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
        help="camosur.toml whose [routes.review] names the judge (default: no judge)",
    )

    run_parser = commands.add_parser("run", help="run the relay, the brain or both")
    run_parser.add_argument(
        "urls", nargs="*", help="IRC URL(s), e.g. ircs://host/#channel"
    )
    run_parser.add_argument("--config", default=None, help="path to camosur.toml")
    run_parser.add_argument("--persona", default=None, help="path to persona.toml")
    run_parser.add_argument("--model", default=None, help="override model provider:id")
    run_parser.add_argument("--nick", default=None, help="override bot nick")
    run_parser.add_argument(
        "--fingerprint", default=None, help="TLS leaf cert SHA-256 fingerprint"
    )
    run_parser.add_argument("--only", choices=SIDES, help="run one side (default both)")
    run_parser.add_argument("--db", default="camosur.db")
    run_parser.add_argument("--relay", default="relay.json")
    run_parser.add_argument("--brain", default="brain.json")

    options = parser.parse_args(argv)
    options.explicit_json = _has_flag(argv, "--relay", "--brain")
    options.explicit_db = _has_flag(argv, "--db")
    return options


def chat_model(config: BrainConfig) -> llm.ChatModel:
    """Uses the Converse proxy Lambda when configured, else Pydantic AI."""
    if not config.bedrock_function:
        return llm.PydanticAIChatModel(bedrock_region=config.bedrock_region)
    import boto3
    from botocore.config import Config as BotoConfig

    from brain.bedrock_proxy import ProxyClient

    # Retries off: a retried read timeout would bill Bedrock twice. The read
    # timeout exceeds the function's 120 s.
    boto_config = BotoConfig(
        connect_timeout=5,
        read_timeout=130,
        retries={"max_attempts": 0},
        use_dualstack_endpoint=True,
    )
    lambda_client = boto3.client(
        "lambda", region_name=config.bedrock_region, config=boto_config
    )
    return llm.ConverseChatModel(ProxyClient(lambda_client, config.bedrock_function))


def weather_proxy(config: BrainConfig) -> Callable[[dict], dict] | None:
    """Returns a Lambda-backed Open-Meteo proxy callable when configured."""
    if not config.weather_function:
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
        "lambda", region_name=config.bedrock_region, config=boto_config
    )
    function_name = config.weather_function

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


def log_shipper(group: str, side: str) -> CloudWatchHandler | None:
    return ship_logs(aws.client("logs"), group, side) if group else None


def metric(group: str, name: str) -> Callable[..., None]:
    """The CloudWatch publisher of `name` when a log group says AWS is wired, else a no-op."""
    return metric_publisher(aws.client("cloudwatch"), name) if group else ignore


def status_publisher(config: BrainConfig) -> Callable[[dict], None]:
    if not (config.status and config.status.bucket):
        return ignore
    client = aws.client("s3")
    bucket = config.status.bucket

    def publish(document: dict) -> None:
        client.put_object(
            Bucket=bucket,
            Key=STATUS_OBJECT,
            Body=json.dumps(document).encode(),
            ContentType="application/json",
        )

    return publish


def load_app(
    target: str | BrainConfig,
    db: Db,
    persona_path: str | Path | None = None,
) -> tuple[App, CloudWatchHandler | None]:
    """Returns the app and its CloudWatch log shipper, if the config names a group."""
    config = target if isinstance(target, BrainConfig) else BrainConfig.load(target)
    shipper = log_shipper(config.log_group, "brain")
    app = build(
        config,
        BrainStore(db),
        chat_model(config),
        spend_today=metric(config.log_group, "SpendToday"),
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
    target: str | RelayConfig, db: Db, wake: asyncio.Event
) -> tuple[Relay, CloudWatchHandler | None]:
    """Returns the relay and its CloudWatch log shipper, if the config names a group."""
    config = target if isinstance(target, RelayConfig) else RelayConfig.load(target)
    shipper = log_shipper(config.log_group, "relay")
    site_up = metric(config.log_group, "SiteUp")
    return Relay(config, RelayStore(db), site_up, written=wake.set), shipper


def ensure_claim_code(
    store: BrainStore, config: BrainConfig, stream=None
) -> str | None:
    """Generates and prints a one-time claim code when no owner masks or accounts exist."""
    runtime = store.runtime()
    if any(
        owner.masks or owner.accounts
        for net in config.networks
        for owner in (identity.effective_owner(config, runtime, store.auth(net), net),)
    ):
        return None
    code, code_hash = identity.generate_claim_code()
    store.update_runtime({"claim_hash": code_hash})
    out = sys.stderr if stream is None else stream
    nicks = config.nicks_for(config.default_network)
    nick = nicks[0] if nicks else "camosur"
    print(
        f"No owner configured. Claim ownership by sending a private message:\n"
        f"  /msg {nick} claim {code}",
        file=out,
    )
    return code


def resolve_spec(options: argparse.Namespace) -> RunSpec | None:
    if options.urls:
        return from_urls(
            options.urls,
            persona_path=options.persona,
            model=options.model,
            nick=options.nick,
            fingerprint=options.fingerprint,
            db=options.db,
        )
    toml_path = options.config or (
        "camosur.toml"
        if Path("camosur.toml").exists()
        and not getattr(options, "explicit_json", False)
        else None
    )
    if toml_path is not None:
        return load_toml(
            toml_path,
            persona_path=options.persona,
            model=options.model,
            nick=options.nick,
            db=options.db if getattr(options, "explicit_db", False) else None,
        )
    return None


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
    db = Db(spec.db_path if spec else options.db)
    if spec:
        seed_startup(
            db,
            spec.channels,
            spec.seed_default_schedule,
            default_chattiness=spec.brain.default_chattiness_for,
        )
    wake = asyncio.Event()
    relay = app = None
    shippers = []
    if options.only != "brain":
        relay, shipper = load_relay(spec.relay if spec else options.relay, db, wake)
        shippers.append(shipper)
    if options.only != "relay":
        brain_target = spec.brain if spec else options.brain
        persona_target = (
            spec.persona_path
            if spec
            else resolve_persona_path(options.persona, Path(brain_target).parent)
        )
        app, shipper = load_app(brain_target, db, persona_path=persona_target)
        shippers.append(shipper)
    if app is not None and hasattr(app, "config"):
        ensure_claim_code(BrainStore(db), app.config)
    stop = relay.stop if relay else asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(signum, stop.set)
    try:
        return await run(db, stop, relay, app, wake)
    finally:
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
    try:
        brain = load_toml(options.config).brain if options.config else None
    except (ValueError, OSError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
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


def main(argv: list[str]) -> int:
    options = parse(argv)
    if options.command == "review":
        return review(options)
    if options.command == "init":
        try:
            cfg, persona = init_dir(Path(options.dir), force=options.force)
        except ValueError as err:
            print(f"error: {err}", file=sys.stderr)
            return 1
        print(f"wrote {cfg} and {persona}")
        return 0
    logging.basicConfig(level=logging.INFO, format=FORMAT)
    try:
        return asyncio.run(serve(options))
    except ValueError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1


def cli() -> None:
    sys.exit(main(sys.argv[1:]))


if __name__ == "__main__":
    cli()
