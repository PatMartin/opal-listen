"""Open-dictation speech-to-text: no wakeword, command grammar, intents, logs or events."""

from __future__ import annotations

from typing import Literal

from opal_listener.models.schemas import TranscriptionResult
from opal_listener.service.audio.pcm import TARGET_RATE, iter_frames
from opal_listener.service.errors import ServiceUnavailableError
from opal_listener.service.providers.base import TranscriptionEngine
from opal_listener.service.providers.manager import ProviderManager
from opal_listener.service.runtime_config import RuntimeSnapshot

EngineChoice = Literal["vosk", "whisper"]

WHISPER_REFINER = "faster_whisper"


def transcribe_pcm(
    engines: ProviderManager, snapshot: RuntimeSnapshot, pcm: bytes, choice: EngineChoice | None
) -> TranscriptionResult:
    """Transcribe 16 kHz mono int16 PCM. Without a `choice`, a configured Whisper refiner wins over
    the transcription engine: its text would replace the engine's anyway."""
    duration_ms = len(pcm) * 1000 // (TARGET_RATE * 2)
    use_whisper = choice == "whisper" or (choice is None and snapshot.refiner_name == WHISPER_REFINER)
    try:
        if use_whisper:
            refiner = engines.refiner(WHISPER_REFINER, snapshot.provider_config)
            transcript = refiner.transcribe(pcm)
            name = "whisper"
        else:
            name = snapshot.transcription_engine_name
            if choice == "vosk" and name not in ("vosk", "vosk_transcription"):
                name = "vosk_transcription"
            engine = engines.engine_for(name, snapshot.provider_config, role="transcription")
            assert isinstance(engine, TranscriptionEngine)
            transcriber = engine.create_transcriber(None)
            # feed in blocks: engines that endpoint only report one segment per accept() call
            for frame in iter_frames(pcm, int(snapshot.settings["audio_block_ms"])):
                transcriber.accept(frame)
            transcript = transcriber.finalize()
    except Exception as exc:  # engine load/download/inference failures are all "unavailable"
        engine_label = "whisper" if use_whisper else "speech"
        raise ServiceUnavailableError(f"{engine_label} engine unavailable: {exc}") from exc
    return TranscriptionResult(
        text=transcript.text, engine=name, confidence=transcript.confidence, duration_ms=duration_ms
    )
