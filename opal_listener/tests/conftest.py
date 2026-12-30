"""Shared fixtures: isolated SQLite per test, FastAPI TestClient, CLI runner wired to the TestClient."""

from __future__ import annotations

import math
import struct
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from opal_listener.app_settings import PACKAGE_DIR, AppSettings
from opal_listener.cli import client as cli_client
from opal_listener.cli import recording
from opal_listener.cli.main import app as cli_app
from opal_listener.data.db import Database
from opal_listener.main import create_app
from opal_listener.service.audio.capture import AudioFrame, AudioSource
from opal_listener.service.listener_service import ListenerService
from opal_listener.service.providers import manager
from opal_listener.service.providers.base import ProviderError, Transcript
from opal_listener.service.providers.fake_provider import FakeListenerProvider


class RecordingEventPublisher:
    """Test double for EventPublisher: records (topic, payload) pairs instead of using ZeroMQ."""

    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []
        self.connected = False
        self.closed = False
        # same accounting surface as HttpEventPublisher/ZmqEventPublisher
        self.accepted = 0
        self.delivered = 0
        self.delivery_failures = 0

    def connect(self) -> None:
        self.connected = True

    def publish(self, topic: str, payload: dict[str, Any]) -> None:
        self.events.append((topic, payload))
        self.accepted += 1
        self.delivered += 1

    def stats(self) -> dict[str, float]:
        return {
            "events_accepted": float(self.accepted),
            "events_delivered": float(self.delivered),
            "event_delivery_failures": float(self.delivery_failures),
        }

    def close(self) -> None:
        self.closed = True


VOSK_MODEL = Path(AppSettings().vosk_model_path)
HAS_VOSK_MODEL = (VOSK_MODEL / "am").is_dir()
TESTS_DIR = Path(__file__).resolve().parent
FIXTURES_DIR = TESTS_DIR / "audio" / "fixtures"

requires_vosk = pytest.mark.skipif(not HAS_VOSK_MODEL, reason=f"Vosk model not found at {VOSK_MODEL}")


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if item.get_closest_marker("vosk") and not HAS_VOSK_MODEL:
            item.add_marker(pytest.mark.skip(reason=f"Vosk model not found at {VOSK_MODEL}"))


def make_settings(tmp_path: Path, **overrides: Any) -> AppSettings:
    return AppSettings(
        data_dir=tmp_path / "data",
        config_dir=overrides.pop("config_dir", PACKAGE_DIR / "config"),
        vosk_model_path=str(VOSK_MODEL),
        **overrides,
    )


@pytest.fixture
def app_settings(tmp_path: Path) -> AppSettings:
    return make_settings(tmp_path)


@pytest.fixture
def service(app_settings: AppSettings) -> Iterator[ListenerService]:
    app_settings.ensure_dirs()
    svc = ListenerService(Database(app_settings.database_url), app_settings, event_publisher=RecordingEventPublisher())
    yield svc
    svc.shutdown()
    svc.db.dispose()


@pytest.fixture
def client(service: ListenerService, app_settings: AppSettings) -> Iterator[TestClient]:
    with TestClient(create_app(app_settings, service)) as test_client:
        yield test_client


def patch_settings(client: TestClient, **changes: Any) -> Any:
    """Set several settings via per-key PUT (the v2 contract retired collection PATCH).

    Returns the response of the last key written (all writes are expected to succeed).
    """
    response = None
    for key, value in changes.items():
        etag = client.get("/api/v1/config/setting/").headers["etag"]
        response = client.put(f"/api/v1/config/setting/{key}", json={"value": value}, headers={"If-Match": etag})
        assert response.status_code == 200, response.text
    return client.get("/api/v1/config/setting/")


def etag_of(client: TestClient, path: str) -> str:
    return client.get(path).headers["etag"]


def log_counts(client: TestClient) -> dict[str, int]:
    """Recognition-log totals read straight from the DB (v1.7.1 dropped the /api/v1/log routes)."""
    from opal_listener.service import recognition_store

    svc: ListenerService = client.app.state.listener  # type: ignore[attr-defined]
    with svc.db.session() as session:
        return recognition_store.count_logs(session)


