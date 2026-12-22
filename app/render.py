"""Turns a label description into the exact 1-bit image that gets printed."""
import base64
import binascii
import io
from typing import Annotated, Literal

import qrcode
from PIL import Image, ImageOps
from pydantic import BaseModel, ConfigDict, Field

from . import typeset

DOTS_PER_MM = 8
HEAD_DOTS = 96  # the D110 print head is 12 mm wide
MARGIN_X, MARGIN_Y, GAP = 8, 3, 8


class Label(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: Annotated[str, Field(max_length=500)] = ""
    qr: Annotated[str, Field(max_length=500)] = ""
    image: str = ""  # base64 or data URL
    width_mm: Annotated[float, Field(ge=10, le=120)] = 40
    height_mm: Annotated[float, Field(ge=6, le=16)] = 12
    align: Literal["left", "center", "right"] = "center"
    font_size: Annotated[int | None, Field(ge=8, le=96)] = None  # dots; None fits the largest size
    text_x: Annotated[float, Field(ge=-120, le=120)] = 0  # mm from the automatic position, right is positive
    text_y: Annotated[float, Field(ge=-16, le=16)] = 0  # down is positive
    dither: bool = False


def _load_image(data: str) -> Image.Image:
    try:
        raw = base64.b64decode(data.split(",", 1)[1] if data.startswith("data:") else data, validate=True)
        img = Image.open(io.BytesIO(raw))
        if img.width * img.height > 25_000_000:
            raise ValueError("Image is too large (25 megapixels at most)")
        img = ImageOps.exif_transpose(img).convert("RGBA")
    except (binascii.Error, IndexError, OSError, Image.DecompressionBombError) as e:
        raise ValueError("Could not read the image; send a base64 PNG or JPEG") from e
    white = Image.new("RGBA", img.size, "white")
    return Image.alpha_composite(white, img).convert("L")


def _qr(data: str, height: int) -> Image.Image:
    code = qrcode.QRCode(border=0, error_correction=qrcode.constants.ERROR_CORRECT_L)
    code.add_data(data)
    code.make(fit=True)
    scale = height // code.modules_count
    if scale < 2:
        raise ValueError("QR content is too long to scan at this label height; shorten it")
    code.box_size = scale
    return code.make_image().get_image().convert("L")


def render(label: Label) -> Image.Image:
    """The label as printed. info["text"] holds the font size, box and move of the text, for the editor."""
    if not (label.text.strip() or label.qr or label.image):
        raise ValueError("The label is empty; give it text, a QR code or an image")
    # Rolls wider than the 12 mm print head keep an unprinted strip at the edges.
    width, height = round(label.width_mm * DOTS_PER_MM), min(round(label.height_mm * DOTS_PER_MM), HEAD_DOTS)
    canvas = Image.new("L", (width, height), 255)
    left, right = MARGIN_X, width - MARGIN_X
    inner = height - 2 * MARGIN_Y

    parts = []
    if label.qr:
        parts.append(_qr(label.qr, inner))
    if label.image:
        img = _load_image(label.image)
        alone = not (label.text.strip() or label.qr)
        img = ImageOps.contain(img, (right - left if alone else (right - left) // 2, inner))
        dither = Image.Dither.FLOYDSTEINBERG if label.dither else Image.Dither.NONE
        parts.append(img.convert("1", dither=dither).convert("L"))

    used = sum(part.width for part in parts) + GAP * (len(parts) - 1)
    if used > right - left:
        raise ValueError("The QR code and image do not fit side by side; use a longer label")
    x = left if label.text.strip() else (width - used) // 2
    for part in parts:
        canvas.paste(part, (x, (height - part.height) // 2))
        x += part.width + GAP
    text = None
    if label.text.strip():
        if right - x < 16:
            raise ValueError("No room left for the text; use a longer label")
        move = round(label.text_x * DOTS_PER_MM), round(label.text_y * DOTS_PER_MM)
        text = typeset.draw(canvas, label.text.strip(), (x, MARGIN_Y, right, height - MARGIN_Y), label.font_size,
                            label.align, move)
    out = canvas.convert("1", dither=Image.Dither.NONE)
    out.info["text"] = text
    return out


def png(img: Image.Image, scale: int = 1) -> bytes:
    out = io.BytesIO()
    img.resize((img.width * scale, img.height * scale), Image.Resampling.NEAREST).save(out, "PNG")
    return out.getvalue()
