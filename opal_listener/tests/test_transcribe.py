"""Open-dictation transcription: POST /api/v1/transcribe and `opal listen transcribe audio|mic`."""

from __future__ import annotations

import io
import sys
import wave
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from opal_listener.cli import transcribe_cmds
from opal_listener.service.audio.capture import AudioFrame, AudioSource
from opal_listener.service.audio.pcm import write_wav_bytes
from opal_listener.service.listener_service import ListenerService
from opal_listener.service.providers import manager
from opal_listener.service.providers.base import ProviderConfig, ProviderError, Transcript
from opal_listener.service.providers.whisper_refiner import FasterWhisperRefiner
from opal_listener.tests.conftest import CliHarness, log_counts, patch_settings, tone_frame

WAV = write_wav_bytes(tone_frame() * 10)


class FakeWhisper:
    fail = False

    def load(self, config: Any) -> None:
        if self.fail:
            raise ProviderError("faster-whisper not installed")

    def transcribe(self, pcm: bytes) -> Transcript:
        return Transcript(text="Whisper heard this.", confidence=0.8)


@pytest.fixture
def whisper(monkeypatch: pytest.MonkeyPatch) -> type[FakeWhisper]:
    monkeypatch.setattr(FakeWhisper, "fail", False)
    monkeypatch.setattr(manager, "create_refiner", lambda name: FakeWhisper())
    return FakeWhisper


def _post(client: TestClient, data: bytes = WAV, **params: Any) -> Any:
    return client.post("/api/v1/transcribe", files={"file": ("a.wav", data, "audio/wav")}, params=params)


# --- API -----------------------------------------------------------------------------------------


def test_transcribe_is_open_dictation_and_leaves_no_trace(
    client: TestClient, service: ListenerService, fake_provider: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    grammars: list[Any] = []
    blocks: list[int] = []
    original = fake_provider.create_transcriber

    def create(self: Any, grammar: Any) -> Any:
        grammars.append(grammar)
        transcriber = original(self, grammar)
        transcriber.accept = lambda frame: blocks.append(len(frame))
        return transcriber

    monkeypatch.setattr(fake_provider, "create_transcriber", create)
    fake_provider.script.append("turn on the kitchen light")
    before = log_counts(client)["total"]

    body = _post(client).json()

    assert body == {"text": "turn on the kitchen light", "engine": "fake", "confidence": 0.95, "duration_ms": 1000}
    assert grammars == [None]
    assert len(blocks) == 10  # fed block by block so endpointing engines keep every segment
    assert log_counts(client)["total"] == before
    assert service.event_publisher.events == []  # type: ignore[attr-defined]


def test_transcribe_rejects_bad_and_oversized_audio(
    client: TestClient, service: ListenerService, fake_provider: Any
) -> None:
    assert _post(client, b"not a wav").status_code == 422
    assert _post(client, engine="nope").status_code == 422
    service.app_settings.max_upload_bytes = 100  # the test_audio cap does not apply here
    assert _post(client).status_code == 200
    service.app_settings.max_transcribe_bytes = len(WAV) - 1
    response = _post(client)
    assert response.status_code == 422 and "exceeds" in response.text


def test_engine_selection(
    client: TestClient, fake_provider: Any, whisper: type[FakeWhisper], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _post(client).json()["engine"] == "fake"
    assert _post(client, engine="whisper").json()["text"] == "Whisper heard this."

    patch_settings(client, stt_refiner="faster_whisper")
    assert _post(client).json()["engine"] == "whisper"

    svc: ListenerService = client.app.state.listener  # type: ignore[attr-defined]
    requested: list[str] = []
    original = svc._engines.engine_for

    def engine_for(name: str, config: Any, *, role: str) -> Any:
        requested.append(name)
        return original("fake", config, role=role)

    monkeypatch.setattr(svc._engines, "engine_for", engine_for)
    assert _post(client, engine="vosk").status_code == 200
    assert requested == ["vosk_transcription"]


def test_unavailable_engine_is_503(client: TestClient, fake_provider: Any, whisper: type[FakeWhisper]) -> None:
    whisper.fail = True
    response = _post(client, engine="whisper")
    assert response.status_code == 503 and "not installed" in response.text


def test_whisper_dictation_drops_the_command_prompt_but_refinement_keeps_it() -> None:
    calls: list[dict[str, Any]] = []

    class Model:
        def transcribe(self, audio: Any, **kwargs: Any) -> Any:
            calls.append(kwargs)
            return iter([]), None

    refiner = FasterWhisperRefiner()
    refiner._model, refiner._prompt = Model(), "open bashtop"
    draft = Transcript(text="draft")

    assert refiner.transcribe(b"\x00\x00").text == ""
    assert refiner.refine(b"\x00\x00", draft) is draft
    assert [(c["initial_prompt"], c["vad_filter"], c["beam_size"]) for c in calls] == [
        (None, True, 5),
        ("open bashtop", False, 1),
    ]


@pytest.mark.parametrize(
    ("device", "compute_type", "gpus", "gpu_broken", "loaded"),
    [
        ("auto", "float16", 1, False, ("cuda", "float16")),
        ("auto", "float16", 1, True, ("cpu", "int8")),
        ("auto", "int8", 0, False, ("cpu", "int8")),
        ("cpu", "int8", 1, False, ("cpu", "int8")),
        ("cuda", "int8", 1, False, ("cuda", "int8")),
    ],
    ids=["gpu", "broken-gpu-falls-back", "no-gpu", "forced-cpu", "forced-gpu"],
)
def test_whisper_device_selection(
    monkeypatch: pytest.MonkeyPatch,
    device: str,
    compute_type: str,
    gpus: int,
    gpu_broken: bool,
    loaded: tuple[str, str],
) -> None:
    class Model:
        def __init__(self, name: str, *, device: str, compute_type: str) -> None:
            self.used = (device, compute_type)

        def transcribe(self, audio: Any, **kwargs: Any) -> Any:
            if gpu_broken and self.used[0] == "cuda":
                raise RuntimeError("Library libcublas.so.12 is not found")
            return iter([]), None

    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=Model))
    monkeypatch.setitem(sys.modules, "ctranslate2", SimpleNamespace(get_cuda_device_count=lambda: gpus))
    refiner = FasterWhisperRefiner()

    refiner.load(ProviderConfig(options={"whisper_device": device, "whisper_compute_type": compute_type}))

    assert refiner._model.used == loaded


