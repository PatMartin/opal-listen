"""Speech-engine abstractions: pluggable wakeword detection and speech-to-text engines.

`WakewordEngine` and `TranscriptionEngine` are independently selectable roles (the
`wakeword_engine` / `transcription_engine` settings); `ListenerProvider` is the combined
compatibility interface implemented by engines like Vosk that serve both. The
listener_service only depends on these interfaces. Engines receive 16 kHz mono int16 PCM.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, ValidationError

EngineRole = Literal["wakeword", "transcription", "refiner"]


class ProviderError(RuntimeError):
    pass


class EngineCapabilities(BaseModel):
    """Static capability descriptor advertised by an Engine class."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    roles: frozenset[EngineRole]
    sample_rates: tuple[int, ...] = (16000,)
    supports_grammar: bool = False
    supports_partials: bool = False
    supports_word_timestamps: bool = False
    supports_endpointing: bool = False


class EngineOptionsModel(BaseModel):
    """Base Pydantic schema for engine-specific keys in ProviderConfig.options.

    `extra='ignore'` lets each engine validate its own keys from the shared
    ProviderConfig.options dictionary while ignoring keys belonging to other roles.
    """

    model_config = ConfigDict(extra="ignore", frozen=True)


class WakewordEventKind(StrEnum):
    CANDIDATE = "candidate"  # early (partial) hit: open a command session, confidence may be unknown
    CONFIRMED = "confirmed"  # final hit with confidence
    REJECTED = "rejected"  # a previous candidate was not confirmed


@dataclass(frozen=True)
class WakewordEvent:
    kind: WakewordEventKind
    wakeword: str | None
    confidence: float | None = None
    end_offset_ms: int | None = None  # end of the wakeword relative to detector start, when known


@dataclass(frozen=True)
class Transcript:
    text: str
    confidence: float | None = None
    words: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True)
class TranscriberUpdate:
    partial: str | None = None
    endpoint: bool = False  # engine detected end of utterance
    final_text: str | None = None


@dataclass(frozen=True)
class ProviderConfig:
    model_paths: dict[str, str] = field(default_factory=dict)
    sample_rate: int = 16000
    options: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ProviderCheck:
    name: str
    ok: bool
    detail: str
    severity: str = "error"  # severity when not ok: "error" | "warning"


class WakewordDetector(ABC):
    @abstractmethod
    def accept(self, frame: bytes) -> list[WakewordEvent]: ...

    @abstractmethod
    def flush(self) -> list[WakewordEvent]:
        """Finalize pending audio; must resolve any outstanding candidate."""

    @abstractmethod
    def reset(self) -> None: ...


class Transcriber(ABC):
    @abstractmethod
    def accept(self, frame: bytes) -> TranscriberUpdate: ...

    @abstractmethod
    def finalize(self) -> Transcript: ...


class Engine(ABC):
    """Shared lifecycle and validation contract for a selectable speech engine.

    Engines are long-lived: `load()` models once, then spawn per-session workers
    (WakewordDetector / Transcriber). All engines receive 16 kHz mono int16 PCM frames.
    """

    name: ClassVar[str]
    capabilities: ClassVar[EngineCapabilities] = EngineCapabilities(roles=frozenset())
    options_model: ClassVar[type[BaseModel]] = EngineOptionsModel

    @classmethod
    def validate_options(cls, config: ProviderConfig) -> Any:
        """Validate engine-specific options in `config.options` against `cls.options_model`."""
        try:
            return cls.options_model.model_validate(config.options)
        except ValidationError as exc:
            first = exc.errors()[0]
            loc = ".".join(str(p) for p in first.get("loc", ()))
            detail = f"{loc}: {first.get('msg')}" if loc else str(first.get("msg"))
            raise ProviderError(f"invalid options for engine '{cls.name}': {detail}") from exc

    @abstractmethod
    def load(self, config: ProviderConfig) -> None:
        """Load models and apply `config`. Must be idempotent for an unchanged config."""

    @abstractmethod
    def is_loaded(self) -> bool: ...

    def unload(self) -> None:  # noqa: B027 - optional hook
        pass

    @abstractmethod
    def check(self, config: ProviderConfig) -> list[ProviderCheck]:
        """Cheap readiness and option checks (e.g. model paths) that do not load models."""

    def info(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "loaded": self.is_loaded(),
            "capabilities": self.capabilities.model_dump(mode="json"),
        }


class WakewordEngine(Engine):
    """Base contract for a pluggable wakeword-detection engine (e.g. Vosk KWS, openWakeWord).

    Implementations must:
    - set a unique class attribute `name: ClassVar[str]`
    - implement `check(config)`, `load(config)`, and `is_loaded()`
    - implement `create_wakeword_detector(wakewords)` returning a stateful per-stream
      `WakewordDetector` consuming 16 kHz mono int16 PCM frames
    """

    capabilities: ClassVar[EngineCapabilities] = EngineCapabilities(roles=frozenset({"wakeword"}))

    @abstractmethod
    def create_wakeword_detector(self, wakewords: Sequence[str]) -> WakewordDetector:
        """Create an isolated per-stream detector monitoring `wakewords`."""

    def detect(self, frames: Iterable[bytes], wakewords: Sequence[str]) -> list[WakewordEvent]:
        """Run a fresh detector across `frames` + `flush()` (for WAV/batch evaluation)."""
        if not self.is_loaded():
            raise ProviderError(f"wakeword engine '{self.name}' is not loaded")
        detector = self.create_wakeword_detector(wakewords)
        events: list[WakewordEvent] = []
        for frame in frames:
            events.extend(detector.accept(frame))
        events.extend(detector.flush())
        return events


class TranscriptionEngine(Engine):
    """Base contract for a pluggable speech-to-text engine (e.g. Vosk, faster-whisper, HTTP STT).

    Implementations must:
    - set a unique class attribute `name: ClassVar[str]`
    - implement `check(config)`, `load(config)`, and `is_loaded()`
    - implement `create_transcriber(grammar)` returning a stateful per-utterance
      `Transcriber` consuming 16 kHz mono int16 PCM frames
    """

    capabilities: ClassVar[EngineCapabilities] = EngineCapabilities(roles=frozenset({"transcription"}))

    @abstractmethod
    def create_transcriber(self, grammar: Sequence[str] | None = None) -> Transcriber:
        """Create a per-utterance transcriber (`grammar=None` means open dictation)."""

    def transcribe(self, pcm: bytes, grammar: Sequence[str] | None = None) -> Transcript:
        """Transcribe a complete 16 kHz mono int16 PCM utterance in one call."""
        if not self.is_loaded():
            raise ProviderError(f"transcription engine '{self.name}' is not loaded")
        transcriber = self.create_transcriber(grammar)
        if pcm:
            transcriber.accept(pcm)
        return transcriber.finalize()


class ListenerProvider(WakewordEngine, TranscriptionEngine):
    """Combined provider: fulfills both `WakewordEngine` and `TranscriptionEngine` in one object.

    Compatibility path for engines (like Vosk) that implement both roles — it makes every
    existing ListenerProvider selectable for either role without adapters.
    """

    name: ClassVar[str]
    capabilities: ClassVar[EngineCapabilities] = EngineCapabilities(roles=frozenset({"wakeword", "transcription"}))


class SttRefiner(ABC):
    """Optional second-pass transcription (e.g. Whisper) over the captured command audio."""

    name: ClassVar[str]

    @abstractmethod
    def load(self, config: ProviderConfig) -> None: ...

    @abstractmethod
    def refine(self, pcm: bytes, draft: Transcript) -> Transcript: ...
