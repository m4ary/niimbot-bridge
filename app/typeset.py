"""Text with emoji. Pillow has no font fallback, so each line is split into text and emoji runs."""
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

from PIL import ImageDraw, ImageFont

TEXT_FONT = "DejaVuSans-Bold.ttf"
EMOJI_FONT = str(Path(__file__).parent / "static" / "fonts" / "NotoEmoji.ttf")
EMOJI_SCALE = 0.85  # emoji fill their whole box, so they look too big next to letters at the same size

_EXTEND = "[️⃣\U0001F3FB-\U0001F3FF\U000E0020-\U000E007F]"
# One character plus what modifies it: skin tones, joined emoji such as families, keycaps
CLUSTER = re.compile(f".{_EXTEND}*(?:‍[←-⯿\U0001F000-\U0001FAFF]{_EXTEND}*)*", re.S)

# Older symbols that are emoji by default (Unicode Emoji_Presentation). The text font has thin versions of some.
_DEFAULT_EMOJI = re.compile("[⌚⌛⏩-⏬⏰⏳◽◾☔☕♈-♓♿⚓⚡⚪⚫⚽⚾⛄⛅⛎⛔⛪⛲⛳⛵⛺⛽✅✊✋✨❌❎❓-❕❗➕-➗➰➿⬛⬜⭐⭕]")


@lru_cache(maxsize=256)
def _font(emoji: bool, size: int):
    if not emoji:
        return ImageFont.truetype(TEXT_FONT, size)
    font = ImageFont.truetype(EMOJI_FONT, max(8, round(size * EMOJI_SCALE)))
    font.set_variation_by_axes([600])
    return font


@lru_cache(maxsize=4096)
def _has(emoji: bool, char: str) -> bool:
    """Whether the font has this character, judged by comparing it with the missing-character box."""
    def shape(c):
        mask = _font(emoji, 40).getmask(c)
        return mask.size, bytes(mask)
    return shape(char) != shape("\U0010FFFE")


@lru_cache(maxsize=1024)
def _runs(line: str) -> tuple[tuple[bool, str], ...]:
    """Split into (is emoji, text) in the order they are drawn, left to right."""
    runs: list[list] = []
    for cluster in CLUSTER.findall(line):
        base = cluster[0]
        emoji = (base >= "\U0001F000" or bool(_DEFAULT_EMOJI.match(base)) or "️" in cluster or "⃣" in cluster
                 or (not _has(False, base) and _has(True, base)))
        if runs and runs[-1][0] == emoji:
            runs[-1][1] += cluster
        else:
            runs.append([emoji, cluster])
    direction = next((d for d in map(unicodedata.bidirectional, line) if d in ("L", "R", "AL")), "L")
    return tuple((e, t) for e, t in (runs if direction == "L" else reversed(runs)))


def check(text: str):
    """Refuse characters that would print as empty boxes."""
    missing = []
    for line in text.split("\n"):
        for emoji, run in _runs(line):
            for cluster in CLUSTER.findall(run) if emoji else run:
                char = cluster[0]
                if not char.isspace() and unicodedata.category(char) != "Cf" and not _has(emoji, char):
                    missing.append(cluster)
    if missing:
        raise ValueError(f"These characters cannot be printed: {' '.join(dict.fromkeys(missing))}")


def width(line: str, size: int) -> float:
    return sum(_font(emoji, size).getlength(run) for emoji, run in _runs(line))


def wrap(text: str, size: int, limit: int) -> list[str] | None:
    """Wrap on spaces. None when a single word is wider than the space."""
    lines = []
    for paragraph in text.split("\n"):
        line = ""
        for word in paragraph.split():
            if width(word, size) > limit:
                return None
            joined = f"{line} {word}".strip()
            if width(joined, size) <= limit:
                line = joined
            else:
                lines.append(line)
                line = word
        lines.append(line)
    return lines


def layout(lines: list[str], size: int, align: str):
    """Place every run. Returns [(x, baseline, font, text)] and the box the ink covers."""
    widths = [width(line, size) for line in lines]
    placed, boxes = [], []
    for i, line in enumerate(lines):
        x = {"left": 0, "center": 0.5, "right": 1}[align] * (max(widths) - widths[i])
        y = i * (round(size * 0.95) + 2)
        for emoji, run in _runs(line):
            font = _font(emoji, size)
            placed.append((round(x), y, font, run))
            x0, y0, x1, y1 = font.getbbox(run, anchor="ls")
            if x1 > x0 and y1 > y0:
                boxes.append((round(x) + x0, y + y0, round(x) + x1, y + y1))
            x += font.getlength(run)
    if not boxes:
        return placed, (0, 0, 0, 0)
    left, top, right, bottom = zip(*boxes)
    return placed, (min(left), min(top), max(right), max(bottom))


def draw(canvas, text: str, box: tuple[int, int, int, int], size: int | None, align: str, move=(0, 0)):
    """Draw text in the box, at the given size or the largest that fits, then moved by some dots.

    Moving can leave the box but not the label. Returns the size, the (x, y, width, height) covered and the move that was possible."""
    check(text)
    left, top, right, bottom = box
    pen = ImageDraw.Draw(canvas)
    pen.fontmode = "1"  # no grey edges
    for candidate in [size] if size else range(96, 9, -1):
        lines = wrap(text, candidate, right - left)
        if lines is None:
            continue
        placed, (x0, y0, x1, y1) = layout(lines, candidate, align)
        slack, spare = right - left - (x1 - x0), bottom - top - (y1 - y0)
        if slack >= 0 and spare >= 0:
            dx = left - x0 + {"left": 0, "center": slack // 2, "right": slack}[align]
            dy = top - y0 + spare // 2
            home = dx, dy
            dx = min(max(dx + move[0], -x0), canvas.width - x1)
            dy = min(max(dy + move[1], -y0), canvas.height - y1)
            for x, y, font, run in placed:
                pen.text((x + dx, y + dy), run, font=font, fill=0, anchor="ls")
            return candidate, (x0 + dx, y0 + dy, x1 - x0, y1 - y0), (dx - home[0], dy - home[1])
    raise ValueError("Text does not fit; shorten it, use a smaller font size or a longer label")
