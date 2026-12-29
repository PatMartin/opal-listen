from __future__ import annotations

from fastapi import APIRouter, Depends, File, Query, UploadFile

from opal_listener.models.opal_standard import OPAL_422_RESPONSE, OpalError
from opal_listener.models.schemas import TranscriptionResult
from opal_listener.service.listener_service import ListenerService
from opal_listener.service.transcription import EngineChoice
from opal_listener.view.api.deps import get_service

router = APIRouter(prefix="/api/v1/transcribe", tags=["transcribe"])


@router.post(
    "",
    response_model=TranscriptionResult,
    responses={**OPAL_422_RESPONSE, 503: {"model": OpalError, "description": "OPAL standard error"}},
    operation_id="transcribe_audio",
)
def transcribe_audio(
    file: UploadFile = File(...),
    engine: EngineChoice | None = Query(
        default=None, description="Speech-to-text engine; omitted follows the server's recognition settings"
    ),
    svc: ListenerService = Depends(get_service),
) -> TranscriptionResult:
    """Transcribe a .wav file (free-form dictation, nothing is logged or published)."""
    data = file.file.read(svc.app_settings.max_transcribe_bytes + 1)
    return svc.transcribe(data, engine)
