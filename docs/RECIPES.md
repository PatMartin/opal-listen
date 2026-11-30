# RECIPES

## Giving OPAL a name

Create a new wakeword "opal" with a 70% threshold

```bash
opal listen wakeword add opal --threshold 0.7
opal listen wakeword list
```

## Create the "hello_opal" intent

The wakeword is `opal`; the intent phrase contains only the utterance `hello`.
Test the complete input to confirm the wakeword is stripped before matching.

```bash
opal listen intent add hello_opal \
  --description "Say hello to OPAL" \
  --phrase "hello"
# Test the intent
opal listen test text "opal hello" --expect-intent hello_opal
```

## Run a shell action when "hello_opal" matches

This creates a script that starts Bash to run `banner HELLO`, then arms a local
reaction for the `hello_opal` intent. The `banner` command must be installed and
available on the service's `PATH`. Setting dispatch to `local` enables reactions
for matched intents.

```bash
mkdir -p "$HOME/bin"
cat > "$HOME/bin/hello_opal.sh" <<'BASH'
#!/usr/bin/env bash
exec bash -c 'banner HELLO'
BASH
chmod +x "$HOME/bin/hello_opal.sh"

opal listen reaction add hello_opal_banner \
  --cond "intent_name eq hello_opal" \
  --run "$HOME/bin/hello_opal.sh"
opal listen config setting set --name intent_dispatch --value local
opal listen test reaction --text "opal hello"
```

The final command reports whether the reaction would fire for that text. Speak
the wakeword and utterance into the live listener to execute it.

