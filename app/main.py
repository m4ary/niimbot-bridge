"""Web UI, JSON API and MCP server in one process.

PUBLIC=false: one printer, reached over this machine's Bluetooth or through a browser tab that is connected to it.
PUBLIC=true: every visitor pairs their own printer in their browser; see pairing.py."""
import asyncio
import contextlib
import functools
import hmac
import json
import logging
import os
import re
import secrets
import socket
import sys
import urllib.request
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

import uvicorn
from mcp.server import MCPServer
from mcp.server.mcpserver import Context, Image as McpImage
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Mount, Route, WebSocketRoute
from starlette.staticfiles import StaticFiles

from . import catalogue
from .pairing import LOCAL, SECRET, Limiter, Room, pair, rooms
from .printer import Printer, PrinterError
from .render import Label, png, render

logging.basicConfig(level=logging.INFO)
TOKEN = os.getenv("TOKEN", "")
SETTINGS_FILE = Path(os.getenv("DATA_DIR", "data")) / "settings.json"
SECRET_FILE = SETTINGS_FILE.with_name("remote-secret")
REMOTE_PORT = 8081  # serves the secret MCP link and nothing else, so it is safe to put behind a tunnel
PUBLIC = os.getenv("PUBLIC", "").strip().lower() in {"1", "true", "yes", "on"}
MAX_BODY = (3 if PUBLIC else 8) * 1024 * 1024
STATIC = Path(__file__).parent / "static"
if PUBLIC and TOKEN:
    raise SystemExit("PUBLIC and TOKEN cannot be combined: in public mode each visitor has a private MCP address")

Copies = Annotated[int, Field(ge=1, le=50)]
Density = Annotated[int, Field(ge=1, le=3)]


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    printer: Annotated[str, Field(min_length=1, max_length=64)] = os.getenv("PRINTER") or "D110"
    width_mm: Annotated[float, Field(ge=10, le=120)] = 40
    height_mm: Annotated[float, Field(ge=6, le=16)] = 12
    density: Density = 2
    roll: Annotated[str, Field(max_length=64)] | None = None  # barcode the size was last taken from


class PrintRequest(Label):
    copies: Copies = 1
    density: Density | None = None


def load_settings() -> Settings:
    try:
        return Settings.model_validate_json(SETTINGS_FILE.read_text())
    except FileNotFoundError:
        return Settings()
    except (OSError, ValidationError) as e:
        logging.warning("Ignoring unreadable settings: %s", e)
        return Settings()


settings = load_settings()
printer = Printer(settings.printer)


def save_settings(new: Settings):
    global settings
    SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS_FILE.write_text(new.model_dump_json(indent=2))
    settings = new


def remote_secret(new: bool = False) -> str:
    """The password in the secret MCP link, made on first use."""
    if not new:
        with contextlib.suppress(FileNotFoundError):
            if saved := SECRET_FILE.read_text().strip():
                return saved
    secret = secrets.token_urlsafe(32)
    SECRET_FILE.parent.mkdir(parents=True, exist_ok=True)
    SECRET_FILE.touch(mode=0o600)
    SECRET_FILE.write_text(secret)
    return secret


def has_bluetooth() -> bool:
    """Whether this server can use its machine's Bluetooth. Docker on a Mac or Windows cannot."""
    if printer.target == "mock" or sys.platform != "linux":
        return True
    try:
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(1)
            s.connect("/run/dbus/system_bus_socket")
        return True
    except OSError:
        return False


def active() -> Printer | Room:
    """The printer to use outside public mode: a connected browser tab, else this machine's Bluetooth."""
    room = rooms.get(LOCAL)
    if room and room.state.connected:
        return room
    if has_bluetooth():
        return printer
    if room:
        return room  # explains that the tab lost its printer
    raise PrinterError("No printer is connected. Open the label printer page in Chrome or Edge on the computer next to "
                       "the printer, click Connect printer and keep that tab open.")


async def live_status() -> dict:
    """Ask the printer, and adopt the size of a newly loaded roll. A size chosen by hand stays until the roll changes."""
    source = active()
    status = await source.status()
    if source is not printer:
        return {**status, "label_changed": False}  # the tab looks up the roll itself
    barcode = status["label_barcode"]
    info = await catalogue.lookup(barcode)
    changed = bool(info and info["width_mm"] and barcode != settings.roll)
    if changed:
        save_settings(settings.model_copy(update={
            "width_mm": info["width_mm"], "height_mm": info["height_mm"], "roll": barcode}))
    return {**status, "label_name": info and info["name"], "label_changed": changed}


