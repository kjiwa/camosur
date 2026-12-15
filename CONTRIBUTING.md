# Contributing

## Setup and checks

```sh
python3.13 -m venv .venv
. .venv/bin/activate
pip install -r requirements-dev.txt
pytest
pre-commit install
pre-commit run --all-files
```

`pre-commit install` also installs a pre-push hook that scans the tree and history for private strings. Set `PRIVACY_DENYLIST_FILE` to a file with one fixed string per line (blank and `#` lines are ignored); the hook blocks a push when it is unset, when the file lists no string, or on a match. It needs pre-commit 4.4.0 or later.

The pages' scripts have their own checks, with the Node version in `web/.nvmrc`:

```sh
cd web
npm ci
npm run lint
```

`camosur/irc/` must stay standard-library-only (a test enforces this boundary). Shell scripts are POSIX `sh` (`shellcheck -s sh`). A bug fix should include a test for the defect class, not only the reported instance.

## Plugins

[margrave](https://github.com/kjiwa/margrave) is written against a camosur minor version. Within a minor version no name it imports from `camosur.brain` or `camosur.shared` changes; a release that changes one raises the minor version, and margrave follows.

## Scope

camosur is a single-maintainer project. Bug reports and focused fixes are welcome. Before opening a PR for a new feature or dependency, open an issue to align on scope.
