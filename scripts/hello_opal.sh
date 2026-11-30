#!/usr/bin/env bash
# Reaction for the hello_opal intent: speak a greeting via OPAL Say.
# Tries the standalone opal-say service first, then the ASGI mount under the
# listen service; falls back to a local eSpeak binary. The match-result JSON
# arrives on stdin and is drained/ignored. Runs in the foreground so the
# reaction journal records the real exit code and output.
set -euo pipefail

echo "hello_opal: starting"

TEXT="Hello! My name is Opal."

cat >/dev/null &   # drain the match-result JSON on stdin (unused)

export OPAL_HOME="/home/pat/gh/opal"
source "${OPAL_HOME}/opal-say/.venv/bin/activate"
opal say voice list
opal say generate --voice kokoro-am-echo "Hello there from OPAL script.sh" --play
