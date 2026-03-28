from datetime import datetime
from pydantic import BaseModel


class StatusModel(BaseModel):
    service: str
    now: datetime
    uptime_seconds: float
    environment: str
    health: str


class TaskSnapshot(BaseModel):
    name: str
    status: str
    last_started_at: datetime | None = None
    last_finished_at: datetime | None = None
    last_duration_seconds: float | None = None
    last_error: str | None = None
    run_count: int = 0
    command_preview: str = ""


class LogsResponse(BaseModel):
    lines: list[str]
    next_offset: int
    truncated: bool
