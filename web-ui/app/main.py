from __future__ import annotations

import asyncio
import json
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, Form, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.config import settings
from app.services.log_service import log_service
from app.services.status_service import get_status
from app.services.task_registry import PROJECT_ROOT, PYTHON_BIN, task_registry

BASE_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = PROJECT_ROOT / "templates"
JOBS_DIR = PROJECT_ROOT / "jobs"

app = FastAPI(title="Панель управления Product Video Factory", version="0.5.0")
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


def _is_token_ok(token: str) -> bool:
    expected = (settings.admin_token or "").strip()
    if not expected:
        return True
    return token == expected


def _list_templates() -> list[str]:
    if not TEMPLATES_DIR.exists():
        return []
    return sorted(p.stem for p in TEMPLATES_DIR.glob("*.json"))


def _list_jobs() -> list[str]:
    if not JOBS_DIR.exists():
        return []
    return sorted(p.name for p in JOBS_DIR.iterdir() if p.is_dir())


def _generate_job_id() -> str:
    base = datetime.now().strftime("job_%Y%m%d_%H%M%S")
    candidate = base
    n = 1
    while (JOBS_DIR / candidate).exists():
        n += 1
        candidate = f"{base}_{n}"
    return candidate


def _products_for_job(job: str) -> list[dict]:
    job = (job or "").strip()
    if not job:
        return []
    path = JOBS_DIR / job / "ingest" / "normalized" / "products_payload.json"
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []
    products: list[dict] = []
    if not isinstance(data, list):
        return products
    for idx, item in enumerate(data):
        if not isinstance(item, dict):
            continue
        pid = str(item.get("id") or "").strip()
        title = str(item.get("title") or "Product").strip() or "Product"
        label = f"{idx + 1}. {title}"
        if pid:
            label = f"{label} [{pid}]"
        products.append({"index": idx, "id": pid, "title": title, "label": label})
    return products


def _tasks_context(message: str = "") -> dict:
    tasks = task_registry.list()
    has_running = any(t.status == "running" for t in tasks)
    return {
        "tasks": tasks,
        "action_message": message,
        "has_running": has_running,
        "current_job": task_registry.current_job,
        "current_template": task_registry.current_template,
        "auth_enabled": bool((settings.admin_token or "").strip()),
    }


def _client_context(message: str = "") -> dict:
    c = task_registry.client
    products = _products_for_job(c.last_job)
    return {
        "client": c,
        "client_message": message,
        "template_options": _list_templates(),
        "job_options": _list_jobs(),
        "product_options": products,
    }


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/", response_class=HTMLResponse)
async def dashboard(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="dashboard.html",
        context={
            "status": get_status(),
            "logs": log_service.read(offset=0),
            **_tasks_context(),
        },
    )


@app.get("/client", response_class=HTMLResponse)
async def client_page(request: Request):
    return templates.TemplateResponse(request=request, name="client.html", context=_client_context())


@app.get("/partials/client-status", response_class=HTMLResponse)
async def client_status_partial(request: Request):
    return templates.TemplateResponse(request=request, name="partials/client_status.html", context=_client_context())


