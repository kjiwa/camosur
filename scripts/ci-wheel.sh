#!/bin/sh
# Usage: ci-wheel.sh [<distdir>]
# Installs the wheel with the openai extra into a fresh venv and checks it. The
# wheel is the one in <distdir>, else one built from a copy of the checkout.
# margrave comes from the index, or from the directories of PIP_FIND_LINKS.
set -eu

readonly PROGRAM="${0##*/}"
SCRIPT_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
readonly SCRIPT_DIR
ROOT=$(CDPATH='' cd -- "$SCRIPT_DIR/.." && pwd)
readonly ROOT
WORK=''

_usage() {
  printf 'usage: %s [<distdir>]\n' "$PROGRAM" >&2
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

_require_wheel() {
  set -- "$1"/*.whl
  if [ ! -f "$1" ]; then
    printf '%s: no wheel at %s\n' "$PROGRAM" "$1" >&2
    exit 1
  fi
}

# The index still lists a file deleted without staging, which tar cannot read.
_list_sources() {
  _ls_files=$(git -C "$ROOT" ls-files --cached --others --exclude-standard) || exit 1
  while IFS= read -r _ls_file; do
    if [ -e "$ROOT/$_ls_file" ] || [ -L "$ROOT/$_ls_file" ]; then
      printf '%s\n' "$_ls_file"
    fi
  done <<EOF
$_ls_files
EOF
}

# Keeps build/ and egg-info out of the checkout, and stale ones out of the build.
_copy_sources() {
  _list_sources >"$WORK/sources"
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
  set -- "$1"/*.whl
  "$WORK/venv/bin/python" -I -m pip install --quiet "$1[openai]"
  "$WORK/venv/bin/camosur" init --dir "$WORK/run"
  "$WORK/venv/bin/python" -I "$SCRIPT_DIR/wheel_check.py" "$WORK/run/camosur.toml"
}

main() {
  if [ "$#" -gt 1 ]; then
    _usage
    exit 2
  fi
  _require_tools python3
  if [ "$#" -eq 1 ]; then
    _require_wheel "$1"
  else
    _require_tools git tar
  fi
  trap '_cleanup' EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM
  WORK=$(mktemp -d "${TMPDIR:-/tmp}/ci-wheel.XXXXXX")

  if [ "$#" -eq 1 ]; then
    _check_wheel "$1"
  else
    _copy_sources
    _build
    _check_wheel "$WORK/dist"
  fi
}

main "$@"
