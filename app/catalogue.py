"""Identifies a label roll. Its chip holds only a product barcode, so name and size come from NIIMBOT's catalogue.

Only that barcode is sent. LABEL_LOOKUP=false turns the lookup off. Endpoint found by hass-niimbot (MIT)."""
import asyncio
import json
import logging
import os
import re
import urllib.request

log = logging.getLogger("niimbot")
ENABLED = os.getenv("LABEL_LOOKUP", "true").strip().lower() not in {"0", "false", "no", "off"}
URL = "https://print.niimbot.com/api/template/getCloudTemplateByOneCode"
BARCODE = re.compile(r"[A-Za-z0-9]{4,32}")
known: dict[str, dict | None] = {}  # None: looked up, not in the catalogue


def _fetch(barcode: str) -> dict:
    request = urllib.request.Request(URL, json.dumps({"oneCode": barcode}).encode(), {
        "Content-Type": "application/json", "niimbot-user-agent": "AppVersionName/6.6.5 Client/niimbot-bridge"})
    with urllib.request.urlopen(request, timeout=8) as response:
        return json.loads(response.read(1_000_000))


def parse(data: dict) -> dict:
    names = {n.get("languageCode"): n.get("name") for n in (data.get("names") or []) + (data.get("labelNames") or [])}
    info = {"name": str(names.get("en") or data.get("name") or "")[:64] or None, "width_mm": None, "height_mm": None}
    try:
        length, height = sorted((float(data["width"]), float(data["height"])), reverse=True)
    except (KeyError, TypeError, ValueError):
        return info
    if 10 <= length <= 120 and 6 <= height <= 16:  # what the D110 takes, fed along its long side
        info.update(width_mm=length, height_mm=height)
    return info


async def lookup(barcode: str | None) -> dict | None:
    """Name and size, or None when unknown. Never raises: printing works without it."""
    if not ENABLED or not barcode or not BARCODE.fullmatch(barcode):
        return None
    if barcode not in known:
        try:
            data = (await asyncio.to_thread(_fetch, barcode)).get("data")
            if len(known) > 5000:
                known.clear()
            known[barcode] = parse(data) if data else None
        except Exception as e:  # network trouble: try again next time
            log.warning("Label lookup failed: %s", type(e).__name__)
            return None
    return known[barcode]
