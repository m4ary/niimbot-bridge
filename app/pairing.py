"""A browser tab that owns the Bluetooth link; the server relays jobs to it. In public mode each visitor has one.

A room exists only while its tab is open. The tab invents the secret; nothing is stored on disk."""
import asyncio
import base64
import hmac
import itertools
import re
import time
from collections import deque
from typing import Annotated
from urllib.parse import urlsplit

from PIL import Image
from pydantic import BaseModel, Field, ValidationError
from starlette.websockets import WebSocket, WebSocketDisconnect

from .printer import PrinterError
from .render import png

SECRET = re.compile(r"[A-Za-z0-9_-]{32,64}")
MAX_ROOMS = 1000
REPLACED, FULL, REFUSED = 4001, 4002, 4003  # WebSocket close codes the page understands

Name = Annotated[str, Field(max_length=64)]


class State(BaseModel):
    """What the page last said about its printer and label size."""
    connected: bool = False
    printer: Name | None = None
    model: Name | None = None
    battery_percent: Annotated[int, Field(ge=0, le=100)] | None = None
    labels_remaining: Annotated[int, Field(ge=0)] | None = None
    labels_total: Annotated[int, Field(ge=0)] | None = None
    label_name: Name | None = None
    width_mm: Annotated[float, Field(ge=10, le=120)] = 40
    height_mm: Annotated[float, Field(ge=6, le=16)] = 12
    density: Annotated[int, Field(ge=1, le=3)] = 2


class Limiter:
    """At most `limit` events per key per minute."""

    def __init__(self, limit: int):
        self.limit = limit
        self.hits: dict[str, deque] = {}

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        if len(self.hits) > 10_000:
            self.hits = {k: v for k, v in self.hits.items() if v[-1] > now - 60}
        hits = self.hits.setdefault(key, deque())
        while hits and hits[0] <= now - 60:
            hits.popleft()
        if len(hits) >= self.limit:
            return False
        hits.append(now)
        return True


class Room:
    """Same interface as printer.Printer, backed by a browser tab."""

    def __init__(self, ws: WebSocket, state: State):
        self.ws, self.state = ws, state
        self.lock = asyncio.Lock()
        self.pending: dict[int, asyncio.Future] = {}
        self.ids = itertools.count(1)
        self.prints = Limiter(10)

    async def status(self) -> dict:
        return {**self.state.model_dump(exclude={"width_mm", "height_mm", "density"}), "busy": self.lock.locked()}

    async def print(self, label: Image.Image, copies: int, density: int):
        if not self.prints.allow("print"):
            raise PrinterError("Too many print jobs; wait a minute")
        async with self.lock:
            if not self.state.connected:
                raise PrinterError("The browser tab is open, but its printer is not connected. "
                                   "Turn the printer on and click Connect printer in the tab.")
            job, done = next(self.ids), asyncio.get_running_loop().create_future()
            self.pending[job] = done
            try:
                await self.ws.send_json({"type": "print", "id": job, "copies": copies, "density": density,
                                         "png": base64.b64encode(png(label)).decode()})
                error = await asyncio.wait_for(done, 60 + 15 * copies)
            except TimeoutError:
                raise PrinterError("The browser did not confirm the print. Some copies may have printed.") from None
            except (RuntimeError, WebSocketDisconnect):
                raise PrinterError("The browser tab closed before the job was sent") from None
            finally:
                self.pending.pop(job, None)
            if error:
                raise PrinterError(error)

    def finish(self, job, error: str | None):
        done = self.pending.get(job)
        if done and not done.done():
            done.set_result(error)

    def closed(self):
        for job in list(self.pending):
            self.finish(job, "The browser tab closed during the print. Some copies may have printed.")


rooms: dict[str, Room] = {}
connects = Limiter(30)


LOCAL = "local"  # the one room outside public mode; the newest tab gets it


async def pair(ws: WebSocket, local: bool = False, token: str = ""):
    """The page's WebSocket: a hello with its secret, then state updates and print results."""
    origin = urlsplit(ws.headers.get("origin", "")).netloc
    if origin != ws.headers.get("host") or not connects.allow(ws.client.host if ws.client else ""):
        return await ws.close(REFUSED)
    await ws.accept()
    room = secret = None
    try:
        hello = await asyncio.wait_for(ws.receive_json(), 10)
        secret = hello["secret"]
        if not SECRET.fullmatch(secret):
            return await ws.close(REFUSED)
        if token and not hmac.compare_digest(str(hello.get("token")).encode(), token.encode()):
            return await ws.close(REFUSED)
        if local:
            secret = LOCAL
        room = Room(ws, State.model_validate(hello["state"]))
        old = rooms.get(secret)
        if old is None and len(rooms) >= MAX_ROOMS:
            return await ws.close(FULL)
        rooms[secret] = room
        if old:
            old.closed()
            try:
                await old.ws.close(REPLACED)
            except RuntimeError:
                pass  # it was already gone
        await ws.send_json({"type": "ready"})
        while True:
            msg = await ws.receive_json()
            if msg["type"] == "state":
                room.state = State.model_validate(msg["state"])
            elif msg["type"] == "result":
                room.finish(msg["id"], str(msg["error"])[:300] if msg.get("error") else None)
    except (WebSocketDisconnect, RuntimeError):
        pass
    except (TimeoutError, KeyError, TypeError, ValueError, ValidationError):
        await ws.close(REFUSED)
    finally:
        if room:
            room.closed()
            if rooms.get(secret) is room:
                del rooms[secret]