rendering = asyncio.Semaphore(4)


async def draw(label: Label):
    async with rendering:
        return await asyncio.to_thread(render, label)


async def do_print(label: Label, copies: int, density: int, printer) -> str:
    img = await draw(label)
    # Shielded: a client that hangs up must not leave a half-sent label in the printer.
    await asyncio.shield(asyncio.create_task(printer.print(img, copies, density)))
    return f"Printed {copies} label{'s' if copies > 1 else ''} ({label.width_mm:g}x{label.height_mm:g} mm)."


# --- MCP ------------------------------------------------------------------
mcp = MCPServer("niimbot-bridge", instructions=(
    "Prints small labels on a NIIMBOT D110 thermal printer. Call printer_status first: it detects the loaded label "
    "and its size. Printing uses up physical labels: call preview_label, look at the image, and print only what the user asked for. If a print fails, "
    "do not retry blindly, because some copies may already have printed."))

Text = Annotated[str, Field(description="Text, sized to fill the label. Emoji work and print in black and white. Use \\n for line breaks.")]
Qr = Annotated[str, Field(description="Content of a QR code placed left of the text, such as a URL.")]
Img = Annotated[str, Field(description="Base64 PNG or JPEG placed left of the text. Simple black and white works best.")]
Width = Annotated[float | None, Field(description="Label length in mm. Omit for the loaded roll's saved size.")]
Height = Annotated[float | None, Field(description="Label height in mm. Omit for the saved size.")]
Align = Literal["left", "center", "right"]
FontSize = Annotated[int | None, Field(description="Font size in dots (8 per mm), 8-96. Omit to fit automatically.")]
TextX = Annotated[float, Field(description="Move the text right by this many mm (negative: left).")]
TextY = Annotated[float, Field(description="Move the text down by this many mm (negative: up).")]


def room_of(ctx: Context):
    return rooms.get(ctx.request_context.request.scope["room"])


def printer_for(ctx: Context):
    if not PUBLIC:
        return active()
    room = room_of(ctx)
    if room is None:
        raise PrinterError("No printer is paired. Ask the user to open the label printer web page, "
                           "connect their printer and keep that tab open.")
    return room


def defaults_for(ctx: Context):
    """Saved label size and darkness: the server's own, or those chosen in the paired tab."""
    if not PUBLIC:
        return settings
    room = room_of(ctx)
    return room.state if room else Settings()


def make_label(saved, text, qr, image, width_mm, height_mm, align, font_size, text_x, text_y, dither) -> Label:
    return Label(text=text, qr=qr, image=image, width_mm=width_mm or saved.width_mm,
                 height_mm=height_mm or saved.height_mm, align=align, font_size=font_size,
                 text_x=text_x, text_y=text_y, dither=dither)


