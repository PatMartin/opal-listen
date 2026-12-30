# Opal Listener CLI Reference

This is the command-oriented reference for the `opal` executable. All commands beginning
with `opal listen` use the listener REST API. Start the server with
`python -m opal_listener` or `opal listen service start`, then run
`opal listen pipeline status` to verify connectivity.

For installation and first-run setup, see [QUICKSTART.md](QUICKSTART.md). For operational
examples, see [RECIPES.md](RECIPES.md) and [COOKBOOK.md](COOKBOOK.md).

## Invocation

```bash
opal listen [GLOBAL OPTIONS] COMMAND [ARGS] [OPTIONS]
python -m opal_listener.cli listen [GLOBAL OPTIONS] COMMAND [ARGS] [OPTIONS]
```

Global options must appear immediately after `listen`:

| Option | Default | Purpose |
|---|---|---|
| `--api-url URL` | `OPAL_LISTEN_API_URL`, or `http://localhost:42001` | REST API base URL |
| `--json` | off | Print JSON instead of human-readable tables |
| `--timeout SECONDS` | `60` | HTTP request timeout |
| `--env-file FILE` | `./.env` | Load a different dotenv file |
| `--no-env-file` | off | Disable dotenv loading |

```bash
opal listen --api-url http://127.0.0.1:42001 --json pipeline status
opal listen --timeout 10 wakeword list
```

Use `--help` at any level:

```bash
opal listen --help
opal listen intent --help
opal listen intent add --help
```

Use `opal listen tree` for a live command tree, or `opal listen tree --ascii` for
logs and non-UTF-8 terminals.

## Command tree

```text
opal listen
├── gui [--print]
├── tree [--ascii]
├── wakeword
│   ├── list
│   ├── show WAKEWORD
│   ├── add NAME [--threshold FLOAT] [--enabled|--disabled]
│   ├── update WAKEWORD [--name NAME] [--threshold FLOAT] [--enabled|--disabled]
│   └── remove WAKEWORD
├── intent
│   ├── list
│   ├── show INTENT
│   ├── add NAME [--description TEXT] [--threshold FLOAT] [--enabled|--disabled] [--phrase TEXT]...
│   ├── update INTENT [--name NAME] [--description TEXT] [--threshold FLOAT] [--enabled|--disabled]
│   └── remove INTENT
├── phrase
│   ├── list INTENT
│   ├── add INTENT PHRASE
│   └── remove INTENT PHRASE_OR_ID
├── slot
│   ├── list
│   ├── show SLOT
│   ├── add NAME [--type list|number|text] [--description TEXT] [--value VALUE]...
│   ├── update SLOT [--name NAME] [--type TYPE] [--description TEXT]
│   ├── remove SLOT
│   ├── value
│   │   ├── list SLOT
│   │   ├── add SLOT VALUE [--alias ALIAS]...
│   │   ├── show SLOT VALUE
│   │   └── remove SLOT VALUE
│   └── alias
│       ├── list SLOT VALUE
│       ├── add SLOT VALUE ALIAS
│       ├── show SLOT VALUE ALIAS
│       └── remove SLOT VALUE ALIAS
├── profile
│   ├── list
│   ├── show PROFILE
│   ├── add [NAME] [--in FILE] [--shared FILE] [--module FILE] [--name NAME] [--description TEXT]
│   │         [--is-active|--no-is-active] [--activate] [--wakeword NAME]...
│   │         [--threshold KEY=VALUE]... [--vad KEY=VALUE]... [--intent NAME]... [--slot NAME]... [--model KEY=VALUE]...
│   ├── update PROFILE [--in FILE] [--shared FILE] [--module FILE] [--name NAME] [--description TEXT]
│   │                  [--is-active|--no-is-active] [--wakeword NAME]... [--threshold KEY=VALUE]...
│   │                  [--vad KEY=VALUE]... [--intent NAME]... [--slot NAME]... [--model KEY=VALUE]...
│   ├── activate PROFILE
│   └── remove PROFILE
├── test
│   ├── text TEXT [--save|--no-save] [--expect-intent INTENT] [--verbose]
│   ├── audio WAV [--save|--no-save] [--require-wakeword] [--expect-intent INTENT] [--verbose]
│   ├── listen [--count COUNT] [--duration SECONDS] [--start|--no-start] [--verbose]
│   └── reaction [--text TEXT|--payload JSON_OR_YAML|--file FILE] [--execute]
├── pipeline
│   ├── start
│   ├── stop
│   └── status
├── failed
│   ├── list [--reviewed|--unreviewed] [--limit COUNT]
│   ├── show FAILED_UTTERANCE_ID
│   ├── add TRANSCRIPT [--expected-intent INTENT] [--notes TEXT] [--log-id ID]
│   ├── update FAILED_UTTERANCE_ID [--expected-intent INTENT] [--notes TEXT] [--reviewed|--unreviewed]
│   └── remove FAILED_UTTERANCE_ID
├── reaction
│   ├── path
│   ├── list
│   ├── show NAME
│   ├── add NAME --run COMMAND [--cond CONDITION]... [--timeout SECONDS] [--cwd DIRECTORY] [--env KEY=VALUE]... [--enabled|--disabled]
│   ├── update NAME [--name NAME] [--cond CONDITION]... [--clear-conditions] [--run COMMAND]...
│   │               [--timeout SECONDS] [--cwd DIRECTORY] [--env KEY=VALUE]... [--enabled|--disabled]
│   ├── remove NAME
│   ├── enable NAME
│   ├── disable NAME
│   └── log [--limit COUNT]
├── record [--out FILE] [--duration SECONDS] [--silence SECONDS]
├── transcribe
│   ├── audio --in FILE [--out FILE] [--engine vosk|whisper]
│   └── mic [--out FILE] [--duration SECONDS] [--silence SECONDS] [--engine vosk|whisper]
├── config
│   ├── save [--out FILE]
│   ├── load [--in FILE] [--yes]
│   ├── validate [--in FILE]
│   └── setting
│       ├── list
│       ├── show --name NAME
│       ├── set --name NAME --value VALUE
│       └── remove --name NAME
└── service
    ├── start [--host HOST] [--port PORT] [--data-dir DIRECTORY] [--append] [--log-level LEVEL]
    ├── stop
    ├── log [--lines COUNT]
    └── perf
        ├── last
        ├── summary [--limit COUNT]
        └── history [--limit COUNT]
```

