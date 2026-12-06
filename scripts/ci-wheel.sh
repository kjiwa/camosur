#!/bin/sh
# Usage: ci-wheel.sh [<outdir>]
# Builds the distributions from a copy of the checkout, installs the wheel with
# the openai extra into a fresh venv and checks it. The checked distributions
# are copied into <outdir>.
set -eu

readonly PROGRAM="${0##*/}"
SCRIPT_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
readonly SCRIPT_DIR
ROOT=$(CDPATH='' cd -- "$SCRIPT_DIR/.." && pwd)
readonly ROOT
WORK=''

_usage() {
  printf 'usage: %s [<outdir>]\n' "$PROGRAM" >&2
}

_require_tools() {
  for _rt_tool in "$@"; do
    if ! command -v "$_rt_tool" >/dev/null 2>&1; then
      printf '%s: %s is required but not installed\n' "$PROGRAM" "$_rt_tool" >&2
      exit 1
    fi
  done
}

_cleanup() {
  [ -z "$WORK" ] || rm -rf "$WORK"
}

# Keeps build/ and egg-info out of the checkout, and stale ones out of the build.
_copy_sources() {
  git -C "$ROOT" ls-files --cached --others --exclude-standard >"$WORK/sources"
  tar -C "$ROOT" -cf "$WORK/sources.tar" -T "$WORK/sources"
  mkdir "$WORK/src"
  tar -C "$WORK/src" -xf "$WORK/sources.tar"
}

# --no-isolation builds with the hash-pinned backend, not a freshly resolved one.
_build() {
  python3 -I -m venv "$WORK/build-venv"
  "$WORK/build-venv/bin/python" -I -m pip install --quiet --require-hashes \
    -r "$ROOT/requirements-release.txt"
  "$WORK/build-venv/bin/python" -I -m build --no-isolation \
    --outdir "$WORK/dist" "$WORK/src"
}

# -I keeps the checkout off the path, so imports resolve to the installed wheel.
_check_wheel() {
  python3 -I -m venv "$WORK/venv"
  set -- "$WORK"/dist/*.whl
  "$WORK/venv/bin/python" -I -m pip install --quiet "$1[openai]"
  "$WORK/venv/bin/camosur" init --dir "$WORK/run"
  "$WORK/venv/bin/python" -I "$SCRIPT_DIR/wheel_check.py" "$WORK/run/camosur.toml"
}

_copy_dists() {
  mkdir -p "$1"
  cp "$WORK"/dist/* "$1"/
}

main() {
  if [ "$#" -gt 1 ]; then
    _usage
    exit 2
  fi
  _require_tools git tar python3
  trap '_cleanup' EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM
  WORK=$(mktemp -d "${TMPDIR:-/tmp}/ci-wheel.XXXXXX")

  _copy_sources
  _build
  _check_wheel
  if [ "$#" -eq 1 ]; then
    _copy_dists "$1"
  fi
}

main "$@"
