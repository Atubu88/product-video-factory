from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic
from typing import Callable

from app.config import settings
from app.models import TaskSnapshot

PROJECT_ROOT = Path(__file__).resolve().parents[3]
PYTHON_BIN = str(PROJECT_ROOT / ".venv" / "bin" / "python")
if not Path(PYTHON_BIN).exists():
    PYTHON_BIN = "python3"


@dataclass
class _TaskState:
    name: str
    command_factory: Callable[[], list[str]]
    status: str = "idle"
    last_started_at: datetime | None = None
    last_finished_at: datetime | None = None
    last_duration_seconds: float | None = None
    last_error: str | None = None
    run_count: int = 0
    _runner: asyncio.Task | None = None
    _started_mono: float | None = None
    _last_action_mono: float = 0.0


@dataclass
class ClientPipelineState:
    status: str = "idle"  # idle|running|done|failed
    message: str = "Готов к запуску"
    last_job: str = "demo_001"
    last_template: str = "short_30s"
    last_feed_url: str = ""
    last_product_index: int = 0
    last_product_id: str = ""
    started_at: datetime | None = None
    finished_at: datetime | None = None
    last_error: str | None = None


class TaskRegistry:
    """Safe task manager running real CLI commands in background."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self.current_job = "demo_001"
        self.current_template = "short_30s"
        self.client = ClientPipelineState()
        self._client_runner: asyncio.Task | None = None

        self._tasks: dict[str, _TaskState] = {
            "Собрать таймлайн": _TaskState(
                name="Собрать таймлайн",
                command_factory=lambda: [
                    PYTHON_BIN,
                    "-m",
                    "video_factory.cli",
                    "build-timeline",
                    "--job",
                    self.current_job,
                    "--template",
                    self.current_template,
                ],
            ),
            "Проверка QC": _TaskState(
                name="Проверка QC",
                command_factory=lambda: [PYTHON_BIN, "-m", "video_factory.cli", "qc", "--job", self.current_job],
            ),
            "Рендер": _TaskState(
                name="Рендер",
                command_factory=lambda: [PYTHON_BIN, "-m", "video_factory.cli", "render", "--job", self.current_job],
            ),
        }

        self._log_path = Path(settings.log_path)
        if not self._log_path.is_absolute():
            self._log_path = PROJECT_ROOT / self._log_path
        self._log_path.parent.mkdir(parents=True, exist_ok=True)

    def set_context(self, job: str, template: str) -> tuple[bool, str]:
        job = (job or "").strip()
        template = (template or "").strip()
        if not job:
            return False, "job не может быть пустым"
        if not template:
            return False, "template не может быть пустым"
        self.current_job = job
        self.current_template = template
        return True, f"Контекст обновлён: job={job}, template={template}"

    def _snapshot(self, state: _TaskState) -> TaskSnapshot:
        cmd = state.command_factory()
        return TaskSnapshot(
            name=state.name,
            status=state.status,
            last_started_at=state.last_started_at,
            last_finished_at=state.last_finished_at,
            last_duration_seconds=state.last_duration_seconds,
            last_error=state.last_error,
            run_count=state.run_count,
            command_preview=" ".join(cmd),
        )

    def list(self) -> list[TaskSnapshot]:
        return sorted((self._snapshot(s) for s in self._tasks.values()), key=lambda t: t.name)

    async def start(self, name: str) -> tuple[bool, str]:
        async with self._lock:
            state = self._tasks.get(name)
            if not state:
                return False, "Задача не найдена"
            now_mono = monotonic()
            if now_mono - state._last_action_mono < 1.0:
                return False, "Слишком часто. Повторите через секунду"
            state._last_action_mono = now_mono
            if state.status == "running" and state._runner and not state._runner.done():
                return True, "Уже запущена"

            state.status = "running"
            state.last_started_at = datetime.now(timezone.utc)
            state.last_error = None
            state._started_mono = monotonic()
            state._runner = asyncio.create_task(self._run_task(state), name=f"task:{name}")
            return True, "Запущена"

    async def stop(self, name: str) -> tuple[bool, str]:
        async with self._lock:
            state = self._tasks.get(name)
            if not state:
                return False, "Задача не найдена"
            now_mono = monotonic()
            if now_mono - state._last_action_mono < 1.0:
                return False, "Слишком часто. Повторите через секунду"
            state._last_action_mono = now_mono

            runner = state._runner
            if not runner or runner.done():
                state.status = "idle"
                return True, "Уже остановлена"

            runner.cancel()
            return True, "Остановка запрошена"

    async def start_client_pipeline(self, job: str, template: str) -> tuple[bool, str]:
        if self._client_runner and not self._client_runner.done():
            return False, "Сборка уже выполняется"

        ok, msg = self.set_context(job=job, template=template)
        if not ok:
            return False, msg

        self.client = ClientPipelineState(
            status="running",
            message="Запуск сборки...",
            last_job=self.current_job,
            last_template=self.current_template,
            last_feed_url=self.client.last_feed_url,
            last_product_index=self.client.last_product_index,
            last_product_id=self.client.last_product_id,
            started_at=datetime.now(timezone.utc),
            finished_at=None,
            last_error=None,
        )
        self._client_runner = asyncio.create_task(self._run_client_pipeline(), name="client-pipeline")
        return True, "Сборка запущена"

    async def start_client_feed_pipeline(
        self,
        job: str,
        template: str,
        feed_url: str,
        product_index: int = 0,
        product_id: str = "",
    ) -> tuple[bool, str]:
        if self._client_runner and not self._client_runner.done():
            return False, "Сборка уже выполняется"

        ok, msg = self.set_context(job=job, template=template)
        if not ok:
            return False, msg

        feed_url = (feed_url or "").strip()
        if not feed_url:
            return False, "Укажи URL фида"

        self.client = ClientPipelineState(
            status="running",
            message="Запуск сборки из фида...",
            last_job=self.current_job,
            last_template=self.current_template,
            last_feed_url=feed_url,
            last_product_index=max(0, int(product_index or 0)),
            last_product_id=(product_id or "").strip(),
            started_at=datetime.now(timezone.utc),
            finished_at=None,
            last_error=None,
        )
        self._client_runner = asyncio.create_task(self._run_client_feed_pipeline(), name="client-feed-pipeline")
        return True, "Сборка из фида запущена"

    async def _run_client_pipeline(self) -> None:
        try:
            self.client.message = "Собираем таймлайн"
            rc = await self._run_command(
                [
                    PYTHON_BIN,
                    "-m",
                    "video_factory.cli",
                    "build-timeline",
                    "--job",
                    self.current_job,
                    "--template",
                    self.current_template,
                ],
                "client:build-timeline",
            )
            if rc != 0:
                raise RuntimeError(f"Ошибка сборки таймлайна (rc={rc})")

            self.client.message = "Проверяем качество (QC)"
            rc = await self._run_command(
                [PYTHON_BIN, "-m", "video_factory.cli", "qc", "--job", self.current_job],
                "client:qc",
            )
            if rc != 0:
                raise RuntimeError(f"Ошибка QC (rc={rc})")

            self.client.message = "Рендерим видео"
            rc = await self._run_command(
                [PYTHON_BIN, "-m", "video_factory.cli", "render", "--job", self.current_job],
                "client:render",
            )
            if rc != 0:
                raise RuntimeError(f"Ошибка рендера (rc={rc})")

            self.client.status = "done"
            self.client.message = f"Готово: jobs/{self.current_job}/output/final.mp4"
        except Exception as exc:  # noqa: BLE001
            self.client.status = "failed"
            self.client.last_error = str(exc)
            self.client.message = "Сборка завершилась с ошибкой"
            self._log(f"[client] ERROR {exc}")
        finally:
            self.client.finished_at = datetime.now(timezone.utc)

    async def _run_client_feed_pipeline(self) -> None:
        try:
            self.client.message = "Собираем из фида"
            cmd = [
                PYTHON_BIN,
                "-m",
                "video_factory.cli",
                "run-feed",
                "--job",
                self.current_job,
                "--feed-url",
                self.client.last_feed_url,
                "--template",
                self.current_template,
                "--product-index",
                str(max(0, int(self.client.last_product_index or 0))),
                "--with-tts",
            ]
            if self.client.last_product_id:
                cmd.extend(["--product-id", self.client.last_product_id])

            rc = await self._run_command(
                cmd,
                "client:run-feed",
                env_override={
                    "TTS_PROVIDER": "elevenlabs",
                    "TTS_STRICT_PROVIDER": "true",
                },
            )
            if rc != 0:
                raise RuntimeError(f"Ошибка сборки из фида (rc={rc})")

            self.client.status = "done"
            self.client.message = f"Готово: jobs/{self.current_job}/output/final.mp4"
        except Exception as exc:  # noqa: BLE001
            self.client.status = "failed"
            self.client.last_error = str(exc)
            self.client.message = "Сборка из фида завершилась с ошибкой"
            self._log(f"[client] ERROR {exc}")
        finally:
            self.client.finished_at = datetime.now(timezone.utc)

    def _log(self, line: str) -> None:
        timestamp = datetime.now(timezone.utc).isoformat()
        with self._log_path.open("a", encoding="utf-8") as f:
            f.write(f"[{timestamp}] {line}\n")

    async def _run_command(self, cmd: list[str], tag: str, env_override: dict[str, str] | None = None) -> int:
        self._log(f"[{tag}] START {' '.join(cmd)}")
        env = os.environ.copy()
        if env_override:
            env.update(env_override)
        process = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(PROJECT_ROOT),
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        assert process.stdout is not None
        while True:
            line = await process.stdout.readline()
            if not line:
                break
            self._log(f"[{tag}] {line.decode('utf-8', errors='replace').rstrip()}")
        rc = await process.wait()
        if rc == 0:
            self._log(f"[{tag}] DONE rc=0")
        else:
            self._log(f"[{tag}] FAIL rc={rc}")
        return rc

    async def _run_task(self, state: _TaskState) -> None:
        cmd = state.command_factory()
        cmd_preview = " ".join(cmd)
        self._log(f"[task:{state.name}] START {cmd_preview}")
        process = None
        try:
            process = await asyncio.create_subprocess_exec(
                *cmd,
                cwd=str(PROJECT_ROOT),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
            assert process.stdout is not None
            while True:
                line = await process.stdout.readline()
                if not line:
                    break
                self._log(f"[task:{state.name}] {line.decode('utf-8', errors='replace').rstrip()}")

            rc = await process.wait()
            if rc == 0:
                state.status = "idle"
                self._log(f"[task:{state.name}] DONE rc=0")
            else:
                state.status = "failed"
                state.last_error = f"Код выхода: {rc}"
                self._log(f"[task:{state.name}] FAIL rc={rc}")
        except asyncio.CancelledError:
            if process and process.returncode is None:
                process.terminate()
                try:
                    await asyncio.wait_for(process.wait(), timeout=5)
                except TimeoutError:
                    process.kill()
            state.status = "cancelled"
            self._log(f"[task:{state.name}] CANCELLED")
            raise
        except Exception as exc:  # noqa: BLE001
            state.status = "failed"
            state.last_error = str(exc)
            self._log(f"[task:{state.name}] ERROR {exc}")
        finally:
            state.last_finished_at = datetime.now(timezone.utc)
            if state._started_mono is not None:
                state.last_duration_seconds = round(monotonic() - state._started_mono, 2)
            state.run_count += 1
            state._runner = None
            state._started_mono = None


task_registry = TaskRegistry()
