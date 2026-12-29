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

## Record audio

```bash
opal listen record                                 # 10 seconds to output.wav
opal listen record --out name.wav --duration 60
```

This records the default microphone of the machine you type on, as a 16 kHz mono
WAV. No server is needed, Ctrl-C keeps what was captured, and an existing file is
overwritten.

## Check "hello_opal" with your own voice

Say "opal, hello" while this records. The second command exits 1 if the recording
does not trigger the intent. It runs no reaction, so it is safe to repeat.

```bash
opal listen record --out hello.wav --duration 4
opal listen test audio hello.wav --require-wakeword --expect-intent hello_opal
```

## Turn speech into text

`transcribe` is free-form dictation: no wakeword or intents, and nothing is logged.
The text is printed and saved to `--out`, by default `out.<date>_<time>.txt`.

```bash
opal listen transcribe audio --in hello.wav --out hello.txt
opal listen transcribe mic                         # 30 seconds
opal listen transcribe mic --duration 120 --out memo.txt
```

Input files must be 16-bit PCM WAV. Convert anything else with `ffmpeg`:

```bash
ffmpeg -i memo.mp3 -ar 16000 -ac 1 -c:a pcm_s16le memo.wav
opal listen transcribe audio --in memo.wav
```

## More accurate transcripts with Whisper

Install the extra into the server's virtual environment and restart the server.
Whisper then uses an NVIDIA GPU when one is usable.

```bash
pip install -e ".[whisper]"
opal listen config setting set --name whisper_model --value small.en
opal listen transcribe audio --in memo.wav --engine whisper
```

To dictate a note by voice command, see
[Cookbook recipe 46](COOKBOOK.md#46-computer-take-a-note).

