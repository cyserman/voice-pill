#!/usr/bin/env bash
# Voice Pill Startup Wrapper
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Source local .env if present
if [ -f "$DIR/.env" ]; then
    set -a
    # shellcheck source=/dev/null
    source "$DIR/.env"
    set +a
fi

exec "$DIR/venv/bin/python3" "$DIR/voice_pill.py"
