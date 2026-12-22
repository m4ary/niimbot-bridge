"""Finds the printer and shares one connection. The NIIMBOT protocol lives in app/niimprint."""
import asyncio
import logging
import os
import re

from bleak import BleakScanner
from PIL import Image

from .niimprint import NiimbotDevice
from .niimprint.model import PrinterModel, get_printer_meta_by_model

log = logging.getLogger("niimbot")
IDLE_SECONDS = float(os.getenv("IDLE_SECONDS", "60"))


class PrinterError(Exception):
    pass


def describe(e: Exception) -> str:
    if isinstance(e, (FileNotFoundError, ConnectionRefusedError)):
        return ("Bluetooth is not reachable. On Linux, check that the Bluetooth service is running. On a Mac or Windows, "
                "open http://localhost:8080 in Chrome or Edge and click Connect printer.")
    return str(e) or type(e).__name__


NIIMBOT_SERVICE = "e7810a71-73ae-499d-8c15-faa9aef0c3f2"
MODELS = {m.value.replace("_", " ").upper(): m for m in PrinterModel if m.value != "UNKNOWN"}


def identify(name: str, services=()) -> dict:
    """Tell NIIMBOT printers from other Bluetooth devices by advertised name ("D110-F605...") or service."""
    model = None
    match = re.match(r"([A-Za-z]+\d*[A-Za-z]*(?:[ _](?:Pro|[A-Z]\d?[A-Z]?))?)[-_]\w{4,}", name)
    if match:
        model = MODELS.get(match[1].replace("_", " ").upper())
    meta = get_printer_meta_by_model(model) if model else None
    # Labels are drawn for a 12 mm, 203 dpi head that prints sideways, as on the D110
    fits = bool(meta and meta["dpi"] == 203 and meta["printheadPixels"] == 96)
    return {"niimbot": model is not None or NIIMBOT_SERVICE in services, "model": model.value if model else None,
            "supported": fits}


def matches(target: str, name: str | None, address: str) -> bool:
    return address.lower() == target.lower() or (name or "").lower().startswith(target.lower())


class Printer:
    def __init__(self, target: str):
        self.target = target
        self.lock = asyncio.Lock()
        self.device: NiimbotDevice | None = None
        self.handle = None  # what bleak needs to connect
        self.idle_task: asyncio.Task | None = None

    @property
    def connected(self) -> bool:
        return bool(self.device and self.device.is_connected)

    async def _find(self):
        if self.connected:
            return
        if self.target == "mock":
            from .mock import MockDevice, mock_handle
            self.handle, kind = mock_handle(), MockDevice
        else:
            self.handle, kind = await BleakScanner.find_device_by_filter(
                lambda d, adv: matches(self.target, adv.local_name or d.name, d.address), timeout=12), NiimbotDevice
        if self.handle is None:
            raise PrinterError(f"No printer matching '{self.target}' found. Turn it on, move it closer, "
                               "and close the NIIMBOT phone app.")
        if self.device is None or self.device.address != self.handle.address:
            self.device = kind(self.handle.address, keep_connection=True)

    async def _run(self, job):
        """Run a job exclusively, then keep the connection briefly in case another one follows."""
        async with self.lock:
            if self.idle_task:
                self.idle_task.cancel()
            try:
                await self._find()
                return await job(self.device, self.handle)
            except PrinterError:
                raise
            except Exception as e:
                log.exception("Printer failure")
                await self._disconnect()  # start the next job from a clean state
                raise PrinterError(describe(e)) from e
            finally:
                self.idle_task = asyncio.create_task(self._idle())

    async def _disconnect(self):
        if self.device:
            await self.device.disconnect()

    async def _idle(self):
        await asyncio.sleep(IDLE_SECONDS)
        async with self.lock:
            await self._disconnect()

    async def set_target(self, target: str):
        async with self.lock:
            await self._disconnect()
            self.target, self.device, self.handle = target, None, None

    async def close(self):
        if self.idle_task:
            self.idle_task.cancel()
        await self._disconnect()

    @staticmethod
    async def scan(seconds: float = 6) -> list[dict]:
        try:
            found = await BleakScanner.discover(timeout=seconds, return_adv=True)
        except Exception as e:
            raise PrinterError(f"Bluetooth scan failed: {describe(e)}") from e
        devices = [{"name": adv.local_name or d.name, "address": d.address, "rssi": adv.rssi,
                    **identify(adv.local_name or d.name, adv.service_uuids)}
                   for d, adv in found.values() if adv.local_name or d.name]
        return sorted(devices, key=lambda d: (not d["supported"], not d["niimbot"], -d["rssi"]))

    def cached(self) -> dict:
        """The last known state, without touching Bluetooth."""
        data = self.device.ble_data if self.device else None
        sensors = data.sensors if data else {}
        return {"printer": self.target, "connected": self.connected, "busy": self.lock.locked(),
                "model": data.model if data else None,
                "battery_percent": sensors.get("battery"),
                "labels_remaining": sensors.get("labels_remaining"),
                "labels_total": sensors.get("labels_total"),
                "label_barcode": sensors.get("label_sku")}

    async def status(self) -> dict:
        if not self.lock.locked():
            await self._run(lambda device, handle: device.update_device(handle))
        return self.cached()

    async def print(self, label: Image.Image, copies: int, density: int):
        """Print a landscape label. It is turned 90 degrees clockwise to match the paper feed."""
        page = label.transpose(Image.Transpose.ROTATE_270)

        async def job(device, handle):
            result = await device.print_image(handle, page, density=density, copies=copies)
            if result["status"] != "ok":
                raise PrinterError("The print was cancelled. Some copies may have printed.")

        await self._run(job)
