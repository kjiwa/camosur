# Contributing

## Setup and checks

```sh
python3.13 -m venv .venv
. .venv/bin/activate
pip install -r requirements-dev.txt
pytest
pre-commit run --all-files
```

`camosur/irc/` must stay standard-library-only (a test enforces this boundary). Shell scripts are POSIX `sh` (`shellcheck -s sh`). A bug fix should include a test for the defect class, not only the reported instance.

## Scope

camosur is a single-maintainer project. Bug reports and focused fixes are welcome. Before opening a PR for a new feature or dependency, open an issue to align on scope.
