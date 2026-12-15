#!/usr/bin/env bash
# Local and CI validation share one entry point.
# Usage: ./check.sh [--render] | --focus SELECTOR... | --suite AREA... --level LEVEL
set -e
cd "$(dirname "$0")"
for option in "$@"; do
  case "$option" in
    --focus|--suite|--list-suites|--plan)
      exec ./.venv/bin/python scripts/check_tests.py "$@" ;;
  esac
done
exec ./.venv/bin/python scripts/validation.py "$@"