# --- CLI -----------------------------------------------------------------------------------------


class FakeMic(AudioSource):
    """Delivers 100 ms blocks forever; raises `interrupt` after `after` blocks when given."""

    description = "fake mic"

    def __init__(self, after: int = 0, interrupt: BaseException | None = None) -> None:
        self.after, self.interrupt, self.reads, self.stopped = after, interrupt, 0, False

    def start(self) -> None:
        pass

    def stop(self) -> None:
        self.stopped = True

    def read(self, timeout: float) -> AudioFrame | None:
        if self.interrupt and self.reads == self.after:
            raise self.interrupt
        self.reads += 1
        return AudioFrame(tone_frame(), 0.0)


@pytest.fixture
def in_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _use_mic(monkeypatch: pytest.MonkeyPatch, mic: FakeMic) -> FakeMic:
    monkeypatch.setattr(transcribe_cmds, "mic_factory", lambda: mic)
    return mic


def test_cli_audio_converts_and_writes_out(cli: CliHarness, fake_provider: Any, in_tmp: Path) -> None:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(2)
        wav.setsampwidth(2)
        wav.setframerate(48000)
        wav.writeframes(b"\x00\x00" * 2 * 48000)
    (in_tmp / "in.wav").write_bytes(buf.getvalue())
    fake_provider.script.extend(["hello there", "again"])

    body = cli.json("transcribe", "audio", "--in", "in.wav", "--out", "notes/a.txt")
    assert body["duration_ms"] == 1000 and body["output"] == "notes/a.txt"
    assert (in_tmp / "notes" / "a.txt").read_text() == "hello there\n"

    result = cli("transcribe", "audio", "-i", "in.wav")
    assert result.exit_code == 0 and "again" in result.output
    [default] = in_tmp.glob("out.????-??-??_??-??-??.txt")
    assert default.read_text() == "again\n"


@pytest.mark.parametrize(
    ("mic", "duration_ms"),
    [(FakeMic(), 2000), (FakeMic(after=5, interrupt=KeyboardInterrupt()), 500)],
    ids=["full-duration", "ctrl-c-keeps-audio"],
)
def test_cli_mic_records_then_transcribes(
    cli: CliHarness, fake_provider: Any, in_tmp: Path, monkeypatch: pytest.MonkeyPatch, mic: FakeMic, duration_ms: int
) -> None:
    _use_mic(monkeypatch, mic)
    fake_provider.script.append("from the mic")

    body = cli.json("transcribe", "mic", "--duration", "2")

    assert body["duration_ms"] == duration_ms and mic.stopped
    assert (in_tmp / body["output"]).read_text() == "from the mic\n"
    assert not list(in_tmp.glob("*.wav"))


def test_cli_mic_keeps_the_recording_when_transcription_fails(
    cli: CliHarness, whisper: type[FakeWhisper], in_tmp: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _use_mic(monkeypatch, FakeMic())
    whisper.fail = True

    result = cli("transcribe", "mic", "--duration", "1", "--engine", "whisper", "--out", "a.txt")

    assert result.exit_code == 1 and "503" in result.output
    [kept] = in_tmp.glob("recording.*.wav")
    with wave.open(str(kept)) as wav:
        assert wav.getnframes() == 16000
    assert not (in_tmp / "a.txt").exists()


def test_cli_mic_checks_duration_and_server_before_recording(
    cli: CliHarness, in_tmp: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(transcribe_cmds, "mic_factory", lambda: pytest.fail("must not record"))
    assert cli("transcribe", "mic", "--duration", "0").exit_code == 2
    assert cli("transcribe", "mic", "--duration", "100000").exit_code == 2

    def unreachable(*args: Any, **kwargs: Any) -> Any:
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(cli.client, "request", unreachable)
    result = cli("transcribe", "mic")
    assert result.exit_code == 1 and "cannot reach" in result.output