def explain(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        err = exc.errors()[0]
        return f"{'.'.join(map(str, err['loc']))}: {err['msg']}"
    return str(exc)


def tool(**hints):
    """Register an MCP tool whose expected failures reach the client; the SDK hides other messages."""
    def register(fn):
        @functools.wraps(fn)
        async def wrapped(*args, **kwargs):
            try:
                return await fn(*args, **kwargs)
            except (ValueError, PrinterError) as e:
                raise ToolError(explain(e)) from e
        return mcp.tool(annotations=ToolAnnotations(**hints))(wrapped)
    return register


@tool(read_only_hint=True)
async def printer_status(ctx: Context) -> dict:
    """Connect to the printer and report battery, the loaded label roll and the label size in use."""
    status = await (printer_for(ctx).status() if PUBLIC else live_status())
    saved = defaults_for(ctx)
    return {**status, "label": {k: getattr(saved, k) for k in ("width_mm", "height_mm", "density")}}


@tool(read_only_hint=True)
async def preview_label(ctx: Context, text: Text = "", qr: Qr = "", image: Img = "", width_mm: Width = None,
                        height_mm: Height = None, align: Align = "center", font_size: FontSize = None,
                        text_x: TextX = 0, text_y: TextY = 0, dither: bool = False) -> McpImage:
    """Show exactly what would print, enlarged 3x. Nothing is printed."""
    label = make_label(defaults_for(ctx), text, qr, image, width_mm, height_mm, align, font_size, text_x, text_y, dither)
    return McpImage(data=png(await draw(label), 3), format="png")


@tool(read_only_hint=False, destructive_hint=False, idempotent_hint=False)
async def print_label(ctx: Context, text: Text = "", qr: Qr = "", image: Img = "", width_mm: Width = None,
                      height_mm: Height = None, align: Align = "center", font_size: FontSize = None,
                      text_x: TextX = 0, text_y: TextY = 0, dither: bool = False, copies: Copies = 1,
                      density: Annotated[Density | None, Field(description="Darkness 1-3.")] = None) -> str:
    """Print a label on paper. Takes the same content options as preview_label."""
    saved = defaults_for(ctx)
    label = make_label(saved, text, qr, image, width_mm, height_mm, align, font_size, text_x, text_y, dither)
    return await do_print(label, copies, density or saved.density, printer_for(ctx))


# --- JSON API -------------------------------------------------------------
def api(handler):
    async def wrapped(request: Request) -> Response:
        try:
            return await handler(request)
        except ValueError as e:  # includes pydantic's ValidationError
            return JSONResponse({"error": explain(e)}, 422)
        except PrinterError as e:
            return JSONResponse({"error": str(e)}, 503)
    return wrapped


async def body(request: Request) -> bytes:
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > MAX_BODY:
            raise ValueError("Request is too large (8 MB at most)")
    return bytes(data)


@api
async def get_status(request: Request):
    if request.query_params.get("live") == "1":
        return JSONResponse({**await live_status(), "size": [settings.width_mm, settings.height_mm]})
    room = rooms.get(LOCAL)
    if room and room.state.connected:
        return JSONResponse({**await room.status(), "label_changed": False})
    status = printer.cached()
    info = catalogue.known.get(status["label_barcode"])
    return JSONResponse({**status, "label_name": info and info["name"], "label_changed": False})


@api
async def get_label(request: Request):
    return JSONResponse(await catalogue.lookup(request.query_params.get("barcode")))


@api
async def get_scan(request: Request):
    return JSONResponse(await printer.scan())


@api
async def get_settings(request: Request):
    return JSONResponse(settings.model_dump())


@api
async def put_settings(request: Request):
    changes = json.loads(await body(request))
    if not isinstance(changes, dict):
        raise ValueError("Expected a JSON object")
    new = Settings.model_validate({**settings.model_dump(), **changes})
    save_settings(new)
    if new.printer != printer.target:
        await printer.set_target(new.printer)
    return JSONResponse(new.model_dump())


def tunnel_url() -> str | None:
    """The public address of the optional tunnel container in compose.yaml, or None while it is off."""
    try:
        with urllib.request.urlopen("http://tunnel:2000/quicktunnel", timeout=3) as response:
            host = json.loads(response.read(1000))["hostname"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return f"https://{host}" if re.fullmatch(r"[a-z0-9-]+\.trycloudflare\.com", host) else None


@api
async def remote_link(request: Request):
    """The secret link, or null while the tunnel is off. POST replaces it, which stops the old one."""
    base = await asyncio.to_thread(tunnel_url)
    return JSONResponse({"url": base and f"{base}/mcp/{remote_secret(new=request.method == 'POST')}"})


@api
async def post_preview(request: Request):
    label = Label.model_validate_json(await body(request))
    img = await draw(label)
    headers = {}
    if img.info["text"]:
        size, box, moved = img.info["text"]
        headers = {"X-Text-Size": str(size), "X-Text-Box": ",".join(map(str, box)),
                   "X-Text-Move": ",".join(map(str, moved))}
    return Response(png(img), media_type="image/png", headers=headers)


@api
async def post_print(request: Request):
    req = PrintRequest.model_validate_json(await body(request))
    return JSONResponse({"message": await do_print(req, req.copies, req.density or settings.density, active())})


# --- app ------------------------------------------------------------------
HEADERS = [
    (b"referrer-policy", b"no-referrer"), (b"x-content-type-options", b"nosniff"),
    (b"content-security-policy", b"default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' blob: data:; "
                                 b"worker-src blob:; frame-ancestors 'none'; base-uri 'none'"),
]
api_limit, mcp_limit, remote_limit = Limiter(120), Limiter(120), Limiter(120)


class Guard:
    """Access rules: optional token, no cross-site API calls, and in public mode a private MCP path and rate limits."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"].startswith(("/api", "/mcp")):
            headers = Request(scope).headers
            origin = headers.get("origin")
            if origin and scope["path"].startswith("/api") and urlsplit(origin).netloc != headers.get("host"):
                return await JSONResponse({"error": "Cross-site request refused"}, 403)(scope, receive, send)
            sent = headers.get("authorization", "")
            if TOKEN and not hmac.compare_digest(sent.encode(), f"Bearer {TOKEN}".encode()):
                return await JSONResponse({"error": "Token required"}, 401)(scope, receive, send)
            if PUBLIC:
                client = scope["client"][0] if scope.get("client") else ""
                if scope["path"].startswith("/mcp"):
                    secret = scope["path"].removeprefix("/mcp/")
                    if not SECRET.fullmatch(secret):
                        error = {"error": "Use the private MCP address shown on the web page"}
                        return await JSONResponse(error, 404)(scope, receive, send)
                    scope = {**scope, "path": "/mcp", "raw_path": b"/mcp", "room": secret}
                    allowed = mcp_limit.allow(secret if secret in rooms else client)
                else:
                    allowed = api_limit.allow(client)
                if not allowed:
                    return await JSONResponse({"error": "Too many requests; wait a minute"}, 429)(scope, receive, send)

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                message = {**message, "headers": [*message.get("headers", []), *HEADERS]}
            await send(message)

        await self.app(scope, receive, send_with_headers if scope["type"] == "http" else send)


# MCP clients do not send Origin; browsers do, so an empty origin list keeps web pages out.
mcp_app = mcp.streamable_http_app(
    stateless_http=True, json_response=True, max_request_body_size=MAX_BODY,
    transport_security=TransportSecuritySettings(validate_host=False, allowed_origins=[]))


async def remote_app(scope, receive, send):
    """What the internet may reach in private mode: MCP at the secret link."""
    if scope["type"] != "http":
        return
    if not hmac.compare_digest(scope["path"].encode(), f"/mcp/{remote_secret()}".encode()):
        return await JSONResponse({"error": "Not found"}, 404)(scope, receive, send)
    if not remote_limit.allow("remote"):
        return await JSONResponse({"error": "Too many requests; wait a minute"}, 429)(scope, receive, send)
    await mcp_app({**scope, "path": "/mcp", "raw_path": b"/mcp"}, receive, send)


class RemoteServer(uvicorn.Server):
    def capture_signals(self):  # the main server handles Ctrl+C and docker stop
        return contextlib.nullcontext()


@contextlib.asynccontextmanager
async def lifespan(_):
    async with mcp.session_manager.run():
        if PUBLIC:
            yield
        else:
            remote = RemoteServer(uvicorn.Config(remote_app, host="0.0.0.0", port=REMOTE_PORT, lifespan="off",
                                                 ws="none", access_log=False, timeout_graceful_shutdown=5))
            serving = asyncio.create_task(remote.serve())
            yield
            remote.should_exit = True
            await serving
    await printer.close()


async def index(_):
    return FileResponse(STATIC / "index.html")


async def config(_):
    return JSONResponse({"public": PUBLIC, "bluetooth": not PUBLIC and has_bluetooth()})


async def pair_local(ws):
    await pair(ws, local=True, token=TOKEN)


async def healthz(_):
    return JSONResponse({"ok": True})


routes = [
    Route("/", index),
    Route("/healthz", healthz),
    Route("/config", config),
    Mount("/static", StaticFiles(directory=STATIC)),
    Route("/api/preview", post_preview, methods=["POST"]),
    Route("/api/label", get_label),
    WebSocketRoute("/pair", pair if PUBLIC else pair_local),
]
if not PUBLIC:
    routes += [
        Route("/api/status", get_status),
        Route("/api/scan", get_scan),
        Route("/api/settings", get_settings, methods=["GET"]),
        Route("/api/settings", put_settings, methods=["PUT"]),
        Route("/api/print", post_print, methods=["POST"]),
        Route("/api/remote", remote_link, methods=["GET", "POST"]),
    ]
app = Guard(Starlette(lifespan=lifespan, routes=[*routes, Mount("/", mcp_app)]))
