from __future__ import annotations

from pathlib import Path

from app.config import settings
from app.models import LogsResponse


PROJECT_ROOT = Path(__file__).resolve().parents[3]


class LogService:
    """Bounded and allowlisted log reader."""

    def __init__(self, path: Path) -> None:
        self.path = path if path.is_absolute() else (PROJECT_ROOT / path)
        self.path = self.path.resolve()

    def _allowed(self, path: Path) -> bool:
        # v1 strict allowlist: only configured path
        return path.resolve() == self.path

    def read(self, offset: int = 0, limit: int | None = None) -> LogsResponse:
        path = self.path
        if not self._allowed(path):
            return LogsResponse(lines=["[security] path not allowed"], next_offset=offset, truncated=False)

        if not path.exists():
            return LogsResponse(lines=[f"[info] log file not found: {path}"], next_offset=offset, truncated=False)

        limit = min(limit or settings.max_log_lines, settings.max_log_lines)
        max_bytes = settings.max_log_bytes

        lines: list[str] = []
        next_offset = offset
        consumed = 0
        truncated = False

        with path.open("r", encoding="utf-8", errors="replace") as f:
            for idx, raw in enumerate(f):
                if idx < offset:
                    continue
                line_bytes = len(raw.encode("utf-8", errors="replace"))
                if len(lines) >= limit or consumed + line_bytes > max_bytes:
                    truncated = True
                    break
                lines.append(raw.rstrip("\n"))
                consumed += line_bytes
                next_offset = idx + 1

        return LogsResponse(lines=lines, next_offset=next_offset, truncated=truncated)


log_service = LogService(settings.log_path)
