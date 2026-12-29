"""REST view layer: one router per resource, all under /api/v1."""

from __future__ import annotations

from fastapi import APIRouter

from opal_listener.view.api import (
    config,
    failed_utterances,
    intents,
    performance,
    profiles,
    recognition,
    service,
    settings,
    slots,
    transcribe,
    wakewords,
)

ROUTERS: list[APIRouter] = [
    wakewords.router,
    intents.router,
    slots.router,
    profiles.router,
    settings.router,
    config.router,
    recognition.router,
    transcribe.router,
    failed_utterances.router,
    performance.router,
    service.router,
]
