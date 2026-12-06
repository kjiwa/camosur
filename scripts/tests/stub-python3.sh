#!/bin/sh
# Stands in for python3, a venv's python and its camosur in test_ci_wheel.py.
set -eu

_make_venv() {
  mkdir -p "$1/bin"
  cp "$0" "$1/bin/python"
  cp "$0" "$1/bin/camosur"
}

_make_dists() {
  mkdir -p "$1"
  : >"$1/camosur-0-py3-none-any.whl"
  : >"$1/camosur-0.tar.gz"
}

main() {
  printf '%s\n' "$*" >>"$STUB_LOG"
  case "$*" in
  "-I -m venv "*) _make_venv "$4" ;;
  "-I -m build "*) _make_dists "$6" ;;
  *wheel_check.py*) exit "${STUB_CHECK_STATUS:-0}" ;;
  esac
}

main "$@"
