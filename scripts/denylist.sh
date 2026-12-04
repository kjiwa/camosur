#!/bin/sh
# Usage: denylist.sh [--history] <list> [<pathspec>...]
# <list> holds one fixed string per line; blank and "#" lines are ignored.
# Exits 0 when clean, 1 on hits, 2 on error. Matched text is never printed.
set -eu

# Stripped from a line before matching, so the owner's public GitHub path is not a hit.
readonly OWNER_REF='kjiwa/'

die() {
  printf 'denylist: %s\n' "$1" >&2
  exit 2
}

write_patterns() {
  [ -r "$1" ] || die "cannot read list: $1"
  _write_patterns_status=0
  sed 's/[[:space:]]*$//' "$1" |
    grep -v '^[[:space:]]*\(#.*\)\{0,1\}$' >"$WORK_DIR/patterns" ||
    _write_patterns_status=$?
  [ "$_write_patterns_status" -eq 0 ] || die "no patterns in list: $1"
}

# Reads "<path>:<line>:<text>" (tree) or "\001<hash>"-delimited log (history).
report() {
  awk -v history="$1" -v ref="$OWNER_REF" -v list="$WORK_DIR/patterns" '
    BEGIN {
      while ((getline pattern < list) > 0) patterns[++count] = tolower(pattern)
    }
    function listed(text, i) {
      gsub("github[.]com[/:]" ref, " ", text)
      gsub("(^[+-]?|[ \t\"`(\047<=[])" ref, " ", text)
      text = tolower(text)
      for (i = 1; i <= count; i++)
        if (index(text, patterns[i])) return 1
      return 0
    }
    function emit(location) {
      print location
      found = 1
    }
    history && /^\001/ { commit = substr($0, 2); in_diff = 0; next }
    history && /^diff --git / { in_diff = 1 }
    history && !in_diff && /^[Cc]o-authored-by: [^<>]+ <[^<>@]+@users\.noreply\.github\.com>$/ { next }
    history {
      if (!(commit in seen) && listed($0)) { seen[commit] = 1; emit(commit) }
      next
    }
    match($0, /:[0-9]+:/) {
      if (listed(substr($0, RSTART + RLENGTH)))
        emit(substr($0, 1, RSTART + RLENGTH - 2))
    }
    END { exit found ? 1 : 0 }
  ' "$2"
}

require_tracked() {
  [ "$#" -eq 0 ] || git ls-files --error-unmatch -- "$@" >/dev/null 2>&1 ||
    die 'a pathspec matches no tracked file, or not a git repository'
}

# A listed string in a file name is reported as line 0.
scan_tree() {
  _scan_tree_status=0
  git -c core.quotePath=false grep --no-color -n -a -i -F \
    -f "$WORK_DIR/patterns" -- "$@" >"$WORK_DIR/matches" ||
    _scan_tree_status=$?
  [ "$_scan_tree_status" -le 1 ] || die 'git grep failed'
  git -c core.quotePath=false ls-files -- "$@" >"$WORK_DIR/names" ||
    die 'git ls-files failed'
  awk '{ print $0 ":0:" $0 }' "$WORK_DIR/names" >>"$WORK_DIR/matches"
  report 0 "$WORK_DIR/matches"
}

# Author fields are left out: only messages and diffs are scanned.
scan_history() {
  git -c core.quotePath=false log -p -m --no-color --no-ext-diff --text \
    --format='%x01%H%n%B' -- "$@" >"$WORK_DIR/log" || die 'git log failed'
  report 1 "$WORK_DIR/log"
}

main() {
  _main_history=0
  if [ "${1:-}" = '--history' ]; then
    _main_history=1
    shift
  fi
  [ "$#" -ge 1 ] || die 'usage: denylist.sh [--history] <list> [<pathspec>...]'

  WORK_DIR=$(mktemp -d "${TMPDIR:-/tmp}/denylist.XXXXXX") || die 'mktemp failed'
  readonly WORK_DIR
  trap 'rm -rf "$WORK_DIR"' EXIT
  trap 'exit 2' HUP INT TERM
  export LC_ALL=C
  write_patterns "$1"
  shift
  require_tracked "$@"

  _main_status=0
  # awk exits 2 on its own failures, which passes through as an error.
  if [ "$_main_history" -eq 1 ]; then
    scan_history "$@" || _main_status=$?
  else
    scan_tree "$@" || _main_status=$?
  fi
  exit "$_main_status"
}

main "$@"
