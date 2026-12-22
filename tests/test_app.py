import asyncio
import contextlib
import importlib
import os
import re
import tempfile
import threading
import time
from pathlib import Path

os.environ.update(PRINTER="mock", DATA_DIR=tempfile.mkdtemp(), TOKEN="")

import httpx2
import pytest
from mcp import Client
from PIL import Image, ImageChops, ImageOps
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app import catalogue, main, typeset
from app.mock import MockTransport
from app.printer import Printer, PrinterError, identify, matches
from app.render import Label, render


ROLL = {"data": {"width": 30, "height": 15, "names": [{"languageCode": "en", "name": "T15*30 WHITE"}]}}


@pytest.fixture(autouse=True)
def catalogue_offline(monkeypatch):
    catalogue.known.clear()
    monkeypatch.setattr(catalogue, "_fetch", lambda barcode: ROLL if barcode == "02282280" else {"data": None})


def printed(img, copies=1):
    async def go():
        printer = Printer("mock")
        await printer.print(img, copies, 2)
        await printer.close()
    asyncio.run(go())
    return MockTransport.last_page.transpose(Image.Transpose.ROTATE_90)


@pytest.mark.parametrize("label", [
    Label(text="Hello"), Label(text="Spare fuses\n10 A", qr="https://example.com/a/1"),
    Label(qr="x"), Label(text="i", width_mm=120, height_mm=15), Label(text="مرحبا", height_mm=7), Label(text="Tools 🔧"),
])
def test_printed_dots_equal_preview(label):
    img = render(label)
    got = printed(img, 2)
    assert got.size == img.size
    assert ImageChops.difference(got.convert("L"), img.convert("L")).getbbox() is None


def test_label_is_fed_left_edge_first():
    img = Image.new("1", (100, 96), 1)
    img.putpixel((0, 0), 0)
    printed(img)
    assert MockTransport.last_page.getpixel((95, 0)) == 0  # turned clockwise, as niimbluelib does for the D110


@pytest.mark.parametrize("label", [
    Label(), Label(text="漢字"), Label(text="W" * 200), Label(qr="x" * 500), Label(text="a", image="nope"),
])
def test_bad_labels_are_refused(label):
    with pytest.raises(ValueError):
        render(label)


def test_emoji_have_glyphs_and_stay_together():
    assert typeset._runs("Tools 🔧") == ((False, "Tools "), (True, "🔧"))
    assert typeset._runs("مرحبا 🏠")[0] == (True, "🏠")  # right-to-left: the emoji ends up on the left
    for one in ["👨‍👩‍👧", "👍🏽", "🇸🇦", "❤️", "1️⃣", "⚡"]:
        assert typeset._runs(one) == ((True, one),)
        assert typeset.width(one, 40) == typeset.width("🔥", 40)
    picker = (Path(main.STATIC) / "emoji.js").read_text()
    for emoji in "".join(re.findall(r'"([^"]*)"\]', picker)).split():
        typeset.check(emoji)


def test_printer_error_is_reported_and_next_job_works(monkeypatch):
    async def go():
        printer, img = Printer("mock"), render(Label(text="a"))
        monkeypatch.setattr(MockTransport, "fail_with", 2)
        with pytest.raises(PrinterError, match="LackPaper"):
            await printer.print(img, 1, 2)
        assert not printer.connected
        monkeypatch.setattr(MockTransport, "fail_with", None)
        await printer.print(img, 1, 2)
        assert printer.connected
        await printer.close()
        assert not printer.connected
    asyncio.run(go())


def test_printer_matching():
    assert matches("D110", "D110-G326030306", "26:03:03:C3:F9:11")
    assert matches("26:03:03:c3:f9:11", None, "26:03:03:C3:F9:11")
    assert not matches("D110", "B1-X", "26:03:03:C3:F9:11")