@app.post("/client/init-job", response_class=HTMLResponse)
async def client_init_job(request: Request, new_job: str = Form(""), template: str = Form("short_30s")):
    job = (new_job or "").strip()
    selected_template = (template or "").strip()
    if not job:
        return templates.TemplateResponse(
            request=request,
            name="partials/client_status.html",
            context=_client_context("⚠️ Укажи новый Job ID"),
        )
    if selected_template and selected_template not in _list_templates():
        return templates.TemplateResponse(
            request=request,
            name="partials/client_status.html",
            context=_client_context(f"⚠️ Неизвестный шаблон: {selected_template}"),
        )
    try:
        proc = await asyncio.create_subprocess_exec(
            PYTHON_BIN,
            "-m",
            "video_factory.cli",
            "init-job",
            "--job",
            job,
            cwd=str(PROJECT_ROOT),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        out, _ = await proc.communicate()
        output = out.decode("utf-8", errors="replace").strip()
        if proc.returncode != 0:
            return templates.TemplateResponse(
                request=request,
                name="partials/client_status.html",
                context=_client_context(f"⚠️ Не удалось создать job: {output}"),
            )
    except Exception as exc:  # noqa: BLE001
        return templates.TemplateResponse(
            request=request,
            name="partials/client_status.html",
            context=_client_context(f"⚠️ Не удалось создать job: {exc}"),
        )

    task_registry.client.last_job = job
    if selected_template:
        task_registry.client.last_template = selected_template
        task_registry.current_template = selected_template
    task_registry.current_job = job
    return templates.TemplateResponse(
        request=request,
        name="partials/client_status.html",
        context=_client_context(f"✅ Job создан: {job} (template: {selected_template or task_registry.client.last_template})"),
    )


@app.post("/client/run", response_class=HTMLResponse)
async def client_run(request: Request, job: str = Form(""), template: str = Form("short_30s")):
    ok, msg = await task_registry.start_client_pipeline(job=job, template=template)
    prefix = "✅" if ok else "⚠️"
    return templates.TemplateResponse(
        request=request,
        name="partials/client_status.html",
        context=_client_context(f"{prefix} {msg}"),
    )


@app.post("/client/load-feed", response_class=HTMLResponse)
async def client_load_feed(
    request: Request,
    feed_url: str = Form(""),
    new_job: str = Form(""),
):
    feed_url = (feed_url or "").strip()
    job = (new_job or "").strip() or _generate_job_id()
    if not feed_url:
        return templates.TemplateResponse(
            request=request,
            name="partials/client_status.html",
            context=_client_context("⚠️ Укажи URL фида"),
        )

    try:
        proc = await asyncio.create_subprocess_exec(
            PYTHON_BIN,
            "-m",
            "video_factory.cli",
            "ingest-feed",
            "--job",
            job,
            "--url",
            feed_url,
            cwd=str(PROJECT_ROOT),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        out, _ = await proc.communicate()
        output = out.decode("utf-8", errors="replace").strip()
        if proc.returncode != 0:
            return templates.TemplateResponse(
                request=request,
                name="partials/client_status.html",
                context=_client_context(f"⚠️ Не удалось загрузить фид: {output}"),
            )
    except Exception as exc:  # noqa: BLE001
        return templates.TemplateResponse(
            request=request,
            name="partials/client_status.html",
            context=_client_context(f"⚠️ Не удалось загрузить фид: {exc}"),
        )

    task_registry.client.last_job = job
    task_registry.current_job = job
    task_registry.client.last_feed_url = feed_url
    products = _products_for_job(job)
    return templates.TemplateResponse(
        request=request,
        name="partials/client_status.html",
        context=_client_context(f"✅ Фид загружен: найдено товаров {len(products)}"),
    )


@app.post("/client/run-feed", response_class=HTMLResponse)
async def client_run_feed(
    request: Request,
    template: str = Form("short_30s"),
    product_index: int = Form(0),
):
    job = (task_registry.client.last_job or "").strip()
    feed_url = (task_registry.client.last_feed_url or "").strip()
    if not job or not feed_url:
        return templates.TemplateResponse(
            request=request,
            name="partials/client_status.html",
            context=_client_context("⚠️ Сначала загрузи фид"),
        )

    task_registry.client.last_product_index = max(0, int(product_index or 0))
    ok, msg = await task_registry.start_client_feed_pipeline(
        job=job,
        template=template,
        feed_url=feed_url,
        product_index=product_index,
    )
    prefix = "✅" if ok else "⚠️"
    return templates.TemplateResponse(
        request=request,
        name="partials/client_status.html",
        context=_client_context(f"{prefix} {msg}"),
    )


@app.get("/partials/status", response_class=HTMLResponse)
async def status_partial(request: Request):
    return templates.TemplateResponse(request=request, name="partials/status_card.html", context={"status": get_status()})


@app.get("/partials/logs", response_class=HTMLResponse)
async def logs_partial(request: Request, offset: int = Query(0, ge=0), limit: int = Query(200, ge=1, le=300)):
    return templates.TemplateResponse(
        request=request,
        name="partials/logs_panel.html",
        context={"logs": log_service.read(offset=offset, limit=limit)},
    )


@app.get("/partials/tasks", response_class=HTMLResponse)
async def tasks_partial(request: Request, message: str = ""):
    return templates.TemplateResponse(
        request=request,
        name="partials/tasks_table.html",
        context=_tasks_context(message),
    )


@app.post("/context", response_class=HTMLResponse)
async def update_context(
    request: Request,
    job: str = Form(""),
    template: str = Form(""),
    admin_token: str = Form(""),
):
    if not _is_token_ok(admin_token):
        return templates.TemplateResponse(request=request, name="partials/tasks_table.html", context=_tasks_context("⚠️ Неверный токен"))
    ok, msg = task_registry.set_context(job=job, template=template)
    prefix = "✅" if ok else "⚠️"
    return templates.TemplateResponse(
        request=request,
        name="partials/tasks_table.html",
        context=_tasks_context(f"{prefix} {msg}"),
    )


@app.post("/tasks/{task_name}/start", response_class=HTMLResponse)
async def task_start(request: Request, task_name: str, admin_token: str = Form("")):
    if not _is_token_ok(admin_token):
        return templates.TemplateResponse(request=request, name="partials/tasks_table.html", context=_tasks_context("⚠️ Неверный токен"))
    ok, msg = await task_registry.start(task_name)
    prefix = "✅" if ok else "⚠️"
    return templates.TemplateResponse(
        request=request,
        name="partials/tasks_table.html",
        context=_tasks_context(f"{prefix} {task_name}: {msg}"),
    )


@app.post("/tasks/{task_name}/stop", response_class=HTMLResponse)
async def task_stop(request: Request, task_name: str, admin_token: str = Form("")):
    if not _is_token_ok(admin_token):
        return templates.TemplateResponse(request=request, name="partials/tasks_table.html", context=_tasks_context("⚠️ Неверный токен"))
    ok, msg = await task_registry.stop(task_name)
    prefix = "✅" if ok else "⚠️"
    return templates.TemplateResponse(
        request=request,
        name="partials/tasks_table.html",
        context=_tasks_context(f"{prefix} {task_name}: {msg}"),
    )


@app.get("/api/status")
async def api_status():
    return get_status()


@app.get("/api/logs")
async def api_logs(offset: int = Query(0, ge=0), limit: int = Query(200, ge=1, le=300)):
    return log_service.read(offset=offset, limit=limit)


@app.get("/api/tasks")
async def api_tasks():
    return task_registry.list()
