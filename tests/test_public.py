import base64
import importlib
import io

import pytest
from PIL import Image
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import test_app  # noqa: F401  (sets the environment before the app is imported)
from app import main, pairing

A, B = "a" * 32, "b" * 32
ORIGIN = {"origin": "http://testserver"}


@pytest.fixture
def client(monkeypatch):
    with monkeypatch.context() as m:
        m.setenv("PUBLIC", "true")
        app = importlib.reload(main)
        with TestClient(app.app) as c:
            yield c
    importlib.reload(main)
    pairing.rooms.clear()


def call(c, secret, tool, args=None):
    res = c.post(f"/mcp/{secret}", headers={"accept": "application/json, text/event-stream"}, json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": args or {}}})
    assert res.status_code == 200, res.text
    return res.json()["result"]


def join(ws, secret, **state):
    ws.send_json({"secret": secret, "state": {"connected": True, "printer": "D110-X", **state}})
    assert ws.receive_json() == {"type": "ready"}


def test_only_public_routes_exist(client):
    assert client.get("/config").json() == {"public": True, "bluetooth": False}
    assert client.post("/api/preview", json={"text": "x"}).status_code == 200
    for method, path in [("post", "/api/print"), ("get", "/api/scan"), ("get", "/api/settings"), ("get", "/api/status"),
                         ("post", "/mcp"), ("post", "/mcp/short")]:
        assert getattr(client, method)(path).status_code == 404, path


def test_each_address_reaches_only_its_own_tab(client):
    with client.websocket_connect("/pair", headers=ORIGIN) as a, client.websocket_connect("/pair", headers=ORIGIN) as b:
        join(a, A, printer="D110-A", width_mm=30)
        join(b, B, printer="D110-B")
        assert "D110-A" in call(client, A, "printer_status")["content"][0]["text"]
        assert "D110-B" in call(client, B, "printer_status")["content"][0]["text"]

        import threading
        out = {}
        job = threading.Thread(target=lambda: out.update(call(client, A, "print_label", {"text": "Hi", "copies": 2})))
        job.start()
        msg = a.receive_json()
        assert (msg["type"], msg["copies"], msg["density"]) == ("print", 2, 2)
        assert Image.open(io.BytesIO(base64.b64decode(msg["png"]))).size == (240, 96)  # the tab's 30 mm label
        a.send_json({"type": "result", "id": msg["id"], "error": "out of labels"})
        job.join(5)
        assert out["isError"] and "out of labels" in out["content"][0]["text"]


def test_without_a_tab_only_preview_works(client):
    assert not call(client, A, "preview_label", {"text": "Hi"}).get("isError")
    refused = call(client, A, "print_label", {"text": "Hi"})
    assert refused["isError"] and "No printer is paired" in refused["content"][0]["text"]


def test_newest_tab_wins_and_rooms_disappear(client):
    with client.websocket_connect("/pair", headers=ORIGIN) as old, client.websocket_connect("/pair", headers=ORIGIN) as new:
        join(old, A)
        join(new, A, printer="D110-NEW")
        with pytest.raises(WebSocketDisconnect) as e:
            old.receive_json()
        assert e.value.code == pairing.REPLACED
        assert "D110-NEW" in call(client, A, "printer_status")["content"][0]["text"]
    assert not pairing.rooms


def test_bad_pairings_are_refused(client):
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/pair", headers={"origin": "http://evil.example"}):
            pass
    for hello in [{"secret": "short", "state": {}}, {"secret": A, "state": {"width_mm": 9999}}, []]:
        with client.websocket_connect("/pair", headers=ORIGIN) as ws:
            ws.send_json(hello)
            with pytest.raises(WebSocketDisconnect):
                ws.receive_json()


def test_requests_are_limited(client):
    codes = [client.post("/api/preview", json={"text": "x"}).status_code for _ in range(125)]
    assert codes[0] == 200 and codes[-1] == 429
