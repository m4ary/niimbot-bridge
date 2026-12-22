import asyncio
import os
import re
import tempfile
from pathlib import Path

os.environ.update(PRINTER="mock", DATA_DIR=tempfile.mkdtemp(), TOKEN="")

import pytest
from mcp import Client
from PIL import Image, ImageChops
from starlette.testclient import TestClient

from app import main, typeset
from app.mock import MockTransport
from app.printer import Printer, PrinterError, matches
from app.render import Label, render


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


def test_http_api(monkeypatch):
    with TestClient(main.app) as c:
        assert c.get("/").status_code == 200
        assert c.post("/api/preview", json={"text": "hi"}).headers["content-type"] == "image/png"
        before = MockTransport.copies
        assert c.post("/api/print", json={"text": "hi", "copies": 2}).status_code == 200
        assert MockTransport.copies == before + 2
        status = c.get("/api/status?live=1").json()
        assert (status["model"], status["battery_percent"], status["labels_remaining"]) == ("D110", 75, 175)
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