## Shared conventions

Most catalog resources accept either a name or numeric ID. Phrases accept phrase text or ID;
slot values accept value text or ID; aliases accept alias text or ID.

```bash
opal listen intent show get_time
opal listen intent show 5
opal listen phrase remove test_intent "Test intent one"
opal listen slot value remove room_name living_room
```

List and show commands print tables or key/value views. Mutations print a confirmation.
Add `opal listen --json ...` to print raw JSON; global flags must precede the subcommand.

Boolean commands use paired flags such as `--enabled/--disabled`, `--save/--no-save`,
`--reviewed/--unreviewed`, and `--start/--no-start`.

## Resource commands

### Wakewords

| Command | Purpose |
|---|---|
| `opal listen wakeword list` | List wakewords |
| `opal listen wakeword show WAKEWORD` | Show one wakeword |
| `opal listen wakeword add NAME [--threshold F] [--enabled/--disabled]` | Add a wakeword |
| `opal listen wakeword update WAKEWORD [--name NAME] [--threshold F] [--enabled/--disabled]` | Update a wakeword |
| `opal listen wakeword remove WAKEWORD` | Remove a wakeword |

### Intents and phrases

| Command | Purpose |
|---|---|
| `opal listen intent list` | List intents |
| `opal listen intent show INTENT` | Show an intent and phrases |
| `opal listen intent add NAME [--description TEXT] [--threshold F] [--phrase TEXT]...` | Add an intent |
| `opal listen intent update INTENT [--name NAME] [--description TEXT] [--threshold F] [--enabled/--disabled]` | Update an intent |
| `opal listen intent remove INTENT` | Remove an intent and its phrases |
| `opal listen phrase list INTENT` | List training phrases |
| `opal listen phrase add INTENT PHRASE` | Add a training phrase |
| `opal listen phrase remove INTENT PHRASE_OR_ID` | Remove a training phrase |

Phrase templates support literals, `[optional words]`, `(alternative | choices)`,
and `{slot_name}` placeholders.

### Slots

| Command | Purpose |
|---|---|
| `opal listen slot list` | List slots and values |
| `opal listen slot show SLOT` | Show a slot |
| `opal listen slot add NAME [--type list\|number\|text] [--description TEXT] [--value VALUE]...` | Add a slot |
| `opal listen slot update SLOT [--name NAME] [--type TYPE] [--description TEXT]` | Update a slot |
| `opal listen slot remove SLOT` | Remove a slot |
| `opal listen slot value list SLOT` | List values |
| `opal listen slot value add SLOT VALUE [--alias ALIAS]...` | Add a value and aliases |
| `opal listen slot value show SLOT VALUE` | Show a value |
| `opal listen slot value remove SLOT VALUE` | Remove a value |
| `opal listen slot alias list SLOT VALUE` | List aliases |
| `opal listen slot alias add SLOT VALUE ALIAS` | Add an alias |
| `opal listen slot alias show SLOT VALUE ALIAS` | Show an alias |
| `opal listen slot alias remove SLOT VALUE ALIAS` | Remove an alias |

### Profiles

