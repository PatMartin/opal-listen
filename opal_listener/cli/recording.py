"""Microphone capture on the machine running the CLI: `opal listen record`, also used by `transcribe mic`.

`record` has no HTTP operation; it is declared in the contract's `x-opal-local-cli`."""

from __future__ import annotations

import time
import wave
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import BinaryIO

import numpy as np
import typer
from scipy.signal import butter, sosfilt, sosfilt_zi

from opal_listener.cli.client import CliError
from opal_listener.cli.output import done, state
from opal_listener.service.audio.capture import AudioCaptureError, AudioSource, MicrophoneSource
from opal_listener.service.audio.pcm import TARGET_RATE, rms_dbfs
from opal_listener.service.audio.vad import EnergyVad, VadSettings

BYTES_PER_SECOND = TARGET_RATE * 2
MAX_WAV_SECONDS = (2**32 - 45) // BYTES_PER_SECOND  # WAV sizes are 32-bit
STALL_SECONDS = 5.0
BLOCK_MS = 100
PADDING_BLOCKS = 3  # quiet kept on each side of the speech, so word edges are not clipped
RECENT_BLOCKS = 300  # the background level is the quietest block of the last 30 s

SILENCE_OPTION = typer.Option(
    0,
    "--silence",
    min=0,
    help="Stop after this many seconds of silence following speech, and trim silence from both ends (0 = off). "
    "Removes the time limit unless --duration is given.",
)


def mic_factory() -> AudioSource:
    """Tests replace this with a scripted audio source."""
    return MicrophoneSource(frame_ms=BLOCK_MS, max_queue=100)


class SilenceTrimmer:
    """Passes speech on to `sink`, without the quiet before and after it. Pauses in between are kept."""

    def __init__(self, sink: Callable[[bytes], object], silence: int) -> None:
        self.sink = sink
        self.limit = silence * BYTES_PER_SECOND
        self.vad = EnergyVad(VadSettings(), BLOCK_MS)
        self.started = False
        self.written = 0
        self._recent: deque[tuple[bytes, float]] = deque(maxlen=RECENT_BLOCKS)
        self._held: list[bytes] = []  # quiet that is only written if speech resumes
        self._quiet = 0
        self._highpass = butter(2, 100, "highpass", fs=TARGET_RATE, output="sos")
        self._settled = sosfilt_zi(self._highpass)

    def _level(self, block: bytes) -> float:
        # Low rumble would hide the silence; only this measurement is filtered, not the audio. Each block is
        # filtered on its own so that the filter's ringing after speech does not count as more speech.
        samples = np.frombuffer(block, dtype=np.int16).astype(np.float64)
        filtered, _ = sosfilt(self._highpass, samples, zi=self._settled * samples[0])
        return rms_dbfs(np.clip(filtered, -32768, 32767).astype(np.int16).tobytes())

    def feed(self, block: bytes) -> bool:
        """Take the next block; True once the speech has been followed by enough silence."""
        level = self._level(block)
        self._recent.append((block, level))
        self.vad.noise_floor_dbfs = min(lv for _, lv in self._recent)
        if self.started:
            return self._follow(block, level)
        # Re-check the whole window: speech at the very start only stands out once the background is heard.
        recent = list(self._recent)
        speech = [self.vad.is_speech(lv) for _, lv in recent]
        onset = next((i for i in range(len(recent) - 1) if speech[i] and speech[i + 1]), None)
        if onset is None:
            return False
        self.started = True
        stop = False
        for earlier, lv in recent[max(0, onset - PADDING_BLOCKS) :]:
            stop = self._follow(earlier, lv)
        return stop

    def _follow(self, block: bytes, level: float) -> bool:
        self._held.append(block)
        if self.vad.is_speech(level):
            self._write(self._held)
            self._held.clear()
            self._quiet = 0
            return False
        self._quiet += len(block)
        return self._quiet >= self.limit

    def _write(self, blocks: list[bytes]) -> None:
        for block in blocks:
            self.sink(block)
            self.written += len(block)

    def finish(self) -> None:
        self._write(self._held[:PADDING_BLOCKS])
        self._held.clear()


def info(ctx: typer.Context, message: str) -> None:
    if not state(ctx).json_output:
        typer.echo(message, err=True)


