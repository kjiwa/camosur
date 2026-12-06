"""Imports every module with boto3 and botocore absent; prints each that cannot."""

import importlib
import pkgutil
import sys
from pathlib import Path

ROOT = Path(__file__).parents[2]
PACKAGES = ("brain", "relay", "runner", "shared")
# Modules that are AWS code by purpose.
NEEDS_BOTO = ("brain.bedrock_proxy", "brain.evals")


def module_names():
    for package in PACKAGES:
        yield package
        for found in pkgutil.walk_packages([str(ROOT / package)], f"{package}."):
            yield found.name


def checked(name: str) -> bool:
    if "tests" in name.split("."):
        return False
    return not any(name == p or name.startswith(f"{p}.") for p in NEEDS_BOTO)


def main() -> int:
    sys.modules["boto3"] = sys.modules["botocore"] = None
    failed = []
    for name in filter(checked, module_names()):
        try:
            importlib.import_module(name)
        except ImportError as error:
            failed.append(f"{name}: {error}")
    print("\n".join(failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
