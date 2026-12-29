# Vosk setup

[Vosk](https://alphacephei.com/vosk/) is the default speech engine in opal-listen. Vosk is available
both as dedicated single-role engines (`VoskWakewordEngine` / `VoskTranscriptionEngine`) and as the
combined `VoskListenerProvider` (`vosk`), which shares a single in-memory `vosk.Model` across roles:

| Role | Setting | Engine name(s) | Vosk implementation |
| --- | --- | --- | --- |
| Wakeword detection | `wakeword_engine` | `vosk_wakeword` (or `vosk`) | Grammar-constrained keyword spotting (`VoskWakewordEngine` → `VoskWakewordDetector`) |
| Command transcription | `transcription_engine` | `vosk_transcription` (or `vosk`) | `KaldiRecognizer` STT (`VoskTranscriptionEngine` → `VoskTranscriber`) |

Both roles receive 16 kHz mono int16 PCM; the service resamples microphone and WAV input as needed.
See [providers/base.py](../opal_listener/service/providers/base.py) for the engine contracts and
[providers/vosk_provider.py](../opal_listener/service/providers/vosk_provider.py) for the
implementation described here.

## 1. Install the pieces

The `vosk` Python package (`vosk>=0.3.45`) is a **base dependency** — it is already installed by
`pip install -e .`. What you must supply separately is a **model directory**.

Options:

- **Bundled with the source checkout** (not installed as package data): extracted models live under
  `resources/vosk/models/` — `vosk-model-small-en-us-0.15`, `vosk-model-en-us-0.22` and
  `vosk-model-en-us-0.22-lgraph`, with the original archives in `resources/vosk/archive/`.
- **Download** a model from the [Vosk model catalog](https://alphacephei.com/vosk/models) and unzip
  it anywhere the service can read. There is no CLI command to download or unpack models.

A valid model directory contains `am/` and `conf/` subdirectories — the provider check
verifies exactly this.

## 2. Point the service at the model

The effective model path resolves in this order (first non-empty wins):

1. The active profile's `model_paths.vosk_model` override.
2. The stored `vosk_model_path` setting.
3. The `OPAL_LISTENER_VOSK_MODEL_PATH` environment variable, which supplies the setting's default
   (`/resources/vosk/models/vosk-model-small-en-us-0.15` — a Linux deployment path you almost
   certainly need to change).

### Environment / `.env`

```bash
# in .env, or exported before startup
OPAL_LISTENER_VOSK_MODEL_PATH=/home/pi/models/vosk-model-small-en-us-0.15
```

On a source checkout you can point at the bundled model with an absolute path, e.g.
`C:\gh\opal\opal-listen\resources\vosk\models\vosk-model-small-en-us-0.15` or
`/opt/opal-listen/resources/vosk/models/vosk-model-small-en-us-0.15`.

### Stored setting (hot-applied)

```bash
opal listen config setting set --name vosk_model_path \
  --value /home/pi/models/vosk-model-small-en-us-0.15
opal listen config setting show --name vosk_model_path
```

The path is checked when the setting is applied: a nonexistent directory or one missing `am/`/`conf/`
is rejected with a provider check error, and the previous configuration stays in effect.

### Per-profile override

Profiles can pin a different model — useful for keeping a large model for a quiet-room profile and
the small one elsewhere:

```bash
opal listen profile update default --model vosk_model=/models/vosk-model-en-us-0.22-lgraph
```

Changing any of these recompiles the runtime snapshot and reloads the model in place; `load()` is
idempotent, so an unchanged path does not reload.

## 3. Select Vosk for both engine roles

The default configuration already does this:

```yaml
# stt.yaml
stt:
  listener_provider: vosk
```

`wakeword_engine` and `transcription_engine` default to `""`, which means "use `listener_provider`".
The explicit equivalent is:

```bash
opal listen config setting set --name listener_provider --value vosk
opal listen config setting set --name wakeword_engine --value vosk      # or "" to inherit
opal listen config setting set --name transcription_engine --value vosk # or "" to inherit
```

When both roles resolve to `vosk`, they share **one** provider instance and one loaded model. You can
also mix engines — e.g. a third-party wakeword plugin registered under the
`opal_listener.wakeword_engines` entry point for spotting, with `transcription_engine=vosk` for STT —
but that is outside this document's scope (see
[Custom speech providers](USER_GUIDE.md#106-custom-speech-providers)).

## 4. Wakeword detection

### How it works

`VoskWakewordDetector` runs **two grammar-constrained recognizers** over the same audio:

- **fast** — grammar is `[wakeword phrases..., [unk]]`. When `wakeword_trigger=partial` (default), a
  partial-result hit emits `CANDIDATE`, which opens the command session immediately. A pre-roll ring
  buffer means the audio that triggered the hit is not lost.
- **confirm** — grammar is `[wakeword phrases..., distractors..., [unk]]`. Its final result emits
  `CONFIRMED` (with a confidence and wakeword end offset) or `REJECTED`, cancelling the session.

The `[unk]` token absorbs out-of-grammar speech so random conversation does not produce wakeword
hits. **Distractors** are sound-alike phrases added to the confirm grammar so that, e.g., "commuter"
resolves to the distractor instead of "computer". With no distractors configured there is only the
fast recognizer, and its own finals decide.

### Configure wakewords

```bash
opal listen wakeword list                                  # seeded: computer (0.8), opal (0.7)
opal listen wakeword add "hey opal" --threshold 0.85       # multi-word wakewords are fine
opal listen wakeword update computer --threshold 0.9
```

Names are normalized (lowercase, punctuation stripped) before reaching the grammar. The reported
confidence is the mean per-word confidence over the matched phrase; a hit below the effective
threshold is rejected. The effective threshold is `max(per-wakeword threshold, profile
confidence_thresholds.wakeword floor)`.

### Tuning settings (stt group)

| Setting | Default | Effect |
| --- | --- | --- |
| `wakeword_trigger` | `partial` | `partial`: open the session on the early partial hit (lower latency). `final`: wait for the recognizer's final result before opening a session. |
| `wakeword_distractors` | `commuter,compute,computing,commute` | Comma-separated sound-alikes for the confirm grammar. Distractors containing out-of-vocabulary words are dropped silently. |
| `cooldown_ms` | `1500` | Ignore further wakewords for this long after a session ends. |

```bash
opal listen config setting set --name wakeword_trigger --value final
opal listen config setting set --name wakeword_distractors --value "commuter,compute,comp user"
```

### Vocabulary caveat

Vosk can only recognize words in the model's vocabulary. A wakeword containing an out-of-vocabulary
word will **never trigger**. `opal listen config validate` compiles wakewords, grammar phrases and
distractors and surfaces warnings — check it after adding wakewords or phrases, especially on the
small model, and confirm recognition with `test audio` on a WAV file.

## 5. Command transcription

After a confirmed wakeword, the same Vosk model transcribes the command via `VoskTranscriber`.

| Setting | Default | Effect |
| --- | --- | --- |
| `stt_mode` | `grammar` | `grammar`: constrain recognition to the compiled intent phrases plus wakeword phrases (plus `[unk]`) — highest accuracy for a fixed command vocabulary. `open`: unconstrained dictation. |
| `stt_refiner` | `none` | Optional second pass over the captured audio; `faster_whisper` needs the `whisper` extra — see the [Quickstart](QUICKSTART.md#optional-faster-whisper-refinement). |

In `grammar` mode the grammar is rebuilt from the active intents, slots and wakewords on every
config change, so newly added phrases are recognized without touching the model. Intents that use
free-`text` slots need open vocabulary; in that case `grammar` mode falls back to `open` with a
config warning. Grammar entries containing out-of-vocabulary words are dropped — another reason to
run `config validate` after phrase changes.

The transcript's confidence is the mean per-word confidence (excluding `[unk]`); a profile's
`confidence_thresholds.stt` value sets a minimum floor — a match whose transcript falls below it is
demoted to `no_match` with reason `low_stt_confidence`. Engine endpointing (a meaningful final
result) can also end the utterance early when the VAD's `use_stt_endpoint` is enabled.

`opal listen transcribe` is separate from the live pipeline: it always uses open dictation, whatever
`stt_mode` says, and never sends your command phrases to the engine. Its Vosk engine
(`--engine vosk`) uses the same model path, so a larger model (below) also improves transcripts.

## 6. Verify the setup

```bash
opal listen config validate
opal listen pipeline status
```

`config validate` compiles the stored configuration and reports errors/warnings; `pipeline status`
shows `provider: vosk` and no `last_error`. Then exercise both roles end to end
with a WAV file — no microphone needed:

```bash
opal listen test audio \
  opal_listener/tests/audio/fixtures/golden_kitchen_light_on.wav \
  --require-wakeword --expect-intent light_turn_on
```

Expect `wakeword: "computer"`, `intent_name: "light_turn_on"` and `room_name: "kitchen"`. WAV input
must be 16-bit PCM, mono or stereo, 8–96 kHz; it is converted to 16 kHz mono. For a live microphone
test, see the [Quickstart](QUICKSTART.md#real-hardware-recognize-the-same-command-through-a-microphone).

## 7. Choosing a model

| Model | Notes |
| --- | --- |
| `vosk-model-small-en-us-0.15` | Default. ~40 MB download, roughly 300 MB runtime memory, low latency. Smaller vocabulary — watch the `vocabulary` health check. |
| `vosk-model-en-us-0.22` | Large US-English model (~1.8 GB). Better accuracy and vocabulary; needs more RAM/CPU. |
| `vosk-model-en-us-0.22-lgraph` | Large-model variant with a runtime-modifiable graph, suited to grammar-constrained recognition. |

Models for other languages work the same way — wakewords, distractors and the command grammar are
just word lists, so pick the model for the language you will speak. Whichever model you choose, the
wakeword and command grammar keeps recognition constrained to your vocabulary; model size mainly
changes accuracy, latency and the words available to you.

## 8. Troubleshooting

| Symptom | Likely cause / fix |
| --- | --- |
| `vosk_model` check fails | Path unset or wrong; the default `/resources/...` path usually does not exist outside the Linux deployment layout. Set `OPAL_LISTENER_VOSK_MODEL_PATH`, `vosk_model_path`, or a profile `model_paths.vosk_model` to a directory containing `am/` and `conf/`. |
| `provider` check fails | The directory passed the path check but `vosk.Model()` could not load it — corrupt/incomplete extraction. Re-unpack the archive. |
| `config validate` warns about unknown words | A wakeword, distractor or grammar word is missing from the model vocabulary; it can never be recognized. Rephrase, or switch to a larger model. |
| Wakeword never fires | Out-of-vocabulary wakeword (see above), per-wakeword/profile threshold too high, `wakeword_trigger=final` on a clipped utterance, or an audio-level problem — check the SSE stream with `?debug=true`. |
| False triggers on sound-alikes | Add the offending word(s) to `wakeword_distractors` and/or raise the wakeword's `confidence_threshold`. |
| Commands misheard | With `stt_mode=grammar`, make sure the phrase exists as an intent phrase; unexpected phrasing decodes to the closest grammar entry or `[unk]`. Try `open` mode or a bigger model. |
| `config validate` passes but audio fails | Validation compiles configuration only; run `test audio` on a WAV file to exercise the real model, and check `pipeline status` for `last_error`. |
