"""Model eval CLI; usage and permissions are in the README."""

import argparse
import sys
from pathlib import Path

from camosur.brain import detect, llm, pricing
from camosur.brain.app import EXAMPLE_PERSONA
from camosur.brain.config import ROUTE_SHAPES
from camosur.brain.evals import cases, models, report, run
from camosur.brain.persona import Persona

GUARD_MAX_OUTPUT_TOKENS = ROUTE_SHAPES["guard"].max_output_tokens
RETRY_ATTEMPTS = 10
BOT_FUNCTION = "camosur-converse"


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m camosur.brain.evals")
    parser.add_argument(
        "--route",
        required=True,
        choices=cases.routes(),
        help="which production prompt path and model slot the cases run through",
    )
    parser.add_argument("--models", nargs="+", required=True)
    parser.add_argument("--runs", type=int, default=3, choices=range(1, 100))
    parser.add_argument("--guard-model", metavar="ID")
    parser.add_argument("--cases", nargs="+", default=[], metavar="NAME")
    parser.add_argument(
        "--cases-dir",
        nargs="+",
        type=Path,
        default=[cases.CASES_DIR],
        metavar="DIR",
        help="case directories; results go to `results` beside the first",
    )
    parser.add_argument("--persona", type=Path, default=EXAMPLE_PERSONA, metavar="PATH")
    parser.add_argument("--max-output-tokens", type=int, default=300)
    parser.add_argument("--calls-per-day", type=int, default=100)
    parser.add_argument("--price", action="append", default=[], metavar="ID=IN,OUT")
    parser.add_argument(
        "--share-bot-quota",
        action="store_true",
        help="run although a deployed bot calls Bedrock from the same region",
    )
    return parser.parse_args(argv)


def parse_prices(entries: list[str]) -> dict[str, tuple[float, float]]:
    prices = {}
    for entry in entries:
        model_id, _, pair = entry.partition("=")
        try:
            low, high = (float(part) for part in pair.split(","))
        except ValueError:
            raise SystemExit(f"bad --price {entry!r}; expected ID=IN,OUT") from None
        prices[model_id] = (low, high)
    return prices


def resolve_prices(
    ids: list[str], overrides: dict[str, tuple[float, float]]
) -> dict[str, tuple[float, float]]:
    """Exits with the missing ids named when a model has no price."""
    source = pricing.ChainedPriceSource(
        (pricing.ExplicitPrices(overrides), pricing.GenaiPrices())
    )
    resolved: dict[str, tuple[float, float]] = {}
    need_bedrock: dict[str, str] = {}
    for model_id in ids:
        if (found := source.price_for(model_id)) is not None:
            resolved[model_id] = found
        else:
            provider, name = llm.split_model(model_id)
            if provider == "bedrock":
                need_bedrock[model_id] = name
    if need_bedrock:
        import boto3

        known = {
            m.id: m
            for m in models.catalogue(
                boto3.client("bedrock", region_name=models.REGION)
            )
        }
        table = models.prices(
            boto3.client("pricing", region_name=models.PRICING_REGION)
        )
        for model_id, name in need_bedrock.items():
            if name in known and (found := models.price_of(table, known[name])):
                resolved[model_id] = found
    missing = [model_id for model_id in ids if model_id not in resolved]
    if missing:
        model_id = missing[0]
        raise SystemExit(f"no price for {model_id}; pass --price {model_id}=IN,OUT")
    return resolved


def check_bot_quota(ids: list[str], region: str, share: bool) -> None:
    """Refuses a region where a bot is deployed, since evals would use up its quota."""
    if share or all(llm.split_model(i)[0] != "bedrock" for i in ids):
        return
    import boto3
    from botocore.exceptions import BotoCoreError, ClientError

    try:
        boto3.client("lambda", region_name=region).get_function(
            FunctionName=BOT_FUNCTION
        )
    except (BotoCoreError, ClientError) as error:
        response = getattr(error, "response", {})
        if response.get("Error", {}).get("Code") == "ResourceNotFoundException":
            return
        problem = f"could not check {region} for a bot: {error}"
    else:
        problem = f"a bot is deployed in {region} ({BOT_FUNCTION})"
    raise SystemExit(
        f"{problem}; set AWS_REGION to another region or pass --share-bot-quota"
    )


def results_dir(directories: list[Path]) -> Path:
    return directories[0].resolve().parent / "results"


def check_directories(directories: list[Path]) -> None:
    if missing := [str(d) for d in directories if not d.is_dir()]:
        raise SystemExit(f"no case directory {', '.join(missing)}")


def choose(selected: list[cases.Case], names: list[str]) -> list[cases.Case]:
    """The cases of the route, or only those named."""
    unknown = set(names) - {case.name for case in selected}
    if unknown:
        raise SystemExit(f"no case named {', '.join(sorted(unknown))}")
    return [case for case in selected if not names or case.name in names]


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    region = detect.aws_region() or models.REGION
    named = [*args.models, *([args.guard_model] if args.guard_model else [])]
    try:
        providers = {llm.split_model(i)[0] for i in named}
    except ValueError as err:
        raise SystemExit(str(err)) from None
    if "bedrock" in providers:
        print(f"bedrock region: {region}", file=sys.stderr)
    llm.use(llm.PydanticAIChatModel(bedrock_region=region, retries=RETRY_ATTEMPTS))
    check_directories(args.cases_dir)
    selected = cases.for_route(args.route, args.cases_dir)
    if not selected:
        raise SystemExit(f"no cases for route {args.route}")
    selected = choose(selected, args.cases)
    persona = Persona.load(args.persona)
    ids = [*args.models, *([args.guard_model] if args.guard_model else [])]
    check_bot_quota(ids, region, args.share_bot_quota)
    prices = resolve_prices(ids, parse_prices(args.price))
    guard_route = None
    if args.guard_model:
        guard_route = run.route_for(
            args.guard_model, prices[args.guard_model], GUARD_MAX_OUTPUT_TOKENS
        )
    calls = []
    for model_id in args.models:
        route = run.route_for(model_id, prices[model_id], args.max_output_tokens)
        calls += run.run_all(
            selected, route, persona, args.runs, guard_route=guard_route
        )
    digest = report.prompt_hash([cases.prompt(case, persona) for case in selected])
    text = report.section(
        args.route,
        args.runs,
        args.max_output_tokens,
        args.calls_per_day,
        digest,
        selected,
        calls,
    )
    print(report.append(text, results_dir(args.cases_dir)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
