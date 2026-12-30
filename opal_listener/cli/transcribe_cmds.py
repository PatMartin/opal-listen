"""opal listen transcribe audio|mic: speech-to-text to a file via POST /api/v1/transcribe.

The microphone is recorded here, on the machine running the CLI, then uploaded like any WAV."""

from __future__ import annotations

import tempfile
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

import httpx
import typer

from opal_listener.app_settings import get_app_settings
from opal_listener.cli.client import CliError
from opal_listener.cli.output import print_json, state
from opal_listener.cli.recording import BYTES_PER_SECOND, SILENCE_OPTION, capture, info
from opal_listener.service.audio.pcm import load_wav_bytes, write_wav_bytes

transcribe_app = typer.Typer(help="Transcribe a WAV file or the microphone to a text file.", no_args_is_help=True)


class Engine(StrEnum):
    VOSK = "vosk"
    WHISPER = "whisper"


OUT_OPTION = typer.Option(None, "--out", "-o", dir_okay=False, help="Output text file [default: out.<timestamp>.txt]")
ENGINE_OPTION = typer.Option(None, "--engine", help="Speech-to-text engine [default: server settings]")


def _timestamp() -> str:
    return datetime.now().strftime("%Y-%m-%d_%H-%M-%S")


def _upload(ctx: typer.Context, wav: bytes, name: str, engine: Engine | None) -> dict[str, Any]:
    api = state(ctx).api
    # long recordings take longer than the CLI's usual --timeout; only connecting stays bounded
    api.http.timeout = httpx.Timeout(None, connect=10.0)
    return api.post(
        "/api/v1/transcribe",
        files={"file": (name, wav, "audio/wav")},
        params={"engine": engine.value} if engine else {},
    )


def _write_result(ctx: typer.Context, result: dict[str, Any], out: Path) -> None:
    # print before writing so the text is not lost if the file cannot be written
    if not state(ctx).json_output:
        typer.echo(result["text"])
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(result["text"] + "\n", encoding="utf-8")
    except OSError as exc:
        raise CliError(f"cannot write {out}: {exc}") from exc
    if state(ctx).json_output:
        print_json({**result, "output": str(out)})
    else:
        info(ctx, f"saved to {out}")


@transcribe_app.command("audio")
def transcribe_audio(
    ctx: typer.Context,
    in_file: Path = typer.Option(
        ..., "--in", "-i", exists=True, dir_okay=False, readable=True, help="16-bit PCM .wav file"
    ),
    out: Path | None = OUT_OPTION,
    engine: Engine | None = ENGINE_OPTION,
) -> None:
    """Transcribe a .wav file."""
    out = out or Path(f"out.{_timestamp()}.txt")
    try:
        # 16 kHz mono is all the engines use; converting here keeps the upload small
        wav = write_wav_bytes(load_wav_bytes(in_file.read_bytes()))
    except ValueError as exc:
        raise CliError(f"{in_file}: {exc}") from exc
    _write_result(ctx, _upload(ctx, wav, in_file.name, engine), out)


def _record(ctx: typer.Context, duration: float, silence: int, longest: float) -> bytes:
    chunks: list[bytes] = []
    capture(ctx, duration, chunks.append, silence, longest)
    return b"".join(chunks)


@transcribe_app.command("mic")
def transcribe_mic(
    ctx: typer.Context,
    out: Path | None = OUT_OPTION,
    duration: float = typer.Option(30.0, "--duration", help="Seconds to record"),
    engine: Engine | None = ENGINE_OPTION,
    silence: int = SILENCE_OPTION,
) -> None:
    """Record from this machine's default microphone and transcribe it."""
    max_seconds = (get_app_settings().max_transcribe_bytes - 44) // BYTES_PER_SECOND
    if not 0 < duration <= max_seconds:
        raise typer.BadParameter(f"must be between 0 and {max_seconds} seconds", param_hint="--duration")
    # fail before recording, not after, when the server is down or rejects our credentials
    state(ctx).api.get("/api/v1/recognition/status")
    timestamp = _timestamp()
    out = out or Path(f"out.{timestamp}.txt")
    wav = write_wav_bytes(_record(ctx, duration, silence, max_seconds))
    transcribed = False
    try:
        _write_result(ctx, _upload(ctx, wav, "recording.wav", engine), out)
        transcribed = True
    finally:
        if not transcribed:
            _keep_recording(wav, out.parent / f"recording.{timestamp}.wav")


def _keep_recording(wav: bytes, path: Path) -> None:
    """The audio cannot be re-recorded: save it when transcription fails."""
    for candidate in (path, Path(tempfile.gettempdir()) / path.name):
        try:
            candidate.parent.mkdir(parents=True, exist_ok=True)
            candidate.write_bytes(wav)
        except OSError:
            continue
        typer.echo(f"recording kept in {candidate} (retry with: transcribe audio --in {candidate})", err=True)
        return
    typer.echo("warning: the recording could not be saved", err=True)
