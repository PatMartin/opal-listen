"""Tests for `WakewordEngine`, `TranscriptionEngine`, `VoskWakewordEngine`, and `VoskTranscriptionEngine`."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any, ClassVar

import pytest
from fastapi.testclient import TestClient
from pydantic import Field

from opal_listener.service.audio.pcm import iter_frames, load_wav_bytes
from opal_listener.service.providers import (
    EngineCapabilities,
    EngineOptionsModel,
    ProviderCheck,
    ProviderConfig,
    ProviderError,
    Transcriber,
    TranscriberUpdate,
    Transcript,
    TranscriptionEngine,
    VoskListenerProvider,
    VoskTranscriptionEngine,
    VoskWakewordEngine,
    WakewordDetector,
    WakewordEngine,
    WakewordEvent,
    WakewordEventKind,
    registry,
    vosk_provider,
)
from opal_listener.service.providers.manager import ProviderManager
from opal_listener.tests.conftest import FIXTURES_DIR, VOSK_MODEL, CliHarness, patch_settings, requires_vosk


def test_base_contracts_enforce_abstract_methods() -> None:
    with pytest.raises(TypeError):
        WakewordEngine()  # type: ignore[abstract]
    with pytest.raises(TypeError):
        TranscriptionEngine()  # type: ignore[abstract]

    class IncompleteWake(WakewordEngine):
        name = "incomplete_wake"

    class IncompleteTrans(TranscriptionEngine):
        name = "incomplete_trans"

    with pytest.raises(TypeError):
        IncompleteWake()  # type: ignore[abstract]
    with pytest.raises(TypeError):
        IncompleteTrans()  # type: ignore[abstract]


def test_base_contract_options_validation_and_convenience_helpers() -> None:
    class CustomOpts(EngineOptionsModel):
        beam_size: int = Field(default=5, ge=1, le=20)

    class StubDetector(WakewordDetector):
        def __init__(self, wakewords: Sequence[str]) -> None:
            self._ww = wakewords[0] if wakewords else "computer"
            self._seen = 0

        def accept(self, frame: bytes) -> list[WakewordEvent]:
            self._seen += 1
            return [WakewordEvent(WakewordEventKind.CANDIDATE, self._ww)] if self._seen == 1 else []

        def flush(self) -> list[WakewordEvent]:
            return [WakewordEvent(WakewordEventKind.CONFIRMED, self._ww, 0.92)]

        def reset(self) -> None:
            self._seen = 0

    class StubWakeEngine(WakewordEngine):
        name = "stub_wake"
        options_model: ClassVar[type[EngineOptionsModel]] = CustomOpts

        def __init__(self) -> None:
            self._loaded = False

        def check(self, config: ProviderConfig) -> list[ProviderCheck]:
            self.validate_options(config)
            return []

        def load(self, config: ProviderConfig) -> None:
            self.validate_options(config)
            self._loaded = True

        def is_loaded(self) -> bool:
            return self._loaded

        def create_wakeword_detector(self, wakewords: Sequence[str]) -> WakewordDetector:
            return StubDetector(wakewords)

    class StubTranscriber(Transcriber):
        def __init__(self, grammar: Sequence[str] | None) -> None:
            self._grammar = grammar
            self._bytes = 0

        def accept(self, frame: bytes) -> TranscriberUpdate:
            self._bytes += len(frame)
            return TranscriberUpdate()

        def finalize(self) -> Transcript:
            label = "constrained" if self._grammar is not None else "open"
            return Transcript(text=f"{label}:{self._bytes}", confidence=0.9)

    class StubTransEngine(TranscriptionEngine):
        name = "stub_trans"
        options_model: ClassVar[type[EngineOptionsModel]] = CustomOpts
        capabilities: ClassVar[EngineCapabilities] = EngineCapabilities(
            roles=frozenset({"transcription"}), supports_grammar=True
        )

        def __init__(self) -> None:
            self._loaded = False

        def check(self, config: ProviderConfig) -> list[ProviderCheck]:
            self.validate_options(config)
            return []

        def load(self, config: ProviderConfig) -> None:
            self.validate_options(config)
            self._loaded = True

        def is_loaded(self) -> bool:
            return self._loaded

        def create_transcriber(self, grammar: Sequence[str] | None = None) -> Transcriber:
            return StubTranscriber(grammar)

    wake = StubWakeEngine()
    trans = StubTransEngine()

    # Unloaded convenience helpers raise ProviderError
    with pytest.raises(ProviderError, match="not loaded"):
        wake.detect([b"\x00\x00"], ["computer"])
    with pytest.raises(ProviderError, match="not loaded"):
        trans.transcribe(b"\x00\x00")

    # Shared options dict with foreign keys is accepted; invalid own key raises ProviderError
    ok_cfg = ProviderConfig(options={"beam_size": 8, "foreign_key": "ignored"})
    assert wake.validate_options(ok_cfg).beam_size == 8
    with pytest.raises(ProviderError, match="beam_size"):
        wake.validate_options(ProviderConfig(options={"beam_size": 0}))

    wake.load(ok_cfg)
    trans.load(ok_cfg)
    events = wake.detect([b"\x01\x02", b"\x03\x04"], ["jarvis"])
    assert [e.kind for e in events] == [WakewordEventKind.CANDIDATE, WakewordEventKind.CONFIRMED]
    assert trans.transcribe(b"\x00" * 16, grammar=["hello"]).text == "constrained:16"
    assert trans.transcribe(b"\x00" * 8).text == "open:8"
    assert trans.info()["capabilities"]["supports_grammar"] is True


def test_vosk_role_isolation_and_registry_registration() -> None:
    wake = VoskWakewordEngine()
    trans = VoskTranscriptionEngine()
    combo = VoskListenerProvider()

    assert isinstance(wake, WakewordEngine) and not isinstance(wake, TranscriptionEngine)
    assert isinstance(trans, TranscriptionEngine) and not isinstance(trans, WakewordEngine)
    assert isinstance(combo, WakewordEngine) and isinstance(combo, TranscriptionEngine)

    assert wake.capabilities.roles == frozenset({"wakeword"})
    assert trans.capabilities.roles == frozenset({"transcription"})
    assert trans.capabilities.supports_grammar is True

    assert registry.available_wakeword_engines()["vosk_wakeword"] is VoskWakewordEngine
    assert "vosk_transcription" not in registry.available_wakeword_engines()
    assert registry.available_transcription_engines()["vosk_transcription"] is VoskTranscriptionEngine
    assert "vosk_wakeword" not in registry.available_transcription_engines()

    # ProviderManager rejects cross-role selection even via transient()
    mgr = ProviderManager(
        wakeword_factory=lambda _: VoskWakewordEngine(),
        transcription_factory=lambda _: VoskWakewordEngine(),  # type: ignore[arg-type,return-value]
    )
    with pytest.raises(ProviderError, match="cannot serve the transcription role"):
        mgr.transient("vosk_wakeword", role="transcription")


def test_vosk_engines_check_load_and_shared_model_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wake = VoskWakewordEngine()
    trans = VoskTranscriptionEngine()

    # Missing model path, non-existent directory, missing am/conf, invalid sample_rate & options
    assert not wake.check(ProviderConfig())[0].ok
    assert not wake.check(ProviderConfig(model_paths={"vosk_model": str(tmp_path / "missing")}))[0].ok
    empty_dir = tmp_path / "not_vosk"
    empty_dir.mkdir()
    assert "missing am/ or conf/" in trans.check(ProviderConfig(model_paths={"vosk_model": str(empty_dir)}))[0].detail
    assert not wake.check(ProviderConfig(sample_rate=0, model_paths={"vosk_model": str(empty_dir)}))[0].ok
    bad_opt = wake.check(
        ProviderConfig(model_paths={"vosk_model": str(empty_dir)}, options={"wakeword_trigger": "bogus"})
    )
    assert not bad_opt[0].ok and "wakeword_trigger" in bad_opt[0].detail

    # Valid fake model layout + mocked _vosk verifies shared _MODEL_CACHE loads Model(path) once
    model_dir = tmp_path / "fake_vosk"
    (model_dir / "am").mkdir(parents=True)
    (model_dir / "conf").mkdir(parents=True)

    load_calls: list[str] = []

    class FakeModel:
        def __init__(self, path: str) -> None:
            load_calls.append(path)

        def vosk_model_find_word(self, word: str) -> int:
            return 1 if word != "oovword" else -1

    class FakeVoskMod:
        Model = FakeModel

    vosk_provider.clear_model_cache()
    monkeypatch.setattr(vosk_provider, "_vosk", lambda: FakeVoskMod)
    cfg = ProviderConfig(
        model_paths={"vosk_model": str(model_dir)},
        options={"wakeword_trigger": "final", "wakeword_distractors": ["commuter", "oovword"]},
    )
    assert wake.check(cfg)[0].ok and trans.check(cfg)[0].ok
    wake.load(cfg)
    trans.load(cfg)
    assert len(load_calls) == 1  # shared across VoskWakewordEngine and VoskTranscriptionEngine
    assert wake.is_loaded() and trans.is_loaded()
    assert wake._trigger_on_partial is False
    assert wake._distractors == ["commuter"]
    assert wake.missing_words(["computer", "oovword"]) == ["oovword"]
    wake.unload()
    assert not wake.is_loaded() and trans.is_loaded()
    vosk_provider.clear_model_cache()


@pytest.mark.vosk
@requires_vosk
def test_vosk_engines_end_to_end_real_audio(client: TestClient, cli: CliHarness) -> None:
    """Real Vosk model: standalone VoskWakewordEngine + VoskTranscriptionEngine AND split-role service."""
    cfg = ProviderConfig(
        model_paths={"vosk_model": str(VOSK_MODEL)},
        options={"wakeword_trigger": "partial", "wakeword_distractors": ["commuter", "compute"]},
    )
    wake = VoskWakewordEngine()
    trans = VoskTranscriptionEngine()
    wake.load(cfg)
    trans.load(cfg)

    pcm = load_wav_bytes((FIXTURES_DIR / "golden_kitchen_light_on.wav").read_bytes())
    events = wake.detect(iter_frames(pcm, 100), ["computer", "opal"])
    confirmed = [e for e in events if e.kind is WakewordEventKind.CONFIRMED]
    assert confirmed and confirmed[0].wakeword == "computer"

    commuter_pcm = load_wav_bytes((FIXTURES_DIR / "nowake_commuter.wav").read_bytes())
    commuter_events = wake.detect(iter_frames(commuter_pcm, 100), ["computer"])
    assert not any(e.kind is WakewordEventKind.CONFIRMED for e in commuter_events)

    constrained = trans.transcribe(pcm, grammar=["computer", "turn on the kitchen light"])
    assert "turn on the kitchen light" in constrained.text
    open_tx = trans.transcribe(pcm, grammar=None)
    assert open_tx.text

    # Select the two dedicated single-role engines in ListenerService via settings
    patch_settings(client, wakeword_engine="vosk_wakeword", transcription_engine="vosk_transcription")
    svc: Any = client.app.state.listener
    w_eng, t_eng = svc.engines_for(svc.snapshot)
    assert type(w_eng) is VoskWakewordEngine
    assert type(t_eng) is VoskTranscriptionEngine
    assert w_eng is not t_eng

    res = cli(
        "test",
        "audio",
        str(FIXTURES_DIR / "golden_kitchen_light_on.wav"),
        "--require-wakeword",
        "--expect-intent",
        "light_turn_on",
    )
    assert res.exit_code == 0, res.output

    # Cross-role assignment is rejected by settings validation
    bad = cli("config", "setting", "set", "--name", "transcription_engine", "--value", "vosk_wakeword")
    assert bad.exit_code != 0
