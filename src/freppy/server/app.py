from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator, Callable, Iterable
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, Header, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from .. import __version__
from ..chat import Chats
from ..engine import TERMINAL, Conflict, Engine, NotFound
from ..engine.fills import without_fills
from ..engine.jobs import Jobs
from ..engine.outlines import Impossible
from ..engine.uploads import MAX_FORM_FILES, MAX_UPLOAD_BYTES
from ..features import feature_router
from ..models import (
    Build,
    BuildConfig,
    Design,
    Event,
    Finding,
    Layers,
    Machine,
    Outline,
    PartFacts,
    Run,
    RunConfig,
)
from .chats import chat_router, design_router
from .fields import field_router
from .multipart import parse_files

REPO = Path(__file__).resolve().parents[3]
# Only an install has this folder; see hatch_build.py.
PACKED = Path(__file__).resolve().parents[1] / "page"
LOOPBACK = {"127.0.0.1", "localhost", "::1"}
PING_SECONDS = 15.0


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CreateRun(Body):
    design_path: str
    config: RunConfig | None = None


class CreateBuild(Body):
    spec: str
    config: BuildConfig | None = None


class Relayout(Body):
    outline: Outline | None = None
    layers: Layers | None = None
    machine: str | None = None
    candidates: int | None = Field(None, ge=1, le=10_000)


class Approval(Body):
    approve: bool


class Resume(Body):
    deep: bool = False


class Dismissal(Body):
    reason: str


def _host(netloc: str) -> str | None:
    try:
        parts = urlsplit(f"//{netloc}")
        _ = parts.port
    except ValueError:
        return None
    return parts.hostname if netloc and "@" not in netloc else None


def refusal(request: Request, origins: frozenset[str]) -> str | None:
    """Why a request may not come from this machine's own pages, or None."""
    host = request.headers.get("host", "")
    if _host(host) not in LOOPBACK:
        return "unexpected Host header"
    if not request.url.path.startswith("/api"):
        return None
    origin = request.headers.get("origin")
    if origin is not None:
        if origin != f"http://{host}" and origin not in origins:
            return "cross-origin requests are not allowed"
    elif request.headers.get("sec-fetch-site", "none") not in ("same-origin", "none"):
        return "cross-site requests are not allowed"
    if request.method not in ("GET", "HEAD"):
        has_body = request.headers.get("content-length", "0") != "0"
        has_body = has_body or "transfer-encoding" in request.headers
        kind = request.headers.get("content-type", "").split(";")[0].strip().lower()
        upload = (request.method, request.url.path) == ("POST", "/api/designs")
        wanted = "multipart/form-data" if upload else "application/json"
        if has_body and kind != wanted:
            return f"the body must be {wanted}"
    return None


def _error(status: int, detail: str) -> JSONResponse:
    return JSONResponse({"detail": detail}, status_code=status)


def _sse(event: Event) -> str:
    return f"id: {event.seq}\ndata: {event.model_dump_json()}\n\n"


async def _with_pings(events: AsyncIterator[Event]) -> AsyncIterator[str]:
    """Comments keep idle streams alive while a run waits for an approval."""
    pending: asyncio.Task[Event] | None = None
    try:
        while True:
            pending = pending or asyncio.ensure_future(anext(events))
            done, _ = await asyncio.wait([pending], timeout=PING_SECONDS)
            if not done:
                yield ": ping\n\n"
                continue
            task, pending = pending, None
            try:
                yield _sse(task.result())
            except StopAsyncIteration:
                return
    finally:
        if pending:
            pending.cancel()
            with contextlib.suppress(asyncio.CancelledError, StopAsyncIteration):
                await pending
        await events.aclose()


async def _read_body(request: Request, limit: int) -> bytes | None:
    """The body, or None as soon as it passes the limit."""
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > limit:
            return None
    return bytes(body)


