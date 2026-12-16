from __future__ import annotations

import asyncio
import importlib.resources
import json
import mimetypes
import os
import re
import shutil
import sys
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import aiohttp_cors
from aiohttp.web_response import json_response

from anime_rpc import __name__
from anime_rpc.cli import CLI_ARGS
from anime_rpc.config import Config, parse_rpc_config
from anime_rpc.io import awrite_text
from anime_rpc.pollers import PollerStatus
from anime_rpc.trackers.base_tracker import BaseTracker, TrackerStatus
from anime_rpc.ux import get_logger

if TYPE_CHECKING:
    from collections.abc import Coroutine

from aiohttp import WSMsgType
from aiohttp.web import (
    Application,
    AppRunner,
    HTTPInternalServerError,
    Request,
    Response,
    StreamResponse,
    TCPSite,
    WebSocketResponse,
)

from anime_rpc.metadata_providers import BaseMetadataProvider
from anime_rpc.states import State, WatchingState

PORT = 56727
_LOGGER = get_logger("webserver")
_INCLUDE_RE = re.compile(r"<!--\s*@include\s+([^\s>]+?)\s*-->")
_STATIC_MIME_TYPES: dict[str, str] = {
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".json": "application/json; charset=utf-8",
}

for _ext, _mime in _STATIC_MIME_TYPES.items():
    mimetypes.add_type(_mime.split(";")[0], _ext)


def _build_picker_cmd() -> list[str]:
    if sys.platform == "darwin":
        return [
            "osascript",
            "-e",
            'POSIX path of (choose folder with prompt "Select anime folder")',
        ]

    if sys.platform.startswith("linux"):
        for cmd in (
            ["zenity", "--file-selection", "--directory", "--title=Select anime folder"],
            ["kdialog", "--getexistingdirectory"],
        ):
            if shutil.which(cmd[0]):
                return cmd
        raise RuntimeError("No supported folder picker found (install zenity or kdialog)")

    ps_script = (
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
        "Add-Type -AssemblyName System.Windows.Forms; "
        "$d = New-Object System.Windows.Forms.FolderBrowserDialog; "
        "$d.Description = 'Select anime folder'; "
        "$d.UseDescriptionForTitle = $true; "
        "if ($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { "
        "  [Console]::Write($d.SelectedPath) "
        "}"
    )
    return ["powershell", "-NoProfile", "-STA", "-Command", ps_script]


async def browse_handler(request: Request) -> Response:
    lock: asyncio.Lock = request.app["browse_lock"]
    if lock.locked():
        return json_response({"error": "Folder dialogue already open"}, status=409)

    async with lock:
        proc = await asyncio.create_subprocess_exec(
            *_build_picker_cmd(),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env={**os.environ, "PYTHONUTF8": "1"},
        )
        try:
            stdout, _ = await proc.communicate()
        finally:
            if proc.returncode is None:
                proc.terminate()
                await proc.wait()

        raw_selected = stdout.decode("utf-8", errors="replace").strip()
        selected = os.path.normpath(raw_selected) if raw_selected else None  # noqa: ASYNC240
        return json_response({"dir": selected})


def ws_handler(
    queue: asyncio.Queue[State],
) -> Callable[[Request], Coroutine[Any, Any, WebSocketResponse | Response]]:
    async def wrapper(request: Request) -> WebSocketResponse | Response:
        resp = WebSocketResponse()

        await resp.prepare(request)
        await resp.send_str("Hello!")

        origin: str = "web"

        try:
            async for msg in resp:
                if msg.type is WSMsgType.TEXT:
                    if msg.data == "keepalive":
                        continue

                    data: State = json.loads(msg.data)
                    if "watching_state" in data:
                        data["watching_state"] = WatchingState(
                            data["watching_state"],
                        )
                    assert "origin" in data
                    origin = data["origin"]
                    await queue.put(data)
                    continue

                break
        finally:
            # clear presence
            await queue.put(State(origin=origin))

        return resp

    return wrapper


async def search_handler(request: Request) -> Response:
    query = request.query.get("q")
    if not query:
        return json_response({"error": "Missing query parameter 'q'"}, status=400)

    provider_name = request.query.get("provider", "myanimelist").lower()
    providers = request.app["metadata_providers"]
    provider = providers.get(provider_name)
    if not provider:
        return json_response(
            {
                "error": f"Unkown provider '{provider_name}'.",
                "provider_names": list(providers.keys()),
            }
        )

    results = await provider.search(query)
    return json_response(results)


async def pollers_handler(request: Request) -> Response:
    return json_response(request.app["pollers"])


