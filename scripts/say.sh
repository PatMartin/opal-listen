#!/usr/bin/env bash

set -euo pipefail

export OPAL_HOME="/home/pat/gh/opal"
source "${OPAL_HOME}/opal-say/.venv/bin/activate"

#opal say generate --voice kokoro-af-alloy "${*}" --play
#opal say generate --voice kokoro-af-jessica "${*}" --play
opal say generate --voice kokoro-bf-isabella "${*}" --play
#opal say generate --voice kokoro-am-echo "${*}" --play
opal say generate \
  --voice kokoro-bf-isabella \
  --output output.wav \
  "${*}"

