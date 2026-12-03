"""Migrates legacy SQLite state to scoped keys (atomic and idempotent).

Usage: python -m scripts.migrate_state --db camosur.db [--networks efnet,tilde] [--default-network efnet] [--dry-run]
"""

import argparse
import sys
from pathlib import Path

from shared.migrate import migrate
from shared.sqlite import Db


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="python -m scripts.migrate_state",
        description="Migrate legacy camosur SQLite keys to scoped keys.",
    )
    ap.add_argument("--db", default="camosur.db", help="SQLite database path")
    ap.add_argument(
        "--networks",
        default="efnet",
        help="Comma-separated configured networks (default: efnet)",
    )
    ap.add_argument(
        "--default-network",
        default="efnet",
        help="Default network for unscoped legacy keys (default: efnet)",
    )
    ap.add_argument(
        "--dry-run",
        action="store_true",
        help="Report counts without modifying the database",
    )
    return ap


def main(argv: list[str]) -> int:
    args = parser().parse_args(argv[1:])
    if not Path(args.db).is_file():
        print(f"migrate_state: {args.db} not found", file=sys.stderr)
        return 1
    networks = tuple(n.strip() for n in args.networks.split(",") if n.strip())
    db = Db(args.db)
    report = migrate(
        db,
        networks=networks,
        default_network=args.default_network,
        dry_run=args.dry_run,
    )
    mode = "dry-run" if args.dry_run else "migrated"
    print(
        f"{mode}: state={report.state_split} channels={report.channels_moved} "
        f"locks={report.locks_moved} ctcp={report.ctcp_moved} seen={report.seen_moved}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