async def pollers_sse_handler(request: Request) -> StreamResponse:
    response = StreamResponse(
        status=200,
        headers={
            "Content-Type": "text/event-stream",
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
    await response.prepare(request)

    sse_clients = request.app["sse_clients"]
    queue: asyncio.Queue[dict[str, PollerStatus]] = asyncio.Queue()
    sse_clients.append(queue)

    await response.write(f"data: {json.dumps(request.app['pollers'])}\n\n".encode())

    try:
        while data := await queue.get():
            await response.write(f"data: {json.dumps(data)}\n\n".encode())
    except (asyncio.CancelledError, ConnectionResetError):
        pass
    finally:
        sse_clients.remove(queue)

    return response


def _tracker_status(tracker: BaseTracker | None) -> TrackerStatus:
    if tracker is None:
        return TrackerStatus(
            enabled=False, mode=None, history=[], rewatching=None, activeMediaId=None
        )
    return tracker.get_status()


async def tracker_status_handler(request: Request) -> Response:
    tracker: BaseTracker | None = request.app.get("tracker")
    return json_response(_tracker_status(tracker))


async def tracker_sse_handler(request: Request) -> StreamResponse:
    response = StreamResponse(
        status=200,
        headers={
            "Content-Type": "text/event-stream",
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
    await response.prepare(request)

    tracker: BaseTracker | None = request.app.get("tracker")
    if not tracker or not tracker.enabled:
        await response.write(f"data: {json.dumps(_tracker_status(tracker))}\n\n".encode())
        return response

    queue = tracker.subscribe()
    try:
        await response.write(f"data: {json.dumps(tracker.get_status())}\n\n".encode())
        while (data := await queue.get()) is not None:
            await response.write(f"data: {json.dumps(data)}\n\n".encode())
    except (asyncio.CancelledError, ConnectionResetError):
        pass
    finally:
        tracker.unsubscribe(queue)

    return response


async def tracker_undo_handler(request: Request) -> Response:
    tracker: BaseTracker | None = request.app.get("tracker")
    if not tracker or not tracker.enabled:
        return json_response({"error": "Tracker is not enabled"}, status=400)

    try:
        data = await request.json()
    except json.JSONDecodeError:
        return json_response({"error": "Invalid JSON body"}, status=400)

    if not isinstance(data, dict):
        return json_response({"error": "Expected JSON object"}, status=400)

    data = cast("dict[str, Any]", data)
    entry_id = data.get("id")
    if not entry_id:
        return json_response({"error": "Missing entry id"}, status=400)

    ok, message = await tracker.undo(entry_id)
    if not ok:
        return json_response({"error": message}, status=409)

    return json_response({"status": "ok"})


async def tracker_refresh_handler(request: Request) -> Response:
    tracker: BaseTracker | None = request.app.get("tracker")
    if tracker is None:
        return json_response({"ok": False, "message": "Tracker not configured.", "retry_after": 0})

    ok, message, retry_after = await tracker.refresh()
    return json_response({"ok": ok, "message": message, "retry_after": retry_after})


def get_static_path() -> Path:
    try:
        return Path(str(importlib.resources.files(__name__))) / "web" / "static"
    except Exception:
        return Path(__file__).parent / "web" / "static"


def render_html(
    entry_rel_path: str = "index.html",
    static_dir: Path | None = None,
) -> str:
    root_dir = (static_dir or get_static_path()).resolve()

    def _resolve_and_render(rel_path: str, seen: frozenset[Path]) -> str:
        target = (root_dir / rel_path).resolve()
        if not target.is_relative_to(root_dir):
            raise ValueError(f"Path traversal blocked in @include: {rel_path!r}")
        if target in seen:
            raise ValueError(f"Circular @include detected: {target}")
        if not target.is_file():
            raise FileNotFoundError(f"Included partial not found: {rel_path!r}")

        next_seen = seen | {target}
        content = target.read_text(encoding="utf-8")

        def _replace(match: re.Match[str]) -> str:
            include_target = match.group(1)
            return _resolve_and_render(include_target, next_seen)

        return _INCLUDE_RE.sub(_replace, content)

    return _resolve_and_render(entry_rel_path, frozenset())


async def index_handler(request: Request) -> Response:
    static_dir: Path = request.app["static_dir"]
    try:
        html = render_html("index.html", static_dir=static_dir)
    except Exception as exc:
        _LOGGER.exception("Failed to stitch index.html")
        raise HTTPInternalServerError(text="Failed to render UI") from exc
    return Response(text=html, content_type="text/html", charset="utf-8")


async def rpc_get_handler(request: Request) -> Response:
    filedir = request.query.get("dir")
    if not filedir:
        return json_response({"error": "Missing dir parameter"}, status=400)

    if not (target_dir := Path(filedir).resolve()).is_dir():  # noqa: ASYNC240
        return json_response({"error": "Directory not found"}, status=404)

    rpc_path = target_dir / ".rpc"
    if not rpc_path.is_file():
        return json_response({"error": "Not found"}, status=404)

    try:
        with rpc_path.open("r", encoding="utf-8") as f:
            config = parse_rpc_config(f)
        return json_response(config)
    except Exception:
        _LOGGER.exception("Failed to read RPC config.")
        return json_response({"error": "Internal server error"}, status=500)


async def rpc_post_handler(request: Request) -> Response:
    try:
        data = await request.json()
        filedir = data.get("dir")
        if not filedir:
            return json_response({"error": "Missing dir field"}, status=400)

        if not (target_dir := Path(filedir).resolve()).is_dir():  # noqa: ASYNC240
            _LOGGER.warning("RPC target directory not found: %r", filedir)
            return json_response({"error": "Directory not found"}, status=404)

        rpc_path = target_dir / ".rpc"
        raw_lines = rpc_path.read_text(encoding="utf-8").splitlines() if rpc_path.exists() else []
        updates: dict[str, str | bool | int] = {
            key: data[key] for key in Config.__annotations__ if key in data
        }
        present_keys: set[str] = set()
        new_lines: list[str] = []

        for line in raw_lines:
            if "=" not in line:
                new_lines.append(line)
                continue

            key, _ = line.split("=", 1)

            if key not in updates:
                new_lines.append(line)
                continue

            present_keys.add(key)
            val = updates[key]

            if val:
                new_lines.append(f"{key}={val}")

        for key, val in updates.items():
            if key not in present_keys and val:
                new_lines.append(f"{key}={val}")

        await awrite_text(rpc_path, "\n".join(new_lines))
        return json_response({"status": "ok"}, status=200)
    except Exception:
        _LOGGER.exception("Failed to update RPC keys")
        return json_response({"error": "Internal server error"}, status=500)


async def _ensure_static_mime_types(
    request: Request,
    response: StreamResponse,
) -> None:
    if not request.path.startswith("/static/"):
        return
    suffix = Path(request.path).suffix.lower()
    if mime := _STATIC_MIME_TYPES.get(suffix):
        response.headers["Content-Type"] = mime


async def _on_shutdown(app: Application) -> None:
    for queue in app.get("sse_clients", []):
        await queue.put(None)

    if tracker := app.get("tracker"):
        tracker.close()


async def get_app(
    queue: asyncio.Queue[State],
    metadata_providers: dict[str, BaseMetadataProvider],
    tracker: BaseTracker | None,
) -> Application:
    app = Application()
    app["metadata_providers"] = metadata_providers
    app["sse_clients"] = []
    app["pollers"] = {
        p.origin(): PollerStatus(
            {"active": False, "filedir": None, "display_name": p.display_name, "episode": None}
        )
        for p in CLI_ARGS.pollers
    }
    app["tracker"] = tracker
    app["browse_lock"] = asyncio.Lock()

    app.on_response_prepare.append(_ensure_static_mime_types)
    app.on_shutdown.append(_on_shutdown)

    app["static_dir"] = static_dir = get_static_path()

    app.router.add_get("/", index_handler)
    app.router.add_static("/static/", path=str(static_dir))

    app.router.add_get("/ws", ws_handler(queue))
    app.router.add_get("/search", search_handler)
    app.router.add_get("/pollers", pollers_handler)
    app.router.add_get("/pollers/events", pollers_sse_handler)
    app.router.add_get("/rpc", rpc_get_handler)
    app.router.add_post("/rpc", rpc_post_handler)
    app.router.add_post("/browse", browse_handler)
    app.router.add_get("/tracker/status", tracker_status_handler)
    app.router.add_get("/tracker/events", tracker_sse_handler)
    app.router.add_post("/tracker/undo", tracker_undo_handler)
    app.router.add_post("/tracker/refresh", tracker_refresh_handler)
    cors = aiohttp_cors.setup(
        app,
        defaults={
            "*": aiohttp_cors.ResourceOptions(
                allow_credentials=True, expose_headers="*", allow_headers="*"
            )
        },
    )
    for route in list(app.router.routes()):
        cors.add(route)  # type: ignore
    return app


async def start_app(app: Application) -> tuple[AppRunner, TCPSite]:
    runner = AppRunner(app, handler_cancellation=True, shutdown_timeout=5.0)
    await runner.setup()
    webserver = TCPSite(runner, "127.0.0.1", PORT)
    await webserver.start()
    _LOGGER.info("Serving WS on %d", PORT)
    return runner, webserver