def test_only_niimbot_printers_are_identified():
    d110 = identify("D110-A123456789")
    assert d110 == {"niimbot": True, "model": "D110", "supported": True}
    assert identify("B1-H332062548") == {"niimbot": True, "model": "B1", "supported": False}
    assert identify("Renamed", ["e7810a71-73ae-499d-8c15-faa9aef0c3f2"])["niimbot"]
    for other in ["DV2_24DCC3661ACA", "BK4239134", "DE2P", "BYD BLE3", "LYWSD03MMC", "mUlti-1754", "Govee_H60B0_449A",
                  "XBLOOM 577183", "BEVSN10052608100066", "[TV] Samsung 7 Series (65)"]:
        assert not identify(other)["niimbot"], other


def test_new_roll_sets_the_size_once(monkeypatch):
    monkeypatch.setattr(main, "settings", main.Settings(printer="mock"))
    async def go():
        first = await main.live_status()
        assert (first["label_name"], first["label_changed"]) == ("T15*30 WHITE", True)
        assert (main.settings.width_mm, main.settings.height_mm) == (30, 15)
        main.save_settings(main.settings.model_copy(update={"width_mm": 25}))
        again = await main.live_status()
        assert not again["label_changed"] and main.settings.width_mm == 25  # a manual size is kept
        await main.printer.close()
    asyncio.run(go())


def test_catalogue_failures_and_odd_sizes(monkeypatch):
    assert catalogue.parse({"width": 50, "height": 80, "name": "Big"}) == {"name": "Big", "width_mm": None, "height_mm": None}
    def down(_):
        raise OSError
    monkeypatch.setattr(catalogue, "_fetch", down)
    assert asyncio.run(catalogue.lookup("02282280")) is None and not catalogue.known
    assert asyncio.run(catalogue.lookup("../x")) is None


def test_text_can_be_moved_and_sized():
    size, (x, y, w, h), _ = render(Label(text="Hi", font_size=30)).info["text"]
    assert size == 30
    moved = render(Label(text="Hi", font_size=30, text_x=-5, text_y=1))
    assert moved.info["text"] == (30, (x - 40, y + 8, w, h), (-40, 8))
    box = ImageOps.invert(moved.convert("L")).getbbox()
    wanted = (x - 40, y + 8, x - 40 + w, y + 8 + h)
    assert all(abs(a - b) <= 4 for a, b in zip(box, wanted))  # the box includes the space beside letters
    _, far, used = render(Label(text="Hi", font_size=30, text_x=120, text_y=16)).info["text"]
    assert used == (far[0] - x, far[1] - y)  # what the label had room for, not what was asked
    assert (far[0] + w, far[1] + h) == (320, 96)  # stops at the edge


def test_http_api(monkeypatch):
    with TestClient(main.app) as c:
        assert c.get("/").status_code == 200
        assert c.post("/api/preview", json={"text": "hi"}).headers["content-type"] == "image/png"
        before = MockTransport.copies
        assert c.post("/api/print", json={"text": "hi", "copies": 2}).status_code == 200
        assert MockTransport.copies == before + 2
        status = c.get("/api/status?live=1").json()
        assert (status["model"], status["battery_percent"], status["labels_remaining"]) == ("D110", 75, 175)
        assert (status["label_name"], status["size"]) == ("T15*30 WHITE", [30, 15])
        assert c.post("/api/preview", json={"text": "hi"}).headers["x-text-box"].count(",") == 3
        assert c.post("/api/print", json={"text": "hi", "copies": 999}).status_code == 422
        assert c.post("/api/print", content="{").status_code == 422
        assert c.put("/api/settings", json={"width_mm": 30}).json()["width_mm"] == 30
        assert main.load_settings().width_mm == 30
        evil = {"Origin": "http://evil.example"}
        assert c.post("/api/print", json={"text": "hi"}, headers=evil).status_code == 403
        assert c.post("/mcp", json={}, headers=evil).status_code == 403
        monkeypatch.setattr(main, "TOKEN", "secret")
        assert c.get("/api/settings").status_code == c.post("/mcp", json={}).status_code == 401
        assert c.get("/api/settings", headers={"Authorization": "Bearer secret"}).status_code == 200