def capture(
    ctx: typer.Context,
    duration: float,
    sink: Callable[[bytes], object],
    silence: int = 0,
    longest: float = MAX_WAV_SECONDS,
) -> tuple[int, str]:
    """Feed `duration` seconds of 16 kHz mono PCM to `sink`, block by block.
    Ctrl-C, or a microphone failure after the first block, ends early and keeps the audio.

    With `silence`, `sink` gets only the speech (see SilenceTrimmer), recording also ends after that many
    seconds of quiet, and `longest` replaces a `duration` the user did not type.
    Returns the byte count fed to `sink` and why recording ended."""
    unlimited = bool(silence) and ctx.get_parameter_source("duration").name == "DEFAULT"
    if unlimited:
        duration = longest
    target = int(duration * TARGET_RATE) * 2
    trimmer = SilenceTrimmer(sink, silence) if silence else None
    source = mic_factory()
    size = 0
    reason = "duration"
    try:
        source.start()
        if not trimmer:
            plan = f"recording {duration:g} s"
        elif unlimited:
            plan = f"recording until {silence} s of silence"
        else:
            plan = f"recording until {silence} s of silence, at most {duration:g} s,"
        info(ctx, f"{plan} from '{source.description}' (Ctrl-C to stop early)")
        last_frame = time.monotonic()
        while size < target:
            frame = source.read(0.5)
            if frame is None:
                if time.monotonic() - last_frame > STALL_SECONDS:
                    raise AudioCaptureError("microphone stopped delivering audio")
                continue
            last_frame = time.monotonic()
            block = frame.pcm[: target - size]
            size += len(block)
            if not trimmer:
                sink(block)
                continue
            heard = trimmer.started
            quiet_long_enough = trimmer.feed(block)
            if trimmer.started and not heard:
                info(ctx, "speech detected")
            if quiet_long_enough:
                reason = "silence"
                info(ctx, f"stopped after {silence} s of silence")
                break
    except KeyboardInterrupt:
        reason = "interrupted"
        info(ctx, "recording stopped")
    except AudioCaptureError as exc:
        if not size:
            raise CliError(str(exc)) from exc
        reason = "microphone_error"
        typer.echo(f"warning: {exc}; keeping what was recorded", err=True)
    finally:
        source.stop()
    overflows = getattr(source, "overflows", 0)
    if overflows:
        typer.echo(f"warning: the microphone input overflowed {overflows} times; some audio was lost", err=True)
    dropped = getattr(source, "dropped_blocks", 0)
    if dropped:
        typer.echo(f"warning: {dropped} audio blocks were dropped", err=True)
    if not size:
        raise CliError("no audio was recorded")
    if not trimmer:
        return size, reason
    trimmer.finish()
    if not trimmer.written:
        raise CliError("no speech detected")
    return trimmer.written, reason


def record(
    ctx: typer.Context,
    out: Path = typer.Option(Path("output.wav"), "--out", "-o", dir_okay=False, help="WAV file to write"),
    duration: float = typer.Option(10.0, "--duration", help="Seconds to record"),
    silence: int = SILENCE_OPTION,
) -> None:
    """Record this machine's default microphone to a 16 kHz mono 16-bit WAV file."""
    if not 0 < duration <= MAX_WAV_SECONDS:
        raise typer.BadParameter(f"must be between 0 and {MAX_WAV_SECONDS} seconds", param_hint="--duration")

    file: BinaryIO | None = None
    wav: wave.Wave_write | None = None

    def write(block: bytes) -> None:
        nonlocal file, wav
        if wav is None:
            # opened on the first block, so a microphone that fails to start leaves an old file alone
            out.parent.mkdir(parents=True, exist_ok=True)
            file = out.open("wb")  # noqa: SIM115 - both closed below
            wav = wave.open(file, "wb")  # noqa: SIM115
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(TARGET_RATE)
        wav.writeframes(block)  # rewrites the header each time: the file is playable even after a crash
        file.flush()

    try:
        try:
            size, reason = capture(ctx, duration, write, silence)
        finally:
            if wav is not None:
                wav.close()
            if file is not None:
                file.close()
    except OSError as exc:
        raise CliError(f"cannot write {out}: {exc}") from exc
    seconds = size / BYTES_PER_SECOND
    result = {"output": str(out), "duration_ms": size * 1000 // BYTES_PER_SECOND}
    if silence:
        result["stop_reason"] = reason
    done(ctx, f"recorded {seconds:.1f} s to {out}", result)
