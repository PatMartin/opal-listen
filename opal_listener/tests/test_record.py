"""`opal listen record`: local microphone capture to a WAV file, declared in x-opal-local-cli."""

from __future__ import annotations

import wave
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from opal_listener.service.audio import capture
from opal_listener.service.audio.capture import AudioCaptureError, AudioFrame
from opal_listener.tests.conftest import CliHarness, FakeMic, ScriptedMic

QUIET, SPEECH, NOISE = 20, 8000, 600


def _wav_info(path: Path) -> tuple[int, int, int, int]:
    with wave.open(str(path)) as wav:
        return wav.getframerate(), wav.getnchannels(), wav.getsampwidth() * 8, wav.getnframes()


@pytest.fixture
def offline(cli: CliHarness, monkeypatch: pytest.MonkeyPatch) -> CliHarness:
    """`record` must not need the server."""
    monkeypatch.setattr(cli.client, "request", lambda *a, **k: pytest.fail("record must not call the API"))
    return cli


def test_record_defaults_overwrite_output_wav(offline: CliHarness, in_tmp: Path, use_mic: Any) -> None:
    (in_tmp / "output.wav").write_bytes(b"old")
    mic = use_mic(FakeMic())

    body = offline.json("record")

    assert body == {"output": "output.wav", "duration_ms": 10000}
    assert _wav_info(in_tmp / "output.wav") == (16000, 1, 16, 160000)
    assert mic.stopped


def test_record_out_and_duration(offline: CliHarness, in_tmp: Path, use_mic: Any) -> None:
    use_mic(FakeMic())

    result = offline("record", "--out", "takes/name.wav", "--duration", "60")

    assert result.exit_code == 0 and "recorded 60.0 s to takes/name.wav" in result.output
    assert _wav_info(in_tmp / "takes" / "name.wav")[3] == 60 * 16000


@pytest.mark.parametrize(
    "interrupt", [KeyboardInterrupt(), AudioCaptureError("device unplugged")], ids=["ctrl-c", "mic-lost"]
)
def test_record_keeps_partial_audio(
    offline: CliHarness, in_tmp: Path, use_mic: Any, interrupt: BaseException
) -> None:
    use_mic(FakeMic(after=5, interrupt=interrupt))

    assert offline("record").exit_code == 0
    assert _wav_info(in_tmp / "output.wav")[3] == 5 * 1600


@pytest.mark.parametrize(
    ("parts", "background", "saved_ms"),
    [
        ([(1, QUIET), (1, SPEECH)], QUIET, 1600),
        ([(1, QUIET), (0.5, SPEECH), (1.5, QUIET), (0.5, SPEECH)], QUIET, 3100),
        ([(1, SPEECH)], QUIET, 1300),
        ([(1, NOISE), (1, SPEECH)], NOISE, 1600),
        ([(0.5, QUIET), (12, SPEECH)], QUIET, 12600),
    ],
    ids=["trims-both-ends", "keeps-pauses", "speaks-at-once", "noisy-room", "beyond-default-duration"],
)
def test_record_until_silence(
    offline: CliHarness, in_tmp: Path, use_mic: Any, parts: list, background: int, saved_ms: int
) -> None:
    use_mic(ScriptedMic(*parts, background=background))

    body = offline.json("record", "--silence", "2")

    assert body == {"output": "output.wav", "duration_ms": saved_ms, "stop_reason": "silence"}
    assert _wav_info(in_tmp / "output.wav")[3] == saved_ms * 16


@pytest.mark.parametrize(
    ("args", "mic", "saved_ms", "reason"),
    [
        (["--duration", "3"], ScriptedMic((0.5, QUIET), (60, SPEECH)), 2800, "duration"),
        ([], ScriptedMic((0.5, QUIET), (2, SPEECH), after=40, interrupt=KeyboardInterrupt()), 2600, "interrupted"),
    ],
    ids=["typed-duration-still-limits", "ctrl-c"],
)
def test_record_until_silence_ended_early(
    offline: CliHarness, in_tmp: Path, use_mic: Any, args: list, mic: ScriptedMic, saved_ms: int, reason: str
) -> None:
    use_mic(mic)

    body = offline.json("record", "--silence", "9", *args)

    assert (body["duration_ms"], body["stop_reason"]) == (saved_ms, reason)


@pytest.mark.parametrize("sound", [(3, QUIET), (2, 800, 50.0)], ids=["quiet", "mains-hum"])
def test_record_until_silence_without_speech_writes_nothing(
    offline: CliHarness, in_tmp: Path, use_mic: Any, sound: tuple
) -> None:
    (in_tmp / "output.wav").write_bytes(b"old")
    use_mic(ScriptedMic((1, QUIET), sound))

    result = offline("record", "--silence", "1", "--duration", "3")

    assert result.exit_code == 1 and "no speech detected" in result.output
    assert (in_tmp / "output.wav").read_bytes() == b"old"


def test_record_warns_when_the_input_overflows(offline: CliHarness, in_tmp: Path, use_mic: Any) -> None:
    mic = use_mic(FakeMic())
    mic.overflows = 3

    result = offline("record", "--duration", "1")

    assert result.exit_code == 0 and "overflowed 3 times" in result.output


@pytest.mark.parametrize("frame_ms", [20, 100, 500])
def test_microphone_buffers_more_than_one_block(monkeypatch: pytest.MonkeyPatch, frame_ms: int) -> None:
    sd = MagicMock()
    sd.query_devices.return_value = {"name": "usb mic", "default_samplerate": 48000.0}
    monkeypatch.setattr(capture, "_sounddevice", lambda: sd)

    capture.MicrophoneSource(frame_ms=frame_ms).start()

    opened = sd.InputStream.call_args.kwargs
    assert opened["latency"] >= max(0.2, 2 * opened["blocksize"] / opened["samplerate"])


def test_record_leaves_the_old_file_when_nothing_is_captured(
    offline: CliHarness, in_tmp: Path, use_mic: Any
) -> None:
    (in_tmp / "output.wav").write_bytes(b"old")
    use_mic(FakeMic(after=0, interrupt=AudioCaptureError("cannot open microphone")))

    result = offline("record")

    assert result.exit_code == 1 and "cannot open microphone" in result.output
    assert (in_tmp / "output.wav").read_bytes() == b"old"


def test_record_file_is_playable_while_recording(offline: CliHarness, in_tmp: Path, use_mic: Any) -> None:
    on_disk: list[int] = []

    class Watching(FakeMic):
        def read(self, timeout: float) -> AudioFrame | None:
            if self.reads:
                on_disk.append(_wav_info(in_tmp / "output.wav")[3])
            return super().read(timeout)

    use_mic(Watching())

    assert offline("record", "--duration", "0.3").exit_code == 0
    assert on_disk == [1600, 3200]


@pytest.mark.parametrize("duration", ["0", "-1", "nan", "inf"])
def test_record_rejects_bad_durations(offline: CliHarness, in_tmp: Path, duration: str) -> None:
    assert offline("record", "--duration", duration).exit_code == 2
    assert not (in_tmp / "output.wav").exists()
