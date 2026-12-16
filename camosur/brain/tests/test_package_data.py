import tomllib
from pathlib import Path

ROOT = Path(__file__).parents[3]
SHIPPED = tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]["setuptools"][
    "package-data"
]


def test_wheel_ships_the_assets():
    assert {
        "persona.example.toml",
        "west_marches/web/*",
        "web/files/*",
        "review/web/*",
    } <= set(SHIPPED["camosur.brain"])
    assert "camosur.example.toml" in SHIPPED["camosur.runner"]


def test_every_package_data_glob_matches_a_file():
    for package, globs in SHIPPED.items():
        folder = ROOT.joinpath(*package.split("."))
        for pattern in globs:
            assert list(folder.glob(pattern)), f"{package}: {pattern}"
