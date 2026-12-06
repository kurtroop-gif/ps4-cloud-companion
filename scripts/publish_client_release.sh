#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
exec "${PYTHON:-python3}" scripts/publish_client_release.py "$@"
