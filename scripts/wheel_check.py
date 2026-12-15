"""Loads a starter camosur.toml and imports every module of the installed wheel."""

import importlib
import importlib.metadata
import pkgutil
import sys

PACKAGES = ("camosur",)
# AWS code by purpose; the openai extra installs no boto3.
NEEDS_BOTO = ("camosur.brain.bedrock_proxy", "camosur.brain.evals")


def top_level_names() -> set[str]:
    return {
        name
        for name, owners in importlib.metadata.packages_distributions().items()
        if "camosur" in owners
    }


def module_names():
    for package in PACKAGES:
        yield package
        path = importlib.import_module(package).__path__
        for found in pkgutil.walk_packages(path, f"{package}."):
            yield found.name


def checked(name: str) -> bool:
    return not any(name == p or name.startswith(f"{p}.") for p in NEEDS_BOTO)


def main(config: str) -> None:
    from camosur.runner.config import Options, Probes, load

    names = top_level_names()
    if names != {"camosur"}:
        sys.exit(
            f"the wheel installs top-level packages {sorted(names)}, not only camosur"
        )

    load(config, Options(probes=Probes(env={"OPENAI_API_KEY": "unused"})))
    for name in filter(checked, module_names()):
        importlib.import_module(name)


if __name__ == "__main__":
    main(sys.argv[1])
