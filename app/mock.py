"""A simulated D110 behind the real driver, for tests and for trying the UI without a printer."""
import asyncio
from types import SimpleNamespace

from PIL import Image

from .niimprint.packet import NiimbotPacket
from .niimprint.parser import NiimbotDevice
from .niimprint.printer import BaseTransport, PrinterClient

# Values from a real D110 capture (niimbluelib src/test/dumps.ts)
INFO = {8: "0900", 9: "0522", 10: "03", 11: "47333236303330333036", 12: "051e", 7: "04", 3: "01"}
HEARTBEAT = "0fd700640064324d0103"
ROLL = "881dab43d38c000008303232383232383010505a314733313133333030303033383500fc004d01"
# Accepted commands and the type of their reply
ACKS = {0x21: 0x31, 0x23: 0x33, 0x01: 0x02, 0x20: 0x30, 0x03: 0x04, 0x13: 0x14, 0x15: 0x16, 0xE3: 0xE4, 0xF3: 0xF4}


def mock_handle():
    return SimpleNamespace(name="D110-MOCK", address="00:00:00:00:00:00")


class MockTransport(BaseTransport):
    last_page: Image.Image | None = None  # what came out of the "printer", as fed
    copies = 0
    fail_with: int | None = None  # error code to raise at the end of the page

    def __init__(self):
        self.inbox: asyncio.Queue[bytes] = asyncio.Queue()

    async def start_notify(self, uuid):
        pass

    async def stop_notify(self, uuid):
        pass

    async def read(self, length, timeout=30.0):
        return await asyncio.wait_for(self.inbox.get(), timeout)

    def reply(self, kind: int, data: bytes):
        self.inbox.put_nowait(NiimbotPacket(kind, data).to_bytes())

    async def write(self, data, response=True):
        pkt = NiimbotPacket.from_bytes(bytes(data))
        cmd, body = pkt.type, bytes(pkt.data)
        if cmd in (0x83, 0x85):
            self.draw(cmd, body)
        elif cmd == 0x84:
            pass  # empty rows
        elif cmd == 0x40 and body[0] in INFO:
            self.reply(0x40 + body[0], bytes.fromhex(INFO[body[0]]))
        elif cmd == 0xDC:
            self.reply(0xDD, bytes.fromhex(HEARTBEAT))
        elif cmd == 0x1A:
            self.reply(0x1B, bytes.fromhex(ROLL))
        elif cmd == 0xA3:
            self.reply(0xB3, self.quantity.to_bytes(2, "big") + b"\x64\x64")
        elif cmd == 0xE3 and MockTransport.fail_with:
            self.reply(0xDB, bytes([MockTransport.fail_with]))
        elif cmd in ACKS:
            if cmd == 0x13:
                rows, cols = int.from_bytes(body[:2], "big"), int.from_bytes(body[2:4], "big")
                self.page = Image.new("1", (cols, rows), 1)
            elif cmd == 0x15:
                self.quantity = int.from_bytes(body, "big")
            self.reply(ACKS[cmd], b"\x01")
            if cmd == 0xE3:
                MockTransport.last_page = self.page
                MockTransport.copies += self.quantity
                self.reply(0xE0, self.quantity.to_bytes(2, "big"))
        else:
            self.reply(0x00, b"\x01")  # not supported

    def draw(self, cmd: int, body: bytes):
        y, repeat, rest = int.from_bytes(body[:2], "big"), body[5], body[6:]
        if cmd == 0x85:
            dots = [i for i in range(len(rest) * 8) if rest[i // 8] & (0x80 >> i % 8)]
        else:
            dots = [int.from_bytes(rest[i:i + 2], "big") for i in range(0, len(rest), 2)]
        for x in dots:
            for row in range(y, y + repeat):
                self.page.putpixel((x, row), 0)


class MockDevice(NiimbotDevice):
    """The real driver with only the Bluetooth link replaced."""

    async def _ensure_printer(self, ble_device):
        if not self.is_connected:
            async def disconnect():
                self.client.is_connected = False
            self.client = SimpleNamespace(is_connected=True, disconnect=disconnect)
            self._printer = PrinterClient(transport=MockTransport())
        return self._printer

    async def _release_printer(self):
        pass
