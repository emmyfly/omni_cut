#!/usr/bin/env bash
# Regenerates constraints.txt: the exact version of every Python dependency we have tested.
#
# This is a deliberate UPGRADE. It installs the newest versions allowed by the requirements files into a
# clean environment and records them. Afterwards:
#   1. run the full test suite with the new versions:  python -m pytest apps
#   2. review the diff:                                 git diff constraints.txt
#   3. commit constraints.txt together with any code changes the upgrade needed.
set -euo pipefail

cd "$(dirname "$0")/.."
command -v uv >/dev/null 2>&1 || { echo "uv is required: https://docs.astral.sh/uv/"; exit 1; }

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

uv venv --python 3.12 "$tmp/venv" -q
VIRTUAL_ENV="$tmp/venv" uv pip install -q -r apps/api/requirements.txt -r apps/worker/requirements.txt
VIRTUAL_ENV="$tmp/venv" uv pip check

{
  grep '^#' constraints.txt
  VIRTUAL_ENV="$tmp/venv" uv pip freeze | sort -f
} > "$tmp/constraints.new"
mv "$tmp/constraints.new" constraints.txt

echo "constraints.txt updated. Run the test suite before committing."
