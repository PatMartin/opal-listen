# Microphone setup

opal-listen captures audio with [sounddevice](https://python-sounddevice.readthedocs.io/), the
Python binding for PortAudio. `MicrophoneSource` opens a mono int16 `InputStream`, picks the best
supported sample rate, and resamples every block to **16 kHz mono** for the wakeword detector and
transcription engine (see [service/audio/capture.py](../opal_listener/service/audio/capture.py)).

Two consequences:

- **The microphone is attached to the machine running the service**, not to the machine where you
  type `opal listen` commands. The CLI streams results over REST; it never captures a remote mic.
- Everything below splits into (a) making PortAudio see an input device on the *service* OS, and
  (b) pointing opal-listen at it — part (b) is identical on every platform.

## 1. Linux

The `sounddevice` wheel does **not** bundle PortAudio on Linux; install the system library first.

### Debian / Ubuntu / Raspberry Pi OS

```bash
sudo apt update
sudo apt install -y libportaudio2 python3-venv python3-pip
```

`portaudio19-dev` is only needed if you compile `sounddevice` from source — not for the wheel.

### Fedora / RHEL

```bash
sudo dnf install -y portaudio python3 python3-pip
```

### Arch / Manjaro

```bash
sudo pacman -S portaudio python python-pip
```

### openSUSE

```bash
sudo zypper install libportaudio2 python3 python3-pip
```

### Alpine and other musl distros

`apk add portaudio` makes `sounddevice` work, but the `vosk` wheels on PyPI are manylinux (glibc)
builds. Stick to a glibc distribution for a working installation.

### Install and verify

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
python -m sounddevice          # lists every PortAudio input device
```

If `python -m sounddevice` fails with `OSError: libportaudio.so.2 ...`, the runtime library above is
missing. If it lists no input devices, fix that at the OS level before involving opal-listen —
check `arecord -l` (ALSA capture devices) or `pactl list sources short` (PulseAudio/PipeWire).

### Permissions, PulseAudio, PipeWire, systemd

- On a desktop, PipeWire/PulseAudio gives your user capture access with nothing further to do.
- On headless/ALSA-only systems the capture device nodes are owned by the `audio` group:

```bash
sudo usermod -aG audio $USER    # log out/in afterwards
arecord -l                      # should list your capture card
```

- A **system** systemd unit runs outside your login session and cannot reach the per-user
  PulseAudio/PipeWire socket — the pipeline then fails to open an input device even though
  `python -m sounddevice` works in your shell. Run the service as a `systemd --user` unit, or set
  `XDG_RUNTIME_DIR`/`PULSE_SERVER` for the service user.
- Recording levels are an ALSA/Pulse setting, not an opal-listen one. If `test listen` hears
  silence, check capture gain in `alsamixer` (F4 for capture) or `pavucontrol` first.

### Raspberry Pi

- USB microphones and USB sound cards appear as ALSA capture cards (`arecord -l`). The built-in
  `bcm2835` audio is output-only; there is no onboard mic input.
- Voice HATs (ReSpeaker, Matrix, etc.) expose their own ALSA devices plus driver setup; use the
  vendor instructions, then treat the result like any other input device.
- Pi USB ports share power — a flaky mic that vanishes mid-run shows up as
  `microphone stream stopped` and watchdog restarts. Prefer a powered hub for bus-powered devices.

## 2. Windows

The `sounddevice` wheel **bundles** the PortAudio DLL on Windows — `pip install` is all the native
dependency setup there is.

```bat
:: Install Python 3.11-3.13 from python.org (tick "Add python to PATH") or:
winget install Python.Python.3.12

py -m venv .venv
.venv\Scripts\activate
python -m pip install -e .
python -m sounddevice          :: lists input devices
```

### Microphone privacy setting

Windows 10/11 can block desktop applications from capture entirely. If devices are missing or the
stream opens but delivers silence:

**Settings → Privacy & security → Microphone** — enable *Microphone access* **and** *Let desktop
apps access your microphone* (`python.exe` is a desktop app).

### Device notes

- Device names look like `Microphone (USB Audio Device)`; PortAudio may enumerate the same hardware
  under several host APIs (MME, DirectSound, WASAPI). Any entry with `max_input_channels > 0` works;
  `python -m sounddevice` (section 6) is the authoritative list.
- **Bluetooth headsets:** the microphone only exists while the headset negotiates the Hands-Free
  (HFP/HSP) profile. In A2DP stereo-music mode there is no capture endpoint at all. Expect
  telephony-grade audio in HFP mode — the wakeword grammar is robust to it, but a wired/USB mic is
  always better.
- Device indices change when you plug/unplug devices or update drivers. Configure a name substring,
  not an index (see section 6).

## 3. Git Bash (MSYS2)

Git Bash is only a shell — Git for Windows ships **no Python**. The `python`/`py` commands resolve
to whatever Windows-native Python is installed, so follow section 2 for the actual install; only
the invocation details differ:

```bash
py -m venv .venv
source .venv/Scripts/activate   # Scripts/, not bin/, on Windows
python -m pip install -e .
python -m sounddevice
```

Pitfalls specific to MSYS:

- **Path translation.** MSYS rewrites POSIX-looking *arguments* (`/c/gh/x` → `C:\gh\x`) when
  launching native binaries, but it does **not** rewrite environment-variable *values*.
  `export OPAL_LISTENER_VOSK_MODEL_PATH=/c/...` hands Windows Python a broken path. Use Windows
  syntax (`C:/gh/...`) in exports — or better, put paths in `.env`: python-dotenv reads the file
  itself, so no shell translation is ever involved.
- Add `winpty` only when a program needs an interactive terminal (e.g. `winpty python` for a REPL).
  The `opal` CLI is non-interactive and needs nothing extra.
- Relative paths like `opal_listener/tests/audio/fixtures/golden_kitchen_light_on.wav` work as-is.

## 4. Cygwin

Cygwin's own `python3` package is a **POSIX-ABI build**: `pip install vosk` finds no compatible
wheel (PyPI ships native Windows/Linux/macOS binaries), and `sounddevice`'s bundled PortAudio DLL
is a native Windows binary that Cygwin Python cannot load. There is no supported Cygwin-native
path.

Use the Windows-native interpreter *from* Cygwin instead:

```bash
# either the py launcher (if installed) ...
py -m venv .venv
source .venv/Scripts/activate

# ... or a direct interpreter path
"/cygdrive/c/Users/$USER/AppData/Local/Programs/Python/Python312/python.exe" -m venv .venv

python -m pip install -e .
python -m sounddevice
```

When you must hand a Cygwin path to the native binary, convert it: `$(cygpath -w /home/me/models)`.
The `.env` tip from section 3 applies equally here — file paths in `.env` skip shell translation.

## 5. macOS

The `sounddevice` wheel bundles PortAudio on macOS (Intel and Apple Silicon). `brew install
portaudio` is only needed if you build `sounddevice` from source.

```bash
brew install python@3.12        # or use the python.org installer
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
python -m sounddevice           # lists input devices
```

### Microphone permission (the usual failure)

macOS grants mic access **per application** — and for a CLI program the "application" is your
terminal. The first capture attempt triggers a consent prompt attributed to Terminal, iTerm2, VS
Code, or whichever host runs Python.

If you get silence or an open error instead of a prompt:

**System Settings → Privacy & Security → Microphone** — enable the terminal app, then restart it.

Devices may still *enumerate* without permission, so `python -m sounddevice` listing a mic is not
proof capture works — an actual `test listen` (section 7) is. `system_profiler SPAudioDataType`
lists the hardware macOS sees.

## 6. Configure the input device (all platforms)

With the OS side working, opal-listen selects devices through settings — no code changes:

```bash
python -m sounddevice                        # lists the host's input devices and indices
opal listen config setting set --name audio_device --value "usb audio"
opal listen config setting show --name audio_device
```

| Setting | Default | Behaviour |
| --- | --- | --- |
| `audio_device` | `""` | `""` = the system default input. Digits = a PortAudio index from the device table. Anything else = **case-insensitive substring** of a device name; first match wins. |
| `audio_capture_rate` | `0` | `0` = auto: try 16000, 48000, 32000, 44100 Hz, then the device default — first rate the device accepts. Any choice is resampled to 16 kHz, so `0` is almost always right. |
| `audio_block_ms` | `100` | Audio frame size (20–500 ms). Smaller = lower latency, more CPU. |
| `auto_start_listener` | `false` | Start the pipeline at service startup. **Startup-only** (`restart_required`); restart after changing. |
| `audio_watchdog_timeout_ms` | `3000` | Restart capture when no audio arrives for this long. |
| `recovery_max_attempts` | `8` | Consecutive capture-recovery attempts before the listener reports `error` (`0` = retry forever). |

Prefer a **name substring** over an index: indices are enumeration positions and change when
devices are plugged in, unplugged or reordered by the OS. A unique fragment of the printed name
("usb audio", "headset") is stable across reboots. If the substring matches nothing, opening the
stream fails with `no input device matching '<spec>'`.

Room noise is handled by profile **VAD settings**, not by the device settings: the seeded
`noisy_room` and `car` profiles raise `energy_threshold_dbfs`/`noise_margin_db` and lengthen
`silence_end_ms`. Activate one, or copy its `vad_settings` into your own profile — see
[profiles.yaml](../opal_listener/config/profiles.yaml).

## 7. Verify end to end

To check the microphone on its own, record a few seconds and play them back. This
uses the default input of the machine you type on, not the `audio_device` setting:

```bash
opal listen record --out mic-check.wav --duration 5
aplay mic-check.wav                              # Linux; or open the file in any player
```

Then check the pipeline, which does use `audio_device`:

```bash
python -m sounddevice                              # confirm the configured device index/substring
opal listen pipeline start                       # or rely on test listen --start
opal listen test listen --count 1 --duration 30 --verbose
```

Say the wakeword and a seeded command — *"computer, turn on the kitchen light"*. Expect
`source: "mic"`, `wakeword: "computer"`, `intent_name: "light_turn_on"`. `test listen` starts the
pipeline if needed and stops only the pipeline it started; a pipeline that was already running
keeps running.

To see raw capture levels when nothing is recognized, watch the debug stream while you speak:

```bash
curl -N "http://localhost:42001/api/v1/recognition/stream?debug=true"
```

`audio_level` events should move with your voice; a flat low value means the wrong device, an
OS-level mute/gain problem, or a missing OS permission — not an intent/grammar problem. Runtime
state and the last capture error are under `opal listen pipeline status` (`running`, `last_error`).

Heads-up: the health `microphone` check is only a **warning** unless `auto_start_listener` is on —
`test audio` WAV runs don't need a mic, so a degraded report is fine until you go live.

## 8. Troubleshooting

| Symptom | Likely cause / fix |
| --- | --- |
| `sounddevice unavailable: ... libportaudio` | Linux PortAudio runtime missing → `apt install libportaudio2` (or your distro's package from section 1). |
| `python -m sounddevice` lists no input devices | OS can't see/grant the mic: macOS Privacy & Security, Windows mic privacy toggle, Linux `audio` group or unreachable PulseAudio/PipeWire (systemd-unit section). Fix at OS level first. |
| `no input device matching '...'` | `audio_device` substring doesn't match; copy the name exactly from the health device table. |
| `no supported sample rate for input device` | Rare; set `audio_capture_rate` to the device's `default_sample_rate` from the device table. |
| `cannot open microphone: ...` | Device busy (another app exclusive), unplugged, OS permission denied, or Bluetooth headset still in A2DP mode. |
| Flat `audio_level` events on the debug stream | Wrong device selected, OS capture gain at zero, or mic permission silently denied (macOS/Windows) — devices can enumerate without capture rights. |
| `microphone stream stopped` / repeated watchdog restarts | USB disconnect or driver crash; check cabling/power (Pi: powered hub), then `pipeline status` `last_error`. |
| Works in your shell, fails under systemd | Service can't reach your session's PulseAudio/PipeWire — run a `--user` unit or set `PULSE_SERVER`. |
| `No matching distribution found for vosk` (Cygwin) | You're on Cygwin's own python3 — install/run native Windows Python instead (section 4). |
| Git Bash: model path "not found" though it exists | MSYS didn't rewrite the env-var value; use `C:/...` syntax or put the path in `.env`. |
| Recordings skip or garble syllables; `input overflowed` warning or rising `mic_overflows` | The capture loop is losing audio. Close CPU-heavy processes and check the USB connection. |
| Device index worked yesterday, fails today | Indices are enumeration order; switch `audio_device` to a name substring. |
| `record` or `transcribe mic` uses the wrong microphone | They ignore `audio_device` and use the operating system's default input; change the default there. |
