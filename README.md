![OPAL Listen — local-first voice recognition for OPAL](opal-listen.png)

# OPAL Listen
### Give your projects ears. Keep the thinking—and the controls—yours.

**"Computer, turn on the kitchen lights."**

A few words can be an interface. OPAL Listen turns spoken language into **structured events your software can understand**. It hears a wakeword, turns sound into text, finds the intended command, and extracts useful details—like the room, temperature, or timer length.

No giant cloud dependency is required for basic recognition. It is **local-first**, designed for Linux and Raspberry Pi 5, built around [Vosk](https://alphacephei.com/vosk/) with optional [faster-whisper](https://github.com/SYSTRAN/faster-whisper) refinement.

~~~text
   🎤 Microphone / WAV / test text
                   │
                   ▼
           Wakeword detection
         "computer" — wake up!
                   │
                   ▼
      Speech-to-text (Vosk)
         [optional refinement]
                   │
                   ▼
        Intent + slot matching
     "turn on the kitchen lights"
                   │
        ┌──────────┴──────────┐
        ▼                     ▼
  intent_name:           slot_values:
  light_turn_on          room_name: kitchen
        │                     │
        └──────────┬──────────┘
                   ▼
         Local results + logs
                   │
         optional, disabled by
            default: publish
                   ▼
    OPAL Event → rules → actions
~~~

This is **the ears of [OPAL](https://github.com/PatMartin/opal)**. Pair it with [OPAL Event](https://github.com/PatMartin/opal-event) to turn recognized intents into automations; connect [OPAL Talk](https://github.com/PatMartin/opal-talk) to give those automations a voice. OPAL Listen recognizes the request—it does **not** switch a lamp on by itself.

### Why build voice interfaces this way?

- **Local by default.** Vosk runs speech recognition on your machine. A microphone and a model are enough to begin.
- **Wakeword-first live listening.** Commands are captured after a configured wakeword; multiple wakewords, confidence thresholds, and sound-alike distractors are supported.
- **Teach it plain-English phrases.** Map utterances to *intents*, then extract typed *slots*: `room_name=kitchen`, `temperature=21`, or `duration_minutes=5`.
- **Environment-aware.** Profiles can tune confidence, voice activity detection (VAD), vocabulary, and which commands are active in a kitchen, noisy room, or car.
- **Test before you trust.** Text tests, WAV fixtures, live microphone diagnostics, and recognition performance measurements are built in.
- **Record and transcribe.** `opal listen record` saves the microphone to a WAV; `opal listen transcribe` turns a file or the microphone into plain text, with Vosk or Whisper (on an NVIDIA GPU if you have one).
- **Improve from its mistakes.** Review failed utterances and turn a useful failure into a training phrase.
- **API first.** FastAPI serves the REST interface, Typer is its command-line client, and a single-page browser console talks to the same API.
- **Controlled event integration.** Real live-microphone matches can publish `opal.listen.intent.match` to OPAL Event. Event publication starts **disabled**, deliberately.

> **A useful distinction:** `test text` and `test audio` are *diagnostic tools*. They test recognition and can write local logs, but **do not publish external intent-match events**. Live microphone recognition publishes only when event publication is enabled, and even then delivery is best-effort.

## Installation

### 1. Get the source and dependencies

**Recommended:** Linux or Raspberry Pi OS (64-bit) with **Python 3.11–3.13** and a microphone if you want live audio. Text-only experiments don't need a microphone.

On Debian, Ubuntu, or Raspberry Pi OS, install the PortAudio runtime:

~~~bash
sudo apt update
sudo apt install -y libportaudio2

git clone https://github.com/PatMartin/opal-listen.git
cd opal-listen

python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
~~~

The install provides two entry points:

| Command | Purpose |
| --- | --- |
| `opal listen ...` | Typer CLI for recognition, catalogs, troubleshooting, and configuration |
| `opal-listen-svc` | FastAPI service and live listening engine |

You can also run the service with `python -m opal_listener`. Whisper (the optional second-pass refiner, and `transcribe --engine whisper`) needs an extra dependency:

~~~bash
pip install -e ".[dev,whisper]"
~~~

**Note:** The Python package name is `opal-listener`, the GitHub project is `opal-listen`, its CLI namespace is `opal listen`, and the installed service binary is `opal-listen-svc`.

### 2. Download a Vosk speech model

Choose an English Vosk model from the [official model catalog](https://alphacephei.com/vosk/models). The small US-English model, `vosk-model-small-en-us-0.15`, is a practical starting point for edge hardware. Download and extract it into a directory of your choice.

Point OPAL Listen at the **extracted model directory**, which should contain subdirectories such as `am/` and `conf/`:

~~~bash
export OPAL_LISTENER_VOSK_MODEL_PATH="$HOME/models/vosk-model-small-en-us-0.15"

# Confirm the model really is there:
ls "$OPAL_LISTENER_VOSK_MODEL_PATH"
~~~

The default model path in the code is machine-specific, so **set this variable** on a fresh installation.

### 3. Start the API service

~~~bash
opal-listen-svc
~~~

Keep it running. In another terminal, from the repository directory:

~~~bash
source .venv/bin/activate

opal listen pipeline status
~~~

On first start, the service migrates its SQLite database (by default `var/opal_listener.db`) and seeds the supplied YAML catalogs. You'll have `computer` and `opal` wakewords, lights/timer/temperature/time/cancel intents, room and numeric slots, and four sample profiles.

**Open in your browser:**

| Interface | Default URL |
| --- | --- |
| API | `http://127.0.0.1:42001` |
| Swagger UI | `http://127.0.0.1:42001/docs` |
| Built-in web console | `http://127.0.0.1:42001/ui/opal-listen.html` |

The application **binds loopback only by default** (`127.0.0.1`) and does not include API authentication. Set `OPAL_LISTENER_HOST=0.0.0.0` to expose it on all interfaces — do not expose the server to the public internet; use a trusted network and appropriate access controls.

### 4. Make your first recognition

~~~bash
# No microphone required: test the NLU side immediately.
opal listen test text "computer, turn on the kitchen light"

# Replay a real included WAV file through wakeword + STT + intent matching.
opal listen test audio \
  opal_listener/tests/audio/fixtures/golden_kitchen_light_on.wav \
  --require-wakeword

# Or listen to the microphone; Ctrl-C stops this CLI session.
opal listen test listen
~~~

A successful interpretation looks roughly like:

~~~json
{
  "wakeword": "computer",
  "transcript": "turn on the kitchen light",
  "intent_name": "light_turn_on",
  "slot_values": {
    "room_name": "kitchen"
  },
  "matched": true
}
~~~

Additional fields include confidence scores, normalized text, timing, and diagnostic details. Actual values depend on your audio and model.

Just want a recording, or the words as text?

~~~bash
opal listen record                              # 10 s of microphone to output.wav
opal listen transcribe audio --in output.wav    # text to out.<timestamp>.txt
opal listen transcribe mic --duration 60        # record and transcribe in one step
opal listen transcribe mic --silence 2          # ...until you stop talking
~~~

`record` needs no server. `transcribe` is free-form dictation: no wakeword or intents, and nothing is logged or published.

### Optional: Docker / Raspberry Pi deployment

The repo includes a multi-architecture Dockerfile and Compose configuration. From the repository root:

~~~bash
cd opal_listener
VOSK_MODELS_DIR="$HOME/models" docker compose up -d --build
~~~

Compose mounts models read-only, stores SQLite data in a named volume, and passes through `/dev/snd` for microphone access. Its default model directory is `/models/vosk-model-small-en-us-0.15`. On a host with a different audio group, supply `AUDIO_GID`. See [the quickstart](docs/QUICKSTART.md) for details.

## The complete Typer command tree

This is the **implemented** command tree, not a wish list. It follows the [actual CLI modules](opal_listener/cli/) and their [complete CLI reference](docs/CLI.md).

~~~text
opal
└── listen
    │  Global options (after "listen", before the subcommand):
    │  --api-url URL                 [env OPAL_LISTEN_API_URL; localhost:42001]
    │  --json                        raw JSON output
    │  --timeout SECONDS             HTTP timeout, default 60
    │
    ├── tree [--ascii]
    ├── gui
    ├── wakeword
    │   ├── list
    │   ├── show WAKEWORD
    │   ├── add NAME                 [--threshold FLOAT] [--enabled/--disabled]
    │   ├── update WAKEWORD          [--name NAME] [--threshold FLOAT]
    │   │                            [--enabled/--disabled]
    │   └── remove WAKEWORD
    │
    ├── intent
    │   ├── list
    │   ├── show INTENT
    │   ├── add NAME                 [--description TEXT] [--threshold FLOAT]
    │   │                            [--enabled/--disabled] [--phrase PHRASE]...
    │   ├── update INTENT            [--name NAME] [--description TEXT]
    │   │                            [--threshold FLOAT] [--enabled/--disabled]
    │   └── remove INTENT
    │
    ├── phrase
    │   ├── list INTENT
    │   ├── add INTENT PHRASE
    │   └── remove INTENT PHRASE_OR_ID
    │
    ├── slot
    │   ├── list
    │   ├── show SLOT
    │   ├── add NAME                 [--type list|number|text]
    │   │                            [--description TEXT] [--value VALUE]...
    │   ├── update SLOT              [--name NAME] [--type TYPE]
    │   │                            [--description TEXT]
    │   ├── remove SLOT
    │   ├── value
    │   │   ├── list SLOT
    │   │   ├── add SLOT VALUE       [--alias ALIAS]...
    │   │   ├── show SLOT VALUE
    │   │   └── remove SLOT VALUE
    │   └── alias
    │       ├── list SLOT VALUE
    │       ├── add SLOT VALUE ALIAS
    │       ├── show SLOT VALUE ALIAS
    │       └── remove SLOT VALUE ALIAS
    │
    ├── profile
    │   ├── list
    │   ├── show PROFILE
    │   ├── add NAME                 [--description TEXT] [--activate]
    │   │                            [--wakeword NAME]... [--threshold KEY=FLOAT]...
    │   │                            [--vad KEY=VALUE]... [--intent NAME]...
    │   │                            [--slot NAME]... [--model KEY=PATH]...
    │   ├── update PROFILE           [--name NAME] [--description TEXT]
    │   │                            [--wakeword NAME]... [--threshold KEY=FLOAT]...
    │   │                            [--vad KEY=VALUE]... [--intent NAME]...
    │   │                            [--slot NAME]... [--model KEY=PATH]...
    │   ├── activate PROFILE
    │   └── remove PROFILE
    │
    │
    ├── test
    │   ├── text TEXT                [--save/--no-save]
    │   │                            [--expect-intent NAME] [--verbose]
    │   ├── audio WAV                [--save/--no-save] [--require-wakeword]
    │   │                            [--expect-intent NAME] [--verbose]
    │   ├── listen                   [--count N] [--duration SECONDS]
    │   │                            [--start/--no-start] [--verbose]
    │   └── reaction                 [--text TEXT] [--payload JSON] [--execute]
    │
    ├── pipeline
    │   ├── start
    │   ├── stop
    │   └── status
    │
    ├── record                       [--out FILE] [--duration SECONDS] [--silence SECONDS]
    ├── transcribe
    │   ├── audio                    --in WAV [--out FILE] [--engine vosk|whisper]
    │   └── mic                      [--out FILE] [--duration SECONDS]
    │                                [--silence SECONDS] [--engine vosk|whisper]
    │
    ├── failed
    │   ├── list                     [--reviewed/--unreviewed]
    │   │                            [--limit N] [--offset N]
    │   ├── show ID
    │   ├── add TRANSCRIPT           [--expected-intent NAME] [--notes TEXT]
    │   │                            [--log-id ID]
    │   ├── update ID                [--expected-intent NAME] [--notes TEXT]
    │   │                            [--reviewed/--unreviewed]
    │   └── remove ID
    │
    ├── reaction
    │   ├── list
    │   ├── show NAME
    │   ├── add NAME                 [--cond EXPR]... [--run CMD]...
    │   │                            [--timeout SEC] [--cwd DIR] [--env K=V]...
    │   ├── update NAME              [--name NAME] [--cond EXPR]... [--run CMD]...
    │   ├── remove NAME
    │   ├── enable NAME
    │   ├── disable NAME
    │   ├── log [--limit N]
    │   └── path
    │
    ├── config
    │   ├── validate                 [--in FILE]
    │   ├── save                     [--out FILE]
    │   ├── load                     [--in FILE] [--yes]
    │   └── setting
    │       ├── list
    │       ├── show --name KEY
    │       ├── set --name KEY --value VALUE
    │       └── remove --name
    │
    └── service
        ├── health
        ├── start                    [--host H] [--port P] [--data-dir DIR]
        │                            [--append]
        ├── stop
        ├── log [--lines N]
        └── perf
            ├── last
            ├── summary              [--limit N]
            └── history              [--limit N] [--cursor TOKEN]
~~~

Try `opal listen --help`, `opal listen intent --help`, or `opal listen profile update --help` for Typer's option details and shell completion.

**Global flags go right after `listen`:** `opal listen --json intent list` is correct; `opal listen intent list --json` is not.

## In-depth CLI guide: make the microphone earn its keep

### The vocabulary: wakewords, intents, slots, profiles

| Concept | In human terms | Example |
| --- | --- | --- |
| **Wakeword** | "Start paying attention." | `computer`, `hey opal` |
| **Transcript** | "Here's what I heard." | `turn on the kitchen light` |
| **Intent** | "Here's what the person wants." | `light_turn_on` |
| **Slot** | "Here's the detail that makes it actionable." | `room_name=kitchen` |
| **Profile** | "Here's how to listen in this environment." | `noisy_room` |
| **Regression test** | "Never forget how to understand this phrase." | `lounge_on` |
| **Failed utterance** | "I didn't understand. Want to teach me?" | `switch the kitchen lamp on` |

Every command talks to the REST server. That keeps the server, web UI, and CLI working with one shared configuration.

### Use case 1: Make sure "computer" really means "computer"

Begin with wakewords. The built-in `computer` and `opal` wakewords are enabled after the first seed.

~~~bash
opal listen wakeword list
opal listen wakeword show computer

# Add another, but don't enable it until you're ready.
opal listen wakeword add "hey opal" --threshold 0.85 --disabled

# Test/tune a wakeword when you choose to enable it.
opal listen wakeword update "hey opal" --enabled --threshold 0.9

# See or adjust the sound-alike words that should NOT wake you.
opal listen config setting list
opal listen config setting set --name wakeword_distractors --value "commuter,compute,computing,commute"
~~~

**Why it matters:** The Vosk wakeword path uses a fast candidate detector and confirmation stage with distractor words. the `?debug=true` stream (`GET /api/v1/recognition/stream?debug=true`) displays candidates, confirmations, rejections, and sound levels. A higher threshold can lower false triggers at the cost of missed commands.

~~~bash
curl -N "http://localhost:42001/api/v1/recognition/stream?debug=true"
~~~

The live pipeline is **wakeword gated**. `test text` is an intentional diagnostic shortcut; it isn't proof your microphone would wake on the same sentence.

### Use case 2: Talk to the kitchen (without building a smart kitchen first)

The seed catalogs already understand rooms, light switching, temperature, timers, and cancellation. Try them before writing any code:

~~~bash
opal listen intent list
opal listen intent show light_turn_on
opal listen slot show room_name

opal listen test text "computer, turn on the kitchen light" --expect-intent light_turn_on
opal listen test text "computer, switch off the lounge lights" --expect-intent light_turn_off
opal listen test text "computer, set a timer for five minutes" --expect-intent timer_set
opal listen test text "computer, what time is it" --expect-intent get_time
opal listen test text "computer, never mind" --expect-intent cancel
~~~

What you're looking for: an **intent name**, extracted **slot values**, a **matched** flag, confidence, and latency. The alias `lounge` maps to the canonical slot value `living_room`. Spoken numbers can become numeric slots.

These examples **recognize** requests. To control appliances, you still connect the intent to an executor such as OPAL Event.

### Use case 3: Teach OPAL to change light colors

Let's add a new `color` slot and a new `light_color` intent, then verify that it works.

~~~bash
# The canonical color might be "warm_white", but users may say "cozy".
opal listen slot add color \
  --description "Colors understood by the light controller" \
  --value red --value blue --value warm_white

opal listen slot alias add color warm_white cozy
opal listen slot value list color

# Reuse the built-in room_name slot.
opal listen intent add light_color \
  --description "Set the color of a room's lights" \
  --phrase "make [the] {room_name} (light | lights) {color}" \
  --phrase "set [the] {room_name} (light | lights) to {color}"

# Ask for the new command without touching a real bulb.
opal listen test text "computer, set the kitchen lights to cozy" \
  --expect-intent light_color --verbose
~~~

The intended interpretation is `light_color` with `room_name=kitchen` and `color=warm_white`.

Put a lock on that behavior with an expectation — the command exits nonzero on a mismatch:

~~~bash
opal listen test text "set the kitchen lights to cozy" \
  --expect-intent light_color

opal listen test audio resources/cmds/cmd-kitchen-lights-on.wav --require-wakeword
~~~

A recorded-audio test exercises the real speech model end to end. **A text test can pass even when audio recognition struggles with an unknown word.** A larger Vosk model or different phrasing may help.

#### The tiny phrase language

| Syntax | Meaning | Example |
| --- | --- | --- |
| `words` | Literal words | `what time is it` |
| `{slot_name}` | Extract a typed slot | `{room_name}` |
| `[the]` | Optional words | `turn on [the] lights` |
| `(light | lights)` | Alternatives | `(light | lights)` |

All referenced slots must already exist; invalid/ambiguous syntax is rejected. Keep templates focused—one template expands to at most 128 variants. Add new ways of saying something without creating a new intent every time:

~~~bash
opal listen phrase add light_turn_on \
  "illuminate [the] {room_name} (light | lights)"

opal listen phrase list light_turn_on
~~~

### Use case 4: Make "the lounge" and "the living room" mean the same place

Aliases turn messy human phrasing into clean machine values.

~~~bash
opal listen slot value list room_name
opal listen slot alias list room_name living_room

# Add another name for the same physical room.
opal listen slot alias add room_name living_room "great room"

opal listen test text "computer, turn on the great room light" \
  --expect-intent light_turn_on

# Remove it if it causes collisions:
opal listen slot alias remove room_name living_room "great room"
~~~

Other slot types:

~~~bash
# Numeric quantities: "twenty one" -> 21
opal listen slot show temperature

# A fresh numeric slot:
opal listen slot add brightness_percent \
  --type number --description "Brightness percentage"

# Text slots are for open recognition, not the bounded grammar mode.
opal listen config setting set --name stt_mode --value open
# Restore grammar-focused recognition after exploring:
opal listen config setting set --name stt_mode --value grammar
~~~

**Tip:** List slots constrain words to known values; numeric slots parse numbers; text slots require `stt_mode=open`. Changing modes can affect accuracy and vocabulary behavior—compare audio tests and re-run your expectations afterwards.

### Use case 5: Listen in a noisy room, then switch back

A kitchen and a car aren't acoustically the same. Profiles let you select the right thresholds and VAD timing without changing every intent.

~~~bash
opal listen profile list
opal listen profile show noisy_room
opal listen profile show car

# Monitor room noise first on the debug stream.
curl -N "http://localhost:42001/api/v1/recognition/stream?debug=true"

# Try the built-in TV/music profile.
opal listen profile activate noisy_room
opal listen test listen --duration 30

# Go back when you leave the noisy environment.
opal listen profile activate default
~~~

You can build a new profile, too:

~~~bash
opal listen profile add workshop \
  --description "Workshop with fans running" \
  --wakeword computer \
  --threshold wakeword=0.9 \
  --threshold intent=0.8 \
  --vad energy_threshold_dbfs=-35 \
  --vad noise_margin_db=12 \
  --vad silence_end_ms=900

opal listen profile activate workshop
opal listen profile show workshop

# Return to ordinary listening, then remove the experiment.
opal listen profile activate default
opal listen profile remove workshop
~~~

A profile can also select named intents/slots using repeatable `--intent` and `--slot` flags or override the model path with `--model vosk_model=/path/to/model`.

**Watch out:** On profile **update**, provided lists/maps (`--wakeword`, `--intent`, `--slot`, `--threshold`, `--vad`, `--model`) **replace** the corresponding stored collection; they do not merge. Omitted collections remain unchanged. Check `profile show` before a complicated update.

Useful VAD settings include `energy_threshold_dbfs` (minimum speech energy), `noise_margin_db` (how far above noise), `silence_end_ms` (how long silence ends a command), and `max_utterance_ms` (maximum command length). If your sentence is being chopped off, try increasing `silence_end_ms`; if it waits forever, consider decreasing it.

### Use case 6: Debug the microphone like an engineer

When recognition fails, it's easy to blame the AI. Usually the first question is simpler: **Did the microphone hear you?**

~~~bash
# List the host's input devices (device enumeration is local, not a REST call).
python -c "import sounddevice; print(sounddevice.query_devices())"

opal listen config setting list

# Select an input device by index or a substring of its name.
opal listen config setting set --name audio_device --value "USB"

opal listen pipeline status
opal listen pipeline start
curl -N "http://localhost:42001/api/v1/recognition/stream?debug=true"
opal listen pipeline status
opal listen pipeline stop
~~~

The debug stream (`?debug=true`) includes signal level (dBFS), partial speech, wakeword candidates/confirmation/rejection, speech start/end, and final interpretations. It helps distinguish four very different problems:

| Symptom | First check |
| --- | --- |
| No changing audio level | Wrong microphone device or PortAudio permissions |
| Wakeword candidates, no confirmations | Threshold/distractors/noise |
| Correct wakeword, truncated sentence | VAD silence/endpoint settings |
| Clear transcript, wrong intent | Phrase templates, slots, and intent thresholds |

Live listening:

~~~bash
opal listen test listen --count 3
opal listen test listen --duration 60
opal listen test listen --no-start  # watch an already-running pipeline
~~~

`test listen` normally starts the pipeline if needed and stops only a pipeline that *it* started. Use `--no-start` to observe an existing pipeline without changing its lifecycle.

Want the service to start listening on every boot?

~~~bash
opal listen config setting set --name auto_start_listener --value true
opal listen pipeline status
~~~

The setting takes effect on the next service startup; use `pipeline start` when you want to start immediately.

### Use case 7: Reproduce a voice command with an audio file

Recordings are invaluable when you tune STT or wakeword behavior. The repository ships WAV fixtures so you can test without re-speaking a sentence.

~~~bash
opal listen test audio resources/cmds/cmd-kitchen-lights-on.wav \
  --require-wakeword --verbose

opal listen test audio resources/cmds/cmd-kitchen-lights-off.wav \
  --expect-intent light_turn_off

opal listen test audio resources/cmds/cmd-cancel.wav \
  --expect-intent cancel
~~~

Or record your own:

~~~bash
# Four seconds, mono, 16-bit PCM at 16 kHz.
opal listen record --out my-command.wav --duration 4

opal listen test audio ./my-command.wav \
  --require-wakeword --verbose
~~~

`--require-wakeword` is important: the audio endpoint does **not** require a wakeword unless you ask it to. Use it when you want the file test to resemble the live microphone's gate. `--no-save` avoids writing a diagnostic recognition log. `--expect-intent` makes the command fail if it matched the wrong intent—ideal for a script.

To get only the words, without wakeword or intent matching, transcribe the file instead:

~~~bash
opal listen transcribe audio --in my-command.wav --out my-command.txt
~~~

Input must be 16-bit PCM WAV; `ffmpeg -i memo.mp3 -ar 16000 -ac 1 -c:a pcm_s16le memo.wav` converts other formats.

### Use case 8: Turn mistakes into improvements

Real humans say things you didn't anticipate. Instead of guessing which phrases to add, **look at what failed**.

~~~bash
opal listen service perf summary
opal listen failed list --unreviewed

# Inspect a specific saved failure from the list.
opal listen failed show 3
~~~

If failure `3` is genuinely another way to ask for lights on:

~~~bash
# Teach the correct phrasing yourself (slot placeholders keep it general).
opal listen phrase add light_turn_on "switch on the {room_name} lights"

opal listen phrase list light_turn_on
opal listen test text "computer, switch on the kitchen lights" --expect-intent light_turn_on
~~~

If the phrase was background TV or noise, mark it reviewed instead of training on it:

~~~bash
opal listen failed update 4 --reviewed --notes "TV talking in the background"
~~~

You can also add a failure manually:

~~~bash
opal listen failed add "switch the kitchen lamp on" \
  --expected-intent light_turn_on \
  --notes "Try this phrasing in an audio test"
~~~

When failure capture is enabled (`auto_capture_failures=true` by default), unmatched microphone or uploaded-audio commands are stored for review. Writing the phrase with `{slot}` placeholders yourself makes one correction useful in multiple rooms.

### Use case 9: Treat recognition like tested software

Your voice commands are an interface. Changes to phrases and thresholds can break it just as surely as changes to code. `--expect-intent` makes `test text` and `test audio` exit nonzero on a mismatch, so they can guard configuration changes or CI:

~~~bash
# Positive: intent must match
opal listen test text "switch on the lounge lights" \
  --expect-intent light_turn_on

# Negative: a random sentence must not be a command
opal listen test text "order a pizza" --expect-intent no_match

# Re-run a recorded command against the real STT pipeline
opal listen test audio opal_listener/tests/audio/fixtures/golden_kitchen_light_on.wav \
  --require-wakeword --expect-intent light_turn_on
~~~

For faster experimentation, test a single utterance without saving a log:

~~~bash
opal listen test text "computer, turn on the kitchen light" \
  --expect-intent light_turn_on --no-save
~~~

### Use case 10: Measure latency and match rate, not just "it feels fast"

~~~bash
opal listen service perf last
opal listen service perf summary
opal listen service perf summary --limit 500
opal listen service perf history --limit 30
~~~

The performance summary includes match rate, average confidence, and stage timing (wakeword, STT, intent, total) with averages and percentiles. If the end-to-end experience is slow, identify the slow stage before adjusting settings.

Want to experiment with an optional second-pass STT model?

~~~bash
# Requires having installed pip install -e ".[dev,whisper]".
opal listen config setting set --name stt_refiner --value faster_whisper
opal listen config setting set --name whisper_model --value tiny.en
opal listen config setting set --name whisper_compute_type --value int8

# Compare your saved audio examples and performance.
opal listen service perf summary

# Go back to the default Vosk-only path:
opal listen config setting set --name stt_refiner --value none
~~~

The optional refiner runs **after** the first recognition pass; it is not the default wakeword detector. Model loading and inference consume resources, so benchmark it on the actual machine. Whisper uses an NVIDIA GPU when one is usable; the `whisper_device` setting (`auto`, `cpu`, `cuda`) controls that. `transcribe --engine whisper` uses the same model without changing how live recognition works.

### Use case 11: Connect voice recognition to OPAL Event

This is where OPAL Listen becomes part of the larger system.

**Recognition → intent event → rule → action:**

~~~text
"computer, turn on the kitchen light"
              │
              ▼
OPAL Listen: intent_name=light_turn_on
             slot_values.room_name=kitchen
              │
              ▼  publication enabled explicitly
topic: opal.listen.intent.match
              │
              ▼
OPAL Event: rule checks intent + room
              │
              ▼
A trusted script, local HTTP endpoint, or Python plugin
~~~

In current code, the **default delivery transport is HTTP** to OPAL Event's `POST /api/v1/event/` endpoint (default `http://127.0.0.1:42000`). Direct ZeroMQ is an alternative, chosen at **server startup**.

Start OPAL Event separately, then configure OPAL Listen **before launching its server**:

~~~bash
# Use the OPAL Event REST endpoint (default mode).
export OPAL_EVENT_TRANSPORT=http
export OPAL_EVENT_API_URL=http://127.0.0.1:42000
# If OPAL Event uses bearer auth:
# export OPAL_EVENT_API_TOKEN='your-token'

opal-listen-svc
~~~

In another shell, enable external publication:

~~~bash
opal listen config setting set --name event_publication_enabled --value true
opal listen pipeline start
opal listen test listen --no-start
~~~

Speak a real matching command into the microphone. **Matched, non-deduplicated live microphone recognitions** can publish `opal.listen.intent.match`. Test-text and test-audio results deliberately **do not**, even when publishing is enabled. In OPAL Event, inspect the topic or configure a rule there (the stand-alone Event CLI is `opal-event` if installed):

~~~bash
opal-event list --topic opal.listen.intent.match
opal-event rules list
~~~

One subtlety: an OPAL Listen intent event's recognition result is nested inside the outer OPAL event under `data`, so an Event rule matching the recognized intent can use **`data.intent_name`** and the room can use **`data.slot_values.room_name`**. Keep the exact published event schema in view when creating cross-service rules.

To use the ZeroMQ publisher instead, set **before launching the listener service**:

~~~bash
export OPAL_EVENT_TRANSPORT=zmq
export OPAL_EVENT_XPUB_URL=tcp://127.0.0.1:5555
opal-listen-svc
~~~

Despite its legacy name, `OPAL_EVENT_XPUB_URL` in the listener points at **OPAL Event's inbound XSUB producer endpoint**, normally port 5555. Do not set `OPAL_EVENT_TRANSPORT=both`: the listener rejects that mode because duplicate deliveries could trigger duplicate actions.

**Best-effort means best-effort:** Failure to reach OPAL Event must not block microphone recognition. HTTP publication uses a bounded worker queue; broker failure or queue overflow may drop events. Do not use this as an exactly-once or durable command queue.

#### Send a test event straight into OPAL Event

You can inject a synthetic event through OPAL Event's ingest route, even when the microphone isn't running:

~~~bash
curl -s -X POST http://127.0.0.1:42000/api/v1/event/ \
  -H 'content-type: application/json' \
  -d '{"topic":"demo.intent","data":{"intent_name":"light_turn_on","room":"kitchen"}}'
~~~

The command only confirms ingest—not subscriber delivery. Topic strings should follow lower-case dot-separated conventions.

### Use case 12: Save a working voice configuration before getting creative

Once voice commands work, protect that work.

~~~bash
# Managed snapshot on the server, or a portable file locally:
opal listen config save
opal listen config save --out ./listener-snapshot.json

# Check it before loading:
opal listen config validate --in ./listener-snapshot.json
~~~

The snapshot envelope holds wakewords, intents, slots, profiles,
and settings in one versioned JSON document.

When you're ready to apply it:

~~~bash
opal listen config load --in ./listener-snapshot.json
~~~

The load requires confirmation and applies atomically — a failed apply rolls
everything back. It **replaces** the loaded catalogs; missing entries may be
deleted. Don't treat it as a merge operation. Restore the server's managed
snapshot with `opal listen config load` after reading the prompt.

### A CLI cheat sheet for regular use

| What you want | Command |
| --- | --- |
| "Is it running?" | `opal listen pipeline status` |
| "Which microphone?" | `python -c "import sounddevice; print(sounddevice.query_devices())"` |
| "Why didn't that wake me?" | `GET /api/v1/recognition/stream?debug=true` |
| "Understand this sentence?" | `opal listen test text "..."` |
| "Re-run recorded speech?" | `opal listen test audio recording.wav --require-wakeword` |
| "Record the microphone?" | `opal listen record --out recording.wav --duration 30` |
| "Just give me the text?" | `opal listen transcribe audio --in recording.wav` |
| "Take dictation?" | `opal listen transcribe mic --duration 60` |
| "What can I say?" | `opal listen intent list` |
| "What did it hear?" | `opal listen service perf last` |
| "What failed?" | `opal listen failed list --unreviewed` |
| "Train on a useful mistake?" | `opal listen phrase add INTENT "PHRASE"` |
| "Did I break anything?" | `opal listen test text "..." --expect-intent NAME` |
| "How fast?" | `opal listen service perf summary` |
| "Change one setting?" | `opal listen config setting set --name KEY --value VALUE` |
| "Switch environments?" | `opal listen profile activate noisy_room` |
| "Save what works?" | `opal listen config save` |

## Architecture, API, and configuration

### One REST service, several ways to use it

~~~text
    Typer CLI ─────────────────┐
    Web console ───────────────┼──▶ FastAPI /api/v1/*
    Custom REST clients ───────┘              │
                                             ▼
                                   ListenerService
                                      │       │
                              ┌───────┘       └────────┐
                              ▼                        ▼
                        SQLModel / SQLite        Recognition pipeline
                      configs, logs, tests       capture → VAD → Vosk
                                                  → intent / slots
                                                       │
                                         local SSE ────┤
                                                       ▼
                                            optional OPAL Event
                                            HTTP or ZeroMQ
~~~

The **CLI uses REST** for catalog management, recognition tests, transcription, pipeline control, performance, and config snapshots. `test listen` consumes a server-sent event stream, so you can watch live results remotely without microphone processing on the CLI machine. `record` and `transcribe mic` are the opposite: they use the microphone of the CLI machine, and `record` never contacts the server.

The browser console at `/ui/opal-listen.html` is bundled with the service, not a separate SPA build.

### Environment and settings

Configuration has two layers (full details in [docs/CONFIGURATION.md](docs/CONFIGURATION.md)):

- **Process config** — host/port, data dir, logging, models, event transport, secrets. Resolved as **CLI args → environment → `.env` → `service.yaml` → defaults**. The YAML file is discovered via `$OPAL_LISTENER_CONFIG` or `./config/service.yaml`; secrets are environment-only and rejected from the file.
- **Domain config** — wakewords, intents, slots, profiles, runtime settings. Stored in SQLite, seeded on a fresh install from the packaged YAML catalogs, and saved/loaded/validated as snapshot envelopes (`config save|load|validate`). Individual keys update through `opal listen config setting set`.

Every registered runtime setting also accepts an `OPAL_LISTENER_<SETTING>` environment overlay that masks — but never rewrites — the persisted value; `GET /api/v1/config/setting/{key}` reports the provenance (`source`: `default`/`persisted`/`dotenv`/`environment`).

| Setting | Default / notes |
| --- | --- |
| `OPAL_LISTENER_CONFIG` | `./config/service.yaml` when present |
| `OPAL_LISTENER_HOST` | `127.0.0.1`; set `0.0.0.0` to listen on all interfaces |
| `OPAL_LISTENER_PORT` | `42001` |
| `OPAL_LISTENER_DATA_DIR` | `var`, containing SQLite and the managed snapshot |
| `OPAL_LISTENER_VOSK_MODEL_PATH` | Set explicitly to your extracted model |
| `OPAL_LISTEN_API_URL` | CLI target, `http://localhost:42001` |
| `OPAL_EVENT_TRANSPORT` | `http` by default; alternative `zmq` |
| `OPAL_EVENT_API_URL` | OPAL Event HTTP target, default `http://127.0.0.1:42000` |
| `OPAL_EVENT_XPUB_URL` | ZeroMQ producer target, default `tcp://127.0.0.1:5555` |
| `event_publication_enabled` | **false** in the seeded settings; enable deliberately |
| `stt_mode` | `grammar` by default; `open` for freer dictation |
| `stt_refiner` | `none` by default; optional `faster_whisper` |
| `whisper_model` | `tiny.en` by default; larger models such as `small.en` are more accurate |
| `whisper_device` | `auto` (NVIDIA GPU when usable), `cpu` or `cuda` |
| `OPAL_LISTENER_MAX_TRANSCRIBE_BYTES` | 128 MiB upload cap for `transcribe` |
| `auto_start_listener` | false, so the microphone pipeline starts on demand |

The CLI's `config setting set` updates a **single key**, reading the current strong ETag and sending a conditional update through REST. This guards against overwriting a concurrent settings change. Some process-level changes require restarting the service.

### Runtime components

- **Vosk wakeword + STT:** local inference, grammar-constrained recognition by default.
- **Audio capture + VAD:** PortAudio through `sounddevice`, framing/resampling, adaptive noise handling, endpoint decisions, and watchdog recovery.
- **NLU engine:** normalize text, expand phrase templates, match intents, parse numbers, and canonicalize slot aliases.
- **Profiles + catalogs:** reusable YAML-backed wakewords, intents, slots, and environment-specific thresholds.
- **SQLite:** persisted catalogs, recognition logs, failed utterances, and metrics.
- **SSE + event publication:** local live observation plus optional external OPAL Event integration.
- **Optional Whisper:** a second pass over live recognition, or the engine for `transcribe`; not required for the local-first starter experience.

## Testing and development

A voice interface should be measurable, reproducible, and difficult to accidentally break.

~~~bash
# Full pytest suite (some model-dependent tests skip without a model)
pytest

# Fast development loop without slow tests or a physical Vosk model
pytest -m "not slow and not vosk"

# Lint
ruff check .

# Live-contract CLI smoke test (requires running server)
python scripts/cli_rest_test.py

# Focus on ZeroMQ envelope integration (sibling OPAL Event checkout needed)
pytest opal_listener/tests/test_zmq_events.py -q
~~~

The project includes audio fixtures, negative phrases, golden phrase tests, CLI/API parity checks, and pipeline tests. The CI workflow also exercises Python 3.11–3.13. See [the full user guide](docs/USER_GUIDE.md) and [testing notes in the quickstart](docs/QUICKSTART.md).

## Repository map

~~~text
opal-listen/
├── opal-listen.png                   project artwork
├── README.md                         this guide
├── pyproject.toml                    package / CLI entry points
├── config/service.yaml               process config (deployment defaults, env-overridable)
├── openapi/                          OpenAPI reference (opal_listen_v0.10.0.yaml + shared kernel)
├── docs/
│   ├── CONFIGURATION.md              config architecture and reference
│   ├── QUICKSTART.md                 setup walkthrough
│   ├── CLI.md                        exhaustive CLI reference
│   ├── USER_GUIDE.md                 detailed operating guide
│   └── design.md                     architecture and design
├── opal_listener/
│   ├── cli/                          Typer commands + REST client
│   ├── config/                       six seed YAML catalogs
│   ├── data/                         SQLite + Alembic migrations
│   ├── service/
│   │   ├── audio/                    capture / PCM / VAD
│   │   ├── providers/                Vosk + optional Whisper
│   │   ├── nlu/                      normalization / patterns / slots
│   │   ├── listener_service.py       orchestration
│   │   ├── http_events.py            HTTP publisher
│   │   └── zmq_events.py             ZeroMQ publisher
│   ├── view/api/                     FastAPI routes
│   ├── view/static/                  bundled web console
│   └── tests/                        unit, integration, golden, negative, audio
├── resources/cmds/                  WAV examples
├── scripts/                         CLI smoke tooling
└── Dockerfile                        container packaging
~~~

### More to read

- [Quickstart](docs/QUICKSTART.md) — installation, setup, model, microphone, first commands.
- [Cookbook](docs/COOKBOOK.md) — 46 copy-paste recipes: opal-listen alone, the OPAL suite, and recording and transcription.
- [Recipes](docs/RECIPES.md) — a short walk from wakeword to reaction, recording and transcription.
- [CLI reference](docs/CLI.md) — detailed guide and examples.
- [CLI command reference](docs/CLI_REFERENCE.md) — concise command and option inventory.
- [User guide](docs/USER_GUIDE.md) — extensive guidance for running and tuning the listener.
- [Design](docs/design.md) — internal architecture and tradeoffs.
- [OpenAPI](openapi/opal_listen_v0.10.0.yaml) — REST interface description.
- [OPAL Event](https://github.com/PatMartin/opal-event) — turn recognized intents into guarded actions.

---

**OPAL Listen is meant to understand you—not make you memorize its commands.** Start with one wakeword and one useful intent. Add a few alternate phrases, measure the results, and keep teaching it the words people actually say.

The rest of OPAL can take it from there.

## Dotenv configuration

See [docs/CONFIGURATION.md](docs/CONFIGURATION.md#dotenv-env) for `.env` loading, initialization, precedence, and `--env-file` / `--no-env-file` behavior.
