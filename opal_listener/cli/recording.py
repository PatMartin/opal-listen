"""Microphone capture on the machine running the CLI: `opal listen record`, also used by `transcribe mic`.

`record` has no HTTP operation; it is declared in the contract's `x-opal-local-cli`."""

from __future__ import annotations

import time
import wave
from collections.abc import Callable
from pathlib import Path
from typing import BinaryIO

import typer

from opal_listener.cli.client import CliError
from opal_listener.cli.output import done, state
from opal_listener.service.audio.capture import AudioCaptureError, AudioSource, MicrophoneSource
from opal_listener.service.audio.pcm import TARGET_RATE

BYTES_PER_SECOND = TARGET_RATE * 2
MAX_WAV_SECONDS = (2**32 - 45) // BYTES_PER_SECOND  # WAV sizes are 32-bit
STALL_SECONDS = 5.0


def mic_factory() -> AudioSource:
    """Tests replace this with a scripted audio source."""
    return MicrophoneSource(frame_ms=100, max_queue=100)


def info(ctx: typer.Context, message: str) -> None:
    if not state(ctx).json_output:
        typer.echo(message, err=True)


def capture(ctx: typer.Context, duration: float, sink: Callable[[bytes], object]) -> int:
    """Feed `duration` seconds of 16 kHz mono PCM to `sink`, block by block, and return the byte count.
    Ctrl-C, or a microphone failure after the first block, ends early and keeps the audio."""
    target = int(duration * TARGET_RATE) * 2
    source = mic_factory()
    size = 0
    try:
        source.start()
        info(ctx, f"recording {duration:g} s from '{source.description}' (Ctrl-C to stop early)")
        last_frame = time.monotonic()
        while size < target:
            frame = source.read(0.5)
            if frame is None:
                if time.monotonic() - last_frame > STALL_SECONDS:
                    raise AudioCaptureError("microphone stopped delivering audio")
                continue
            last_frame = time.monotonic()
            block = frame.pcm[: target - size]
            sink(block)
            size += len(block)
    except KeyboardInterrupt:
        info(ctx, "recording stopped")
    except AudioCaptureError as exc:
        if not size:
            raise CliError(str(exc)) from exc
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
    return size


def record(
    ctx: typer.Context,
    out: Path = typer.Option(Path("output.wav"), "--out", "-o", dir_okay=False, help="WAV file to write"),
    duration: float = typer.Option(10.0, "--duration", help="Seconds to record"),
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
            size = capture(ctx, duration, write)
        finally:
            if wav is not None:
                wav.close()
            if file is not None:
                file.close()
    except OSError as exc:
        raise CliError(f"cannot write {out}: {exc}") from exc
    seconds = size / BYTES_PER_SECOND
    done(
        ctx,
        f"recorded {seconds:.1f} s to {out}",
        {"output": str(out), "duration_ms": size * 1000 // BYTES_PER_SECOND},
    )
