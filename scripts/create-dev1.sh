#!/usr/bin/env bash

####
##  DIY ALEXA
####
clear
echo "Clearing old configuration..."
opal listen config load --in empty.json --yes

opal listen wakeword add opal
opal listen wakeword list
opal listen slot add llm_slot --type list \
  --description "List of LLMs" \
  --value "gemma" \
  --value "opal" \
  --value "llama" \
  --value "qwen" \
  --value "trump" \
  --value "pat" \
  --value "hal"
opal listen slot list

opal listen intent add ask_llm \
  --description "Ask an LLM a question." \
  --threshold 0.7 \
  --phrase "ask {llm_slot}"
opal listen intent list