def list_logs(
    client: TestClient, limit: int = 100, intent_name: str | None = None, matched: bool | None = None
) -> list[Any]:
    """Recognition-log rows (newest first) read straight from the DB."""
    from opal_listener.service import recognition_store

    svc: ListenerService = client.app.state.listener  # type: ignore[attr-defined]
    with svc.db.session() as session:
        return recognition_store.list_logs(session, limit, intent_name, matched)


def get_log_row(client: TestClient, log_id: int) -> Any:
    """One recognition-log row by id, straight from the DB."""
    from opal_listener.models.tables import RecognitionLog

    svc: ListenerService = client.app.state.listener  # type: ignore[attr-defined]
    with svc.db.session() as session:
        return session.get(RecognitionLog, log_id)


@pytest.fixture
def fake_provider(client: TestClient) -> Iterator[type[FakeListenerProvider]]:
    """Switch the running service to the deterministic fake provider."""
    FakeListenerProvider.script.clear()
    FakeListenerProvider.fail_load = False
    FakeListenerProvider.wakeword_confidence = 0.9
    response = patch_settings(client, listener_provider="fake")
    assert response.status_code == 200, response.text
    yield FakeListenerProvider
    FakeListenerProvider.script.clear()
    FakeListenerProvider.fail_load = False


class CliHarness:
    def __init__(self, test_client: TestClient) -> None:
        self.runner = CliRunner()
        self.client = test_client

    def __call__(self, *args: str, input: str | None = None) -> Any:
        return self.runner.invoke(cli_app, ["listen", *args], input=input, catch_exceptions=False)

    def json(self, *args: str) -> Any:
        import json

        result = self(*("--json", *args))
        assert result.exit_code == 0, result.output
        return json.loads(result.output)


@pytest.fixture
def cli(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> CliHarness:
    monkeypatch.setattr(cli_client, "client_factory", lambda base_url, timeout: client)
    return CliHarness(client)


class FakeWhisper:
    """Stand-in for the faster-whisper refiner; set `fail` to simulate the missing extra."""

    fail = False

    def load(self, config: Any) -> None:
        if self.fail:
            raise ProviderError("faster-whisper not installed")

    def refine(self, pcm: bytes, draft: Transcript) -> Transcript:
        return draft

    def transcribe(self, pcm: bytes) -> Transcript:
        return Transcript(text="Whisper heard this.", confidence=0.8)


@pytest.fixture
def whisper(monkeypatch: pytest.MonkeyPatch) -> type[FakeWhisper]:
    monkeypatch.setattr(FakeWhisper, "fail", False)
    monkeypatch.setattr(manager, "create_refiner", lambda name: FakeWhisper())
    return FakeWhisper


# --- synthetic audio -----------------------------------------------------------------------------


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


class ScriptedMic(FakeMic):
    """Plays (seconds, amplitude) or (seconds, amplitude, hertz) parts in turn, then `background` forever."""

    def __init__(self, *parts: tuple[float, ...], background: int = 20, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.blocks = [
            tone_frame(amplitude=int(part[1]), freq=part[2] if len(part) > 2 else 440.0)
            for part in parts
            for _ in range(round(part[0] * 10))
        ]
        self.background = tone_frame(amplitude=background)

    def read(self, timeout: float) -> AudioFrame | None:
        super().read(timeout)  # counts the reads and raises the interrupt
        return AudioFrame(self.blocks[self.reads - 1] if self.reads <= len(self.blocks) else self.background, 0.0)


@pytest.fixture
def in_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Run with a temporary current directory, for commands that write default filenames."""
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.fixture
def use_mic(monkeypatch: pytest.MonkeyPatch) -> Callable[[AudioSource], AudioSource]:
    """Make the CLI record from a test source instead of the real microphone."""

    def use(mic: AudioSource) -> AudioSource:
        monkeypatch.setattr(recording, "mic_factory", lambda: mic)
        return mic

    return use


def tone_frame(ms: int = 100, amplitude: int = 8000, freq: float = 440.0, rate: int = 16000) -> bytes:
    n = rate * ms // 1000
    return struct.pack(f"<{n}h", *(int(amplitude * math.sin(2 * math.pi * freq * i / rate)) for i in range(n)))


def silence_frame(ms: int = 100, rate: int = 16000) -> bytes:
    return b"\x00\x00" * (rate * ms // 1000)


@pytest.fixture
def frames() -> dict[str, Callable[..., bytes]]:
    return {"tone": tone_frame, "silence": silence_frame}
