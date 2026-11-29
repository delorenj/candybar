#!/usr/bin/env bash
# AD-22: use the production manifest loader, not a textual name approximation.
# Dependencies come from `uv sync --frozen` (also run before this gate in CI).
set -euo pipefail
script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
exec "$script_dir/../.venv/bin/python" "$script_dir/check-watchdog-not-a-candybar.py" "$@"
