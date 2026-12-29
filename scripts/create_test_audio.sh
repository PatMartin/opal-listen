#!/usr/bin/env bash

set -euo pipefail

export OPAL_HOME="/home/pat/gh/opal"
source "${OPAL_HOME}/opal-say/.venv/bin/activate"

opal say generate \
  --voice kokoro-bf-isabella \
  --output cmd_opal_hello.wav \
  "... opal, hello"

opal say generate \
  --voice kokoro-bf-isabella \
  --output cmd_open_bashtop.wav \
  "... opal, open bashtop"

opal say generate \
  --voice kokoro-bf-isabella \
  --output cmd_close_bashtop.wav \
  "... opal, close bashtop"