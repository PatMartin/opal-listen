"""Optional faster-whisper second pass (install with the 'whisper' extra)."""

from __future__ import annotations

import logging
from typing import Any

import numpy as np

from opal_listener.service.providers.base import ProviderConfig, ProviderError, SttRefiner, Transcript

log = logging.getLogger(__name__)


class FasterWhisperRefiner(SttRefiner):
    name = "faster_whisper"

    def __init__(self) -> None:
        self._model: Any = None
        self._model_name: str | None = None
        self._prompt: str | None = None

    def load(self, config: ProviderConfig) -> None:
        model_name = config.model_paths.get("whisper_model") or config.options.get("whisper_model", "tiny.en")
        if self._model is not None and self._model_name == model_name:
            return
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise ProviderError("faster-whisper not installed (pip install 'opal-listener[whisper]')") from exc
        compute_type = config.options.get("whisper_compute_type", "int8")
        device = config.options.get("whisper_device", "auto")
        self._model = self._create_model(WhisperModel, model_name, device, compute_type)
        self._model_name = model_name
        grammar = config.options.get("grammar") or []
        self._prompt = ", ".join(grammar[:100]) or None

    @staticmethod
    def _create_model(model_class: Any, model_name: str, device: str, compute_type: str) -> Any:
        def create(on: str, as_type: str) -> Any:
            log.info("loading faster-whisper model %s on %s (%s)", model_name, on, as_type)
            return model_class(model_name, device=on, compute_type=as_type)

        if device != "auto":
            return create(device, compute_type)
        import ctranslate2

        if ctranslate2.get_cuda_device_count() > 0:
            try:
                model = create("cuda", compute_type)
                # missing CUDA libraries only surface on the first inference, not on load
                segments, _info = model.transcribe(np.zeros(16000, dtype=np.float32), language="en", beam_size=1)
                list(segments)
                return model
            except Exception as exc:  # noqa: BLE001
                log.warning("faster-whisper cannot use the GPU, falling back to the CPU: %s", exc)
        return create("cpu", "int8" if compute_type == "float16" else compute_type)  # no float16 on CPU

    def refine(self, pcm: bytes, draft: Transcript) -> Transcript:
        # greedy decoding: live recognition favours latency
        result = self._run(pcm, initial_prompt=self._prompt, vad_filter=False, beam_size=1)
        return result if result.text else draft

    def transcribe(self, pcm: bytes) -> Transcript:
        """Open dictation: no command-grammar prompt; VAD skips silence in long recordings."""
        return self._run(pcm, initial_prompt=None, vad_filter=True, beam_size=5)

    def _run(self, pcm: bytes, *, initial_prompt: str | None, vad_filter: bool, beam_size: int) -> Transcript:
        if self._model is None:
            raise ProviderError("whisper refiner not loaded")
        audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
        segments, _info = self._model.transcribe(
            audio, language="en", beam_size=beam_size, initial_prompt=initial_prompt, vad_filter=vad_filter
        )
        segments = list(segments)
        text = " ".join(s.text.strip() for s in segments).strip()
        if not text:
            return Transcript(text="")
        probs = [float(np.exp(s.avg_logprob)) for s in segments]
        return Transcript(text=text, confidence=round(sum(probs) / len(probs), 4))