Profiles contain shared values and an `opal-listen` module compartment:

```bash
opal listen profile add kitchen \
  --wakeword opal \
  --threshold wakeword=0.8 \
  --threshold intent=0.75 \
  --vad silence_end_ms=700 \
  --intent light_turn_on \
  --slot room_name \
  --model vosk_model=/models/vosk-model

opal listen profile list
opal listen profile show kitchen
opal listen profile activate kitchen
opal listen profile update kitchen --description "Kitchen profile"
opal listen profile remove kitchen
```

Portable profile documents and compartment patches can be loaded with `--in`, `--shared`,
and `--module`.

## Settings and configuration

```bash
opal listen config setting list
opal listen config setting show --name intent_dispatch
opal listen config setting set --name intent_dispatch --value local
opal listen config setting remove --name intent_dispatch
```

Configuration snapshots replace all persistent listener configuration atomically:

```bash
opal listen config save --out snapshot.json
opal listen config validate --in snapshot.json
opal listen config load --in snapshot.json
opal listen config load --yes
```

`config load` prompts unless `--yes` is supplied.

## Testing recognition

```bash
opal listen test text "opal hello"
opal listen test text "opal hello" --expect-intent hello_opal --verbose
opal listen test audio /path/to/sample.wav --require-wakeword
opal listen test listen --count 5
opal listen test listen --duration 30 --no-start
```

`test text` sends text through normalization and intent matching. `test audio` runs a
16-bit PCM WAV through the recognition pipeline. `test listen` streams live recognition
events and starts the pipeline by default.

## Recording

```bash
opal listen record
opal listen record --out name.wav --duration 60
opal listen record --silence 2
```

Records this machine's default microphone to a 16 kHz mono 16-bit WAV (by default 10 seconds
to `output.wav`, overwriting it). No server is needed. `--silence N` instead records until `N`
seconds of quiet follow your speech, and trims the silence from both ends. See
[the CLI guide](CLI.md#record-microphone-to-a-wav-file).

## Transcription

```bash
opal listen transcribe audio --in /path/to/sample.wav --out sample.txt
opal listen transcribe mic --duration 60 --engine whisper
```

Speech-to-text only (no wakeword or intents). The default output is
`out.YYYY-MM-DD_HH-MM-SS.txt`; `mic` records 30 seconds from this machine's default
microphone. Whisper uses an NVIDIA GPU when usable (`whisper_model`, `whisper_device`
settings). See [the CLI guide](CLI.md#transcribe-speech-to-text-to-a-file).

## Intent reactions

Reactions are stored in the local `reactions.yaml` file and hot-reloaded by the service.
Each reaction must have at least one `--run` command.

```bash
opal listen reaction add hello_opal_banner \
  --cond "intent_name eq hello_opal" \
  --run "$HOME/bin/hello_opal.sh"

opal listen reaction list
opal listen reaction show hello_opal_banner
opal listen reaction disable hello_opal_banner
opal listen reaction enable hello_opal_banner
opal listen reaction log --limit 20
opal listen reaction path
```

Dry-run a reaction against text or an explicit payload:

```bash
opal listen test reaction --text "opal hello"
opal listen test reaction --payload '{"intent_name":"hello_opal","slot_values":{}}'
opal listen test reaction --file recognition-result.yaml --execute
```

Exactly one of `--text`, `--payload`, or `--file` is required. `--execute` actually runs
matching commands; otherwise the command is a dry run.

Condition syntax is `path operator [value]`. Available operators are
`eq`, `ne`, `gt`, `gte`, `lt`, `lte`, `in`, `not_in`, `exists`, and `contains`.

## Pipeline and service

```bash
opal listen pipeline start
opal listen pipeline status
opal listen pipeline stop

opal listen service start --port 42001 --log-level INFO
opal listen service log --lines 50
opal listen service stop

opal listen gui
opal listen gui --print
```

Performance commands:

```bash
opal listen service perf last
opal listen service perf summary --limit 100
opal listen service perf history --limit 100
```

## Failed utterances

```bash
opal listen failed list
opal listen failed list --unreviewed --limit 20
opal listen failed show FAILED_UTTERANCE_ID
opal listen failed add "turn on the ceiling lamp" --expected-intent light_turn_on --notes "room not recognized"
opal listen failed update FAILED_UTTERANCE_ID --reviewed --notes "Training added"
opal listen failed remove FAILED_UTTERANCE_ID
```

## Output and exit codes

- Exit `0`: success
- Exit `1`: API, validation, connection, expectation, or confirmation error
- Exit `2`: invalid CLI usage or argument

Passing `--json` prints raw JSON responses and is suitable for scripts. The server's
`X-Opal-Transaction-Id` and `X-Opal-Request-Id` headers are useful for correlating API
and log activity.