def test_mcp_tools():
    async def go():
        async with Client(main.mcp) as c:
            assert {t.name for t in (await c.list_tools()).tools} == {"printer_status", "preview_label", "print_label"}
            before = MockTransport.copies
            shown = await c.call_tool("preview_label", {"text": "Hi"})
            assert shown.content[0].type == "image" and MockTransport.copies == before
            done = await c.call_tool("print_label", {"text": "Hi"})
            assert not done.is_error and MockTransport.copies == before + 1
            for args, reason in [({}, "empty"), ({"text": "a", "width_mm": 500}, "width_mm")]:
                refused = await c.call_tool("print_label", args)
                assert refused.is_error and reason in refused.content[0].text
        await main.printer.close()
    asyncio.run(go())


def test_secret_link(monkeypatch):
    call = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    accept = {"accept": "application/json, text/event-stream"}
    importlib.reload(main)  # the MCP session manager starts only once per load
    monkeypatch.setattr(main, "TOKEN", "secret")  # the link works without it, but reading the link does not
    monkeypatch.setattr(main, "tunnel_url", lambda: "https://a-b.trycloudflare.com")
    with TestClient(main.app) as c, httpx2.Client(base_url="http://127.0.0.1:8081") as remote:
        assert c.get("/api/remote").status_code == 401
        auth = {"authorization": "Bearer secret"}
        link = lambda method="GET": c.request(method, "/api/remote", headers=auth).json()["url"]
        base, _, secret = link().partition("/mcp/")
        path = f"/mcp/{secret}"
        assert base == "https://a-b.trycloudflare.com" and link() == base + path and len(secret) > 40
        for _ in range(50):
            with contextlib.suppress(httpx2.ConnectError):
                remote.get("/")
                break
            time.sleep(0.1)
        assert "print_label" in remote.post(path, json=call, headers=accept).text
        for other in ["/", "/mcp", "/mcp/", "/mcp/wrong", "/api/settings", "/api/remote", "/healthz", "/static/app.js"]:
            assert remote.get(other).status_code == 404, other
        assert link("POST") != base + path
        assert remote.post(path, json=call, headers=accept).status_code == 404
        monkeypatch.setattr(main, "tunnel_url", lambda: None)
        assert link() is None


def test_browser_tab_can_be_the_printer(monkeypatch):
    importlib.reload(main)
    monkeypatch.setattr(main, "has_bluetooth", lambda: False)  # like Docker on a Mac
    monkeypatch.setattr(main, "TOKEN", "secret")
    auth, origin = {"authorization": "Bearer secret"}, {"origin": "http://testserver"}
    state = {"connected": True, "printer": "D110-TAB"}

    def tool(name, **arguments):
        return c.post("/mcp", headers={**auth, "accept": "application/json, text/event-stream"}, json={
            "jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}}).json()["result"]

    with TestClient(main.app) as c:
        assert c.get("/config").json() == {"public": False, "bluetooth": False}
        assert "Connect printer" in tool("print_label", text="Hi")["content"][0]["text"]
        assert c.post("/api/print", json={"text": "Hi"}, headers=auth).status_code == 503
        with c.websocket_connect("/pair", headers=origin) as ws:  # without the token
            ws.send_json({"secret": "a" * 32, "state": state})
            with pytest.raises(WebSocketDisconnect):
                ws.receive_json()
        with c.websocket_connect("/pair", headers=origin) as ws:
            ws.send_json({"secret": "a" * 32, "token": "secret", "state": state})
            assert ws.receive_json() == {"type": "ready"}
            assert "D110-TAB" in tool("printer_status")["content"][0]["text"]
            assert c.get("/api/status", headers=auth).json()["printer"] == "D110-TAB"
            out = {}
            for start in (lambda: out.update(tool("print_label", text="Hi")),
                          lambda: out.update(c.post("/api/print", json={"text": "Hi"}, headers=auth).json())):
                job = threading.Thread(target=start)
                job.start()
                msg = ws.receive_json()
                assert msg["type"] == "print"
                ws.send_json({"type": "result", "id": msg["id"], "error": None})
                job.join(5)
            assert not out["isError"] and out["message"].startswith("Printed 1 label")
            ws.send_json({"type": "state", "state": {**state, "connected": False}})
            time.sleep(0.2)
            assert "not connected" in tool("print_label", text="Hi")["content"][0]["text"]
        monkeypatch.setattr(main, "has_bluetooth", lambda: True)
        assert main.active() is main.printer  # the tab is gone: back to this machine's Bluetooth