def _stream(jobs: Jobs, job_id: str, after: int, last_event_id: str | None) -> Response:
    resumed = last_event_id is not None and last_event_id.isdecimal()
    if resumed:
        after = max(after, int(last_event_id))
    job = jobs.get(job_id, full=False)
    if resumed and job.status in TERMINAL and not jobs.events(job_id, after):
        # 204 is the only answer that stops EventSource from reconnecting.
        return Response(status_code=204)
    return StreamingResponse(
        _with_pings(jobs.subscribe(job_id, after)),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache"},
    )


def page_folder() -> Path:
    return PACKED if (PACKED / "index.html").is_file() else REPO / "gui" / "dist"


def _bench_summary(root: Path) -> Any:
    found = []
    for base in {root, REPO}:
        path = base / "bench" / "results" / "summary.json"
        if path.is_file() and path.resolve().is_relative_to(base):
            found.append(path)
    if not found:
        return None
    return json.loads(max(found, key=lambda p: p.stat().st_mtime).read_text(encoding="utf-8"))


def create_app(
    engine: Engine,
    *,
    dist: Path | None = None,
    origins: Iterable[str] = (),
    on_start: Callable[[], object] | None = None,
) -> FastAPI:
    chats = Chats(engine)

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        if on_start:
            on_start()
        yield
        await chats.shutdown()
        await engine.shutdown()

    app = FastAPI(title="freppy", version=__version__, lifespan=lifespan, docs_url=None,
                  redoc_url=None, openapi_url=None)  # fmt: skip
    app.state.chats = chats
    allowed = frozenset(origins)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if reason := refusal(request, allowed):
            return _error(403, reason)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = "frame-ancestors 'none'"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    app.add_exception_handler(NotFound, lambda request, exc: _error(404, str(exc)))
    app.add_exception_handler(Conflict, lambda request, exc: _error(409, str(exc)))
    app.add_exception_handler(Impossible, lambda request, exc: _error(422, str(exc)))
    app.add_exception_handler(ValueError, lambda request, exc: _error(400, str(exc)))

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, exc: RequestValidationError):
        problems = [f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()]
        return _error(422, "; ".join(problems))

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        modules = engine.modules
        return {"version": __version__, "workers": modules.workers(), "kicad": modules.kicad()}

    @app.get("/api/designs")
    def designs() -> list[dict[str, str]]:
        return engine.designs()

    @app.post("/api/designs")
    async def upload(request: Request) -> Response:
        # The form headers need a little room on top of the files.
        body = await _read_body(request, MAX_UPLOAD_BYTES + MAX_FORM_FILES * 1024)
        if body is None:
            return _error(413, "the upload is too large")
        files = parse_files(request.headers.get("content-type", ""), body, MAX_FORM_FILES)
        return JSONResponse(await asyncio.to_thread(engine.add_design, files))

    @app.get("/api/runs")
    async def runs() -> list[Run]:
        return engine.list_runs()

    @app.post("/api/runs")
    async def create(body: CreateRun) -> Run:
        return engine.start(engine.create_run(body.design_path, body.config).id)

    @app.get("/api/runs/{run_id}")
    async def run(run_id: str) -> Run:
        return engine.get(run_id)

    @app.post("/api/runs/{run_id}/cancel")
    async def cancel(run_id: str) -> Run:
        return await engine.cancel(run_id)

    @app.post("/api/runs/{run_id}/resume")
    async def resume(run_id: str, body: Resume | None = None) -> Run:
        run = engine.get(run_id)
        # A run made on the command line may point outside the workspace.
        engine.resolve_design(run.design_path)
        if body and body.deep:
            run.config.deep = True
        return engine.start(run_id, run.config)

    @app.post("/api/runs/{run_id}/approvals/{finding_id}")
    async def approve(run_id: str, finding_id: str, body: Approval) -> Run:
        return engine.approve(run_id, finding_id, body.approve)

    @app.post("/api/runs/{run_id}/findings/{finding_id}/dismiss")
    async def dismiss(run_id: str, finding_id: str, body: Dismissal) -> Finding:
        return engine.dismiss(run_id, finding_id, body.reason)

    @app.get("/api/runs/{run_id}/design")
    async def design(
        run_id: str, version: Literal["original", "repaired"] = "original", fills: bool = False
    ) -> Design:
        return engine.design(run_id, version, fills=fills)

    @app.get("/api/runs/{run_id}/facts")
    async def facts(run_id: str) -> dict[str, PartFacts]:
        return engine.facts(run_id)

    @app.get("/api/runs/{run_id}/datasheets/{ref}")
    async def datasheet(run_id: str, ref: str) -> Response:
        content = await asyncio.to_thread(engine.datasheet, run_id, ref)
        return Response(
            content,
            media_type="application/pdf",
            headers={"Content-Disposition": 'inline; filename="datasheet.pdf"'},
        )

    @app.get("/api/runs/{run_id}/report.md")
    async def report(run_id: str) -> PlainTextResponse:
        return PlainTextResponse(engine.report(run_id), media_type="text/markdown")

    @app.get("/api/runs/{run_id}/events")
    async def events(
        run_id: str, after: int = 0, last_event_id: str | None = Header(None)
    ) -> Response:
        return _stream(engine, run_id, after, last_event_id)

    @app.get("/api/machines")
    def machines() -> list[Machine]:
        return engine.modules.list_machines()

    @app.get("/api/builds")
    async def builds() -> list[Build]:
        return engine.builds.listing()

    @app.post("/api/builds")
    async def create_build(body: CreateBuild) -> Build:
        return engine.builds.start(engine.builds.create(body.spec, body.config).id)

    @app.get("/api/builds/{build_id}")
    async def build(build_id: str) -> Build:
        return engine.builds.get(build_id)

    @app.get("/api/builds/{build_id}/candidates/{candidate_id}/design")
    async def candidate_design(build_id: str, candidate_id: str, fills: bool = False) -> Design:
        design = engine.builds.design(build_id, candidate_id)
        return design if fills else without_fills(design)

    @app.get("/api/builds/{build_id}/board.kicad_pcb")
    async def build_board(build_id: str) -> FileResponse:
        path = engine.builds.board(build_id)
        return FileResponse(path, media_type="application/octet-stream", filename="board.kicad_pcb")

    @app.post("/api/builds/{build_id}/stop")
    async def stop_build(build_id: str) -> Build:
        return engine.builds.stop(build_id)

    @app.post("/api/builds/{build_id}/cancel")
    async def cancel_build(build_id: str) -> Build:
        return await engine.builds.cancel(build_id)

    @app.post("/api/builds/{build_id}/resume")
    async def resume_build(build_id: str) -> Build:
        return engine.builds.start(build_id)

    @app.post("/api/builds/{build_id}/relayout")
    async def relayout_build(build_id: str, body: Relayout) -> Build:
        given = {name: getattr(body, name) for name in body.model_fields_set}
        return engine.builds.start(engine.builds.relayout(build_id, **given).id)

    @app.get("/api/builds/{build_id}/events")
    async def build_events(
        build_id: str, after: int = 0, last_event_id: str | None = Header(None)
    ) -> Response:
        return _stream(engine.builds, build_id, after, last_event_id)

    app.include_router(chat_router(chats, _with_pings))
    app.include_router(design_router(engine))
    app.include_router(field_router(engine))
    app.include_router(feature_router(engine))

    @app.get("/api/bench")
    def bench() -> Any:
        return _bench_summary(engine.root)

    @app.api_route("/api/{rest:path}", methods=["GET", "POST"], include_in_schema=False)
    def unknown(rest: str) -> JSONResponse:
        return _error(404, "no such endpoint")

    dist = dist or page_folder()
    if (dist / "index.html").is_file():
        app.mount("/", StaticFiles(directory=dist, html=True), name="gui")
    else:

        @app.get("/")
        def placeholder() -> PlainTextResponse:
            return PlainTextResponse("The API is running, but the GUI is not built (gui/dist).\n")

    return app
