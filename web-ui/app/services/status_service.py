from __future__ import annotations

from datetime import datetime, timezone
from time import monotonic

from app.config import settings
from app.models import StatusModel

_START = monotonic()


def get_status() -> StatusModel:
    uptime = monotonic() - _START
    return StatusModel(
        service=settings.app_name,
        now=datetime.now(timezone.utc),
        uptime_seconds=round(uptime, 2),
        environment=settings.app_env,
        health="ok",
    )
