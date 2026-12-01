"""Draw simulator dialogues as Telegram-style phone screenshots (PIL only).

Only used to make portfolio images; the bot itself does not import this module.
Everything is drawn at 2x and downscaled, which gives smooth edges without extra deps.
"""

from __future__ import annotations

import html
import random
import re
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .handlers import MAIN_MENU

ROOT = Path(__file__).resolve().parent.parent
INTER = Path("/usr/share/fonts/opentype/inter")
LITERATA = ROOT / "tools" / "fonts" / "literata-cyrillic.woff2"
LITERATA_LATIN = ROOT / "tools" / "fonts" / "literata-latin.woff2"

W, H = 1080, 1920
S = 2  # supersampling

INK = (29, 33, 28)
LEAF = (52, 80, 58)
PAPER = (244, 239, 230)
CLAY = (158, 74, 38)
BUBBLE_IN = (255, 255, 255)
BUBBLE_OUT = (231, 248, 214)
TIME_IN = (150, 156, 150)
TIME_OUT = (98, 160, 92)
LINK = (42, 120, 190)

BOT_NAME = "Тиша · помічник"


# -- fonts ------------------------------------------------------------------------------
_font_cache: dict[tuple, ImageFont.FreeTypeFont] = {}


def font(style: str, size: float) -> ImageFont.FreeTypeFont:
    key = (style, size)
    if key not in _font_cache:
        if style.startswith("serif"):
            # Literata ships as two subsets (as self-hosted in the shop theme); "serif-latin*" picks the Latin one.
            src = LITERATA_LATIN if "latin" in style else LITERATA
            f = ImageFont.truetype(str(src), int(size * S))
            weight = 600 if "semibold" in style else 500
            f.set_variation_by_axes([min(72, max(12, size / 2)), weight])
        else:
            name = {
                "regular": "Inter-Regular.otf",
                "medium": "Inter-Medium.otf",
                "bold": "Inter-SemiBold.otf",
                "heavy": "Inter-Bold.otf",
                "italic": "Inter-Italic.otf",
                "code": "Inter-Medium.otf",
            }[style]
            f = ImageFont.truetype(str(INTER / name), int(size * S))
        _font_cache[key] = f
    return _font_cache[key]


# -- rich text --------------------------------------------------------------------------
def parse_rich(text: str) -> list[list[tuple[str, str]]]:
    """Telegram HTML subset -> paragraphs of (text, style) runs."""
    paragraphs: list[list[tuple[str, str]]] = [[]]
    style_stack = ["regular"]
    for part in re.split(r"(</?(?:b|i|code)>)", text):
        if not part:
            continue
        m = re.fullmatch(r"<(/?)(b|i|code)>", part)
        if m:
            if m.group(1):
                if len(style_stack) > 1:
                    style_stack.pop()
            else:
                style_stack.append({"b": "bold", "i": "italic", "code": "code"}[m.group(2)])
            continue
        chunks = html.unescape(part).split("\n")
        for i, chunk in enumerate(chunks):
            if i:
                paragraphs.append([])
            if chunk:
                paragraphs[-1].append((chunk, style_stack[-1]))
    return paragraphs


@dataclass
class Line:
    runs: list[tuple[str, str]]
    width: float


def wrap(paragraphs, max_w: float, size: float) -> list[Line]:
    lines: list[Line] = []
    for para in paragraphs:
        words: list[tuple[str, str]] = []
        for txt, st in para:
            for w in re.findall(r"\S+\s*|\s+", txt):
                words.append((w, st))
        cur: list[tuple[str, str]] = []
        cur_w = 0.0
        for w, st in words:
            ww = font(st, size).getlength(w) / S
            trimmed = font(st, size).getlength(w.rstrip()) / S
            if cur and cur_w + trimmed > max_w:
                lines.append(Line(cur, _width(cur, size)))
                cur, cur_w = [], 0.0
                w = w.lstrip()
                ww = font(st, size).getlength(w) / S
            cur.append((w, st))
            cur_w += ww
        lines.append(Line(cur, _width(cur, size)))
    return lines


def _width(runs, size) -> float:
    if not runs:
        return 0.0
    total = sum(font(st, size).getlength(t) for t, st in runs[:-1])
    total += font(runs[-1][1], size).getlength(runs[-1][0].rstrip())
    return total / S


# -- canvas helpers ---------------------------------------------------------------------
class Canvas:
    def __init__(self, w: int, h: int, bg=(255, 255, 255)):
        self.w, self.h = w, h
        self.img = Image.new("RGB", (w * S, h * S), bg)
        self.d = ImageDraw.Draw(self.img, "RGBA")

    @staticmethod
    def _s(*v):
        return [round(x * S) for x in v]

    def rect(self, x0, y0, x1, y1, fill, r=0, outline=None, width=1):
        self.d.rounded_rectangle(self._s(x0, y0, x1, y1), radius=r * S, fill=fill, outline=outline, width=width * S)

    def ellipse(self, x0, y0, x1, y1, fill=None, outline=None, width=1):
        self.d.ellipse(self._s(x0, y0, x1, y1), fill=fill, outline=outline, width=width * S)

    def poly(self, pts, fill):
        self.d.polygon([(x * S, y * S) for x, y in pts], fill=fill)

    def line(self, pts, fill, width=2):
        self.d.line([(x * S, y * S) for x, y in pts], fill=fill, width=round(width * S), joint="curve")

    def text(self, x, y, s, style, size, fill, anchor="ls"):
        self.d.text((x * S, y * S), s, font=font(style, size), fill=fill, anchor=anchor)

    def runs(self, x, y, line: Line, size, fill):
        cx = x
        for t, st in line.runs:
            color = fill
            self.d.text((cx * S, y * S), t, font=font(st, size), fill=color, anchor="ls")
            cx += font(st, size).getlength(t) / S

    def paste(self, im: Image.Image, x, y, mask=None):
        self.img.paste(im, (round(x * S), round(y * S)), mask)

    def final(self) -> Image.Image:
        return self.img.resize((self.w, self.h), Image.LANCZOS)


def rounded_mask(w, h, r, corners=(True, True, True, True)) -> Image.Image:
    m = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(m)
    d.rounded_rectangle((0, 0, w - 1, h - 1), radius=r, fill=255, corners=corners)
    return m


# -- wallpaper --------------------------------------------------------------------------
def wallpaper(c: Canvas, y0: float, y1: float) -> None:
    top, bottom = (232, 226, 210), (218, 212, 192)
    for y in range(int(y0), int(y1) + 1, 2):
        t = (y - y0) / max(1, y1 - y0)
        col = tuple(round(a + (b - a) * t) for a, b in zip(top, bottom))
        c.rect(0, y, c.w, y + 2, col)
    # Faint leaf doodles, like Telegram's pattern wallpapers.
    rnd = random.Random(7)
    step = 150
    for gy in range(int(y0) - 40, int(y1) + 40, step):
        for gx in range(-40, c.w + 40, step):
            x = gx + rnd.uniform(-30, 30) + (step / 2 if (gy // step) % 2 else 0)
            y = gy + rnd.uniform(-30, 30)
            ang = rnd.uniform(0, 3.14)
            _leaf(c, x, y, rnd.uniform(26, 40), ang)


def _leaf(c: Canvas, x, y, size, ang) -> None:
    import math

    col = (120, 110, 80, 26)
    pts = []
    for i in range(0, 361, 15):
        t = math.radians(i)
        px = size * math.cos(t)
        py = size * 0.42 * math.sin(t) * (1 - 0.35 * math.cos(t))
        pts.append((x + px * math.cos(ang) - py * math.sin(ang), y + px * math.sin(ang) + py * math.cos(ang)))
    c.d.line([(a * S, b * S) for a, b in pts], fill=col, width=3 * S // 2, joint="curve")
    c.line([(x - size * math.cos(ang), y - size * math.sin(ang)), (x + size * math.cos(ang), y + size * math.sin(ang))], col, 1.4)


# -- chrome -----------------------------------------------------------------------------
STATUS_H = 72
HEADER_H = 150


def status_bar(c: Canvas, time_s: str) -> None:
    c.rect(0, 0, c.w, STATUS_H, (255, 255, 255))
    c.text(64, 50, time_s, "bold", 34, (0, 0, 0))
    # signal
    for i in range(4):
        h = 10 + i * 6
        c.rect(860 + i * 14, 50 - h, 869 + i * 14, 50, (0, 0, 0), r=2)
    # wifi-ish arcs
    for i, r in enumerate((24, 16, 8)):
        c.d.arc(Canvas._s(930 - r, 52 - r, 930 + r, 52 + r), 225, 315, fill=(0, 0, 0), width=4 * S)
    c.ellipse(927, 49, 933, 55, fill=(0, 0, 0))
    # battery
    c.rect(966, 28, 1022, 54, None, r=7, outline=(0, 0, 0), width=2)
    c.rect(970, 32, 1008, 50, (0, 0, 0), r=4)
    c.rect(1024, 36, 1029, 46, (0, 0, 0), r=2)


def avatar(c: Canvas, x, y, d) -> None:
    c.ellipse(x, y, x + d, y + d, fill=LEAF)
    c.text(x + d / 2, y + d / 2 + 2, "Т", "serif-semibold", d * 0.52, PAPER, anchor="mm")


def header(c: Canvas, subtitle: str = "бот") -> None:
    y = STATUS_H
    c.rect(0, y, c.w, y + HEADER_H, (255, 255, 255))
    c.rect(0, y + HEADER_H - 1, c.w, y + HEADER_H, (222, 222, 222))
    c.line([(62, y + 52), (40, y + 75), (62, y + 98)], (60, 60, 60), 4.5)
    avatar(c, 100, y + 24, 102)
    c.text(232, y + 66, BOT_NAME, "bold", 40, (0, 0, 0))
    c.text(232, y + 114, subtitle, "regular", 32, (140, 140, 140))
    for i in range(3):
        c.ellipse(1012, y + 54 + i * 18, 1022, y + 64 + i * 18, fill=(70, 70, 70))


def input_bar(c: Canvas, y: float, keyboard_open: bool) -> None:
    c.rect(0, y, c.w, y + 120, (255, 255, 255))
    c.rect(0, y, c.w, y + 1, (225, 225, 225))
    # emoji face
    c.ellipse(36, y + 38, 80, y + 82, outline=(130, 130, 130), width=3)
    c.ellipse(49, y + 52, 54, y + 57, fill=(130, 130, 130))
    c.ellipse(62, y + 52, 67, y + 57, fill=(130, 130, 130))
    c.d.arc(Canvas._s(48, y + 54, 68, y + 72), 20, 160, fill=(130, 130, 130), width=3 * S)
    c.text(110, y + 72, "Повідомлення", "regular", 40, (160, 160, 160))
    # keyboard toggle
    kx = 900
    c.rect(kx, y + 42, kx + 50, y + 78, None, r=6, outline=(130, 130, 130), width=3)
    if keyboard_open:
        for i in range(3):
            c.rect(kx + 9 + i * 12, y + 52, kx + 16 + i * 12, y + 58, (130, 130, 130), r=1)
        c.rect(kx + 12, y + 64, kx + 38, y + 69, (130, 130, 130), r=1)
    # mic
    c.rect(996, y + 36, 1016, y + 70, None, r=10, outline=(130, 130, 130), width=3)
    c.d.arc(Canvas._s(988, y + 50, 1024, y + 84), 0, 180, fill=(130, 130, 130), width=3 * S)
    c.line([(1006, y + 84), (1006, y + 92)], (130, 130, 130), 3)


def reply_keyboard(markup: dict | None) -> list[list[str]]:
    if not markup or "keyboard" not in markup:
        return []
    return [[b["text"] for b in row] for row in markup["keyboard"]]


def keyboard_height(rows) -> float:
    return 0 if not rows else 18 + len(rows) * (100 + 12) + 30


def draw_keyboard(c: Canvas, y: float, rows) -> None:
    if not rows:
        return
    c.rect(0, y, c.w, c.h, (236, 237, 240))
    yy = y + 18
    for row in rows:
        n = len(row)
        gap = 14
        bw = (c.w - 28 - gap * (n - 1)) / n
        for i, label in enumerate(row):
            x = 14 + i * (bw + gap)
            c.rect(x, yy + 3, x + bw, yy + 100 + 3, (205, 207, 212), r=16)
            c.rect(x, yy, x + bw, yy + 100, (255, 255, 255), r=16)
            size = 36
            while font("medium", size).getlength(label) / S > bw - 30 and size > 26:
                size -= 1
            c.text(x + bw / 2, yy + 52, label, "medium", size, (20, 20, 20), anchor="mm")
            if label.startswith("Надіслати мій номер"):
                pass
        yy += 112


# -- bubbles ----------------------------------------------------------------------------
TEXT = 37
LH = 51
PAD_X, PAD_T, PAD_B = 34, 22, 18
MAX_TEXT_W = 760
BTN_H, BTN_GAP = 86, 8


@dataclass
class Block:
    h: float
    draw: object  # callable(c, y)
    side: str
    gap_before: float = 10


def _time_w(time_s, out) -> float:
    w = font("regular", 27).getlength(time_s) / S
    return w + (40 if out else 0)


def _draw_time(c: Canvas, x_right, y_base, time_s, out) -> None:
    col = TIME_OUT if out else TIME_IN
    if out:
        # double check mark
        cx = x_right - 34
        for dx in (0, 11):
            c.line([(cx + dx, y_base - 10), (cx + dx + 7, y_base - 3), (cx + dx + 20, y_base - 19)], col, 2.6)
        x_right -= 42
    c.text(x_right, y_base, time_s, "regular", 27, col, anchor="rs")


def bubble_shape(c: Canvas, x0, y0, x1, y1, out, tail, fill, r=34):
    c.rect(x0, y0, x1, y1, fill, r=r)
    if tail:
        # Square off the bottom corner on the sender's side and add a small hook.
        if out:
            c.rect(x1 - r, y1 - r, x1, y1, fill)
            c.poly([(x1 - 2, y1 - 30), (x1 + 16, y1), (x1 - 20, y1)], fill)
        else:
            c.rect(x0, y1 - r, x0 + r, y1, fill)
            c.poly([(x0 + 2, y1 - 30), (x0 - 16, y1), (x0 + 20, y1)], fill)


def shadow(c: Canvas, x0, y0, x1, y1, r=34):
    c.rect(x0, y0 + 2, x1, y1 + 2, (0, 0, 0, 18), r=r)


def text_block(e, out: bool, tail: bool) -> Block:
    paras = parse_rich(e.text)
    lines = wrap(paras, MAX_TEXT_W, TEXT)
    tw = _time_w(e.time, out)
    max_line = max((ln.width for ln in lines), default=0)
    last = lines[-1].width if lines else 0
    extra_line = last + tw + 20 > MAX_TEXT_W
    inner_w = max(max_line, last + tw + 20 if not extra_line else tw)
    inner_h = len(lines) * LH + (34 if extra_line else 0)
    bw, bh = inner_w + 2 * PAD_X, inner_h + PAD_T + PAD_B
    buttons = _inline_rows(e.markup)
    total_h = bh + (len(buttons) * (BTN_H + BTN_GAP) + 4 if buttons else 0)

    def draw(c: Canvas, y):
        x0 = W - 22 - bw if out else 22
        fill = BUBBLE_OUT if out else BUBBLE_IN
        shadow(c, x0, y, x0 + bw, y + bh)
        bubble_shape(c, x0, y, x0 + bw, y + bh, out, tail, fill)
        ty = y + PAD_T + 40
        for ln in lines:
            c.runs(x0 + PAD_X, ty, ln, TEXT, INK)
            ty += LH
        _draw_time(c, x0 + bw - 24, y + bh - 16, e.time, out)
        if buttons:
            draw_inline(c, x0, y + bh + 6, max(bw, 560) if not out else bw, buttons)

    return Block(total_h, draw, "out" if out else "in")


def _inline_rows(markup) -> list[list[dict]]:
    if not markup or "inline_keyboard" not in markup:
        return []
    return markup["inline_keyboard"]


def draw_inline(c: Canvas, x0, y, width, rows) -> None:
    for row in rows:
        n = len(row)
        bw = (width - BTN_GAP * (n - 1)) / n
        for i, b in enumerate(row):
            bx = x0 + i * (bw + BTN_GAP)
            c.rect(bx, y, bx + bw, y + BTN_H, (70, 78, 58, 120), r=22)
            c.text(bx + bw / 2, y + BTN_H / 2 + 1, b["text"], "bold", 35, (255, 255, 255), anchor="mm")
            if "url" in b:
                ax, ay = bx + bw - 26, y + 14
                c.line([(ax - 10, ay + 10), (ax, ay)], (255, 255, 255), 2.6)
                c.line([(ax - 8, ay), (ax, ay), (ax, ay + 8)], (255, 255, 255), 2.6)
        y += BTN_H + BTN_GAP


PHOTO_W = 560


def photo_block(e, tail: bool) -> Block:
    paras = parse_rich(e.text)
    cap_w = PHOTO_W - 2 * PAD_X
    lines = wrap(paras, cap_w, 37)
    tw = _time_w(e.time, False)
    extra_line = (lines[-1].width if lines else 0) + tw + 20 > cap_w
    photo_h = PHOTO_W  # square product photos
    cap_h = 18 + len(lines) * 51 + (32 if extra_line else 0) + 16
    bh = photo_h + cap_h
    buttons = _inline_rows(e.markup)
    total = bh + (len(buttons) * (BTN_H + BTN_GAP) + 4 if buttons else 0)
    src = Image.open(e.photo).convert("RGB").resize((PHOTO_W * S, photo_h * S), Image.LANCZOS)

    def draw(c: Canvas, y):
        x0 = 22
        shadow(c, x0, y, x0 + PHOTO_W, y + bh)
        bubble_shape(c, x0, y, x0 + PHOTO_W, y + bh, False, tail, BUBBLE_IN)
        c.paste(src, x0, y, rounded_mask(PHOTO_W * S, photo_h * S, 34 * S, (True, True, False, False)))
        ty = y + photo_h + 18 + 38
        for ln in lines:
            c.runs(x0 + PAD_X, ty, ln, 37, INK)
            ty += 51
        _draw_time(c, x0 + PHOTO_W - 24, y + bh - 16, e.time, False)
        if buttons:
            draw_inline(c, x0, y + bh + 6, PHOTO_W, buttons)

    return Block(total, draw, "in")


def contact_block(e, tail: bool) -> Block:
    phone = e.text.replace("[contact]", "").strip()
    pretty = re.sub(r"^\+380(\d{2})(\d{3})(\d{2})(\d{2})$", r"+380 \1 \2 \3 \4", phone)
    bw, bh = 560, 170

    def draw(c: Canvas, y):
        x0 = W - 22 - bw
        shadow(c, x0, y, x0 + bw, y + bh)
        bubble_shape(c, x0, y, x0 + bw, y + bh, True, tail, BUBBLE_OUT)
        c.ellipse(x0 + 28, y + 30, x0 + 128, y + 130, fill=(205, 140, 90))
        c.text(x0 + 78, y + 81, "О", "bold", 46, (255, 255, 255), anchor="mm")
        c.text(x0 + 156, y + 72, "Олена", "bold", 38, INK)
        c.text(x0 + 156, y + 120, pretty, "regular", 33, (90, 120, 85))
        _draw_time(c, x0 + bw - 24, y + bh - 16, e.time, True)

    return Block(bh, draw, "out")


def reply_text_block(e, quote_title: str, quote_text: str, tail: bool) -> Block:
    """Outgoing message that replies to another one (manager's answer in the admin chat)."""
    base = text_block(e, True, tail)
    qh = 96
    paras = parse_rich(e.text)
    lines = wrap(paras, MAX_TEXT_W, TEXT)
    tw = _time_w(e.time, True)
    last = lines[-1].width
    extra_line = last + tw + 20 > MAX_TEXT_W
    inner_w = max(max(ln.width for ln in lines), 520)
    inner_h = qh + 12 + len(lines) * LH + (34 if extra_line else 0)
    bw, bh = inner_w + 2 * PAD_X, inner_h + PAD_T + PAD_B

    def draw(c: Canvas, y):
        x0 = W - 22 - bw
        shadow(c, x0, y, x0 + bw, y + bh)
        bubble_shape(c, x0, y, x0 + bw, y + bh, True, tail, BUBBLE_OUT)
        qx, qy = x0 + PAD_X - 10, y + PAD_T - 6
        c.rect(qx, qy, x0 + bw - PAD_X + 10, qy + qh, (88, 160, 80, 40), r=12)
        c.rect(qx, qy, qx + 6, qy + qh, (88, 160, 80), r=3)
        c.text(qx + 22, qy + 40, quote_title, "bold", 31, (70, 140, 64))
        c.text(qx + 22, qy + 82, quote_text, "regular", 31, (60, 70, 60))
        ty = qy + qh + 12 + 40 + 6
        for ln in lines:
            c.runs(x0 + PAD_X, ty, ln, TEXT, INK)
            ty += LH
        _draw_time(c, x0 + bw - 24, y + bh - 16, e.time, True)

    del base
    return Block(bh, draw, "out")


def date_pill(label: str) -> Block:
    def draw(c: Canvas, y):
        w = font("medium", 30).getlength(label) / S + 44
        c.rect(W / 2 - w / 2, y, W / 2 + w / 2, y + 52, (70, 78, 58, 110), r=26)
        c.text(W / 2, y + 27, label, "medium", 30, (255, 255, 255), anchor="mm")

    return Block(52, draw, "center", gap_before=24)


# -- screen -----------------------------------------------------------------------------
def build_blocks(events, admin_view: bool = False) -> list[Block]:
    shown = [e for e in events if e.who != "tap"]
    blocks = [date_pill("1 грудня")]
    for i, e in enumerate(shown):
        nxt = shown[i + 1] if i + 1 < len(shown) else None
        out = e.who in ("user", "admin")
        tail = nxt is None or (nxt.who in ("user", "admin")) != out
        prev = shown[i - 1] if i else None
        same_side = prev is not None and (prev.who in ("user", "admin")) == out
        if e.who == "admin":
            lead = next((p for p in reversed(shown[:i]) if "Нова заявка" in p.text), None)
            first = "Нова заявка з бота" if lead else ""
            b = reply_text_block(e, BOT_NAME, first + " · Олена", tail)
        elif e.who == "user" and e.text.startswith("[contact]"):
            b = contact_block(e, tail)
        elif e.photo:
            b = photo_block(e, tail)
        else:
            b = text_block(e, out, tail)
        b.gap_before = 8 if same_side else 22
        blocks.append(b)
    return blocks


def active_keyboard(events) -> dict | None:
    active = MAIN_MENU
    persistent = MAIN_MENU
    for e in events:
        if e.who == "bot" and e.markup and "keyboard" in e.markup:
            active = e.markup
            if e.markup.get("is_persistent"):
                persistent = e.markup
        elif e.who == "user" and active is not None and active.get("one_time_keyboard"):
            active = persistent
    return active


def render_screen(events, path: Path, keyboard: dict | None = "auto", subtitle: str = "бот", status_time: str | None = None,
                  admin_view: bool = False) -> Path:
    c = Canvas(W, H)
    kb_markup = active_keyboard(events) if keyboard == "auto" else keyboard
    rows = reply_keyboard(kb_markup)
    kb_h = keyboard_height(rows)
    bottom = H - kb_h - 120
    top = STATUS_H + HEADER_H
    wallpaper(c, top, bottom)

    blocks = build_blocks(events, admin_view)
    y = bottom - 26
    placed = []
    for b in reversed(blocks):
        y -= b.h
        placed.append((b, y))
        y -= b.gap_before
        if y < top - 400:
            break
    for b, by in reversed(placed):
        if by + b.h > top - 10:
            b.draw(c, by)

    last_time = status_time or next((e.time for e in reversed(events) if e.time), "14:05")
    status_bar(c, last_time)
    header(c, subtitle)
    input_bar(c, bottom, bool(rows))
    draw_keyboard(c, bottom + 120, rows)
    img = c.final()
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, optimize=True)
    return path


# -- cover ------------------------------------------------------------------------------
def phone_frame(screen: Image.Image, width: int) -> Image.Image:
    """Put a 1080x1920 screenshot into a simple phone body, return RGBA image `width` wide."""
    scale = width / (1080 + 2 * 46)
    sw, sh = round(1080 * scale), round(1920 * scale)
    bezel = round(46 * scale)
    fw, fh = sw + 2 * bezel, sh + 2 * bezel
    frame = Image.new("RGBA", (fw, fh), (0, 0, 0, 0))
    d = ImageDraw.Draw(frame)
    d.rounded_rectangle((0, 0, fw - 1, fh - 1), radius=round(150 * scale), fill=(24, 26, 24, 255))
    d.rounded_rectangle((3, 3, fw - 4, fh - 4), radius=round(146 * scale), outline=(70, 72, 68, 255), width=max(1, round(4 * scale)))
    scr = screen.resize((sw, sh), Image.LANCZOS)
    frame.paste(scr, (bezel, bezel), rounded_mask(sw, sh, round(110 * scale)))
    return frame


def drop_shadow(im: Image.Image, blur: int = 30, offset=(0, 24), alpha=70) -> Image.Image:
    pad = blur * 3
    sh = Image.new("RGBA", (im.width + 2 * pad, im.height + 2 * pad), (0, 0, 0, 0))
    mask = im.split()[-1].point(lambda v: alpha if v > 0 else 0)
    sh.paste((20, 25, 15, 255), (pad + offset[0], pad + offset[1]), mask)
    sh = sh.filter(ImageFilter.GaussianBlur(blur))
    sh.alpha_composite(im, (pad, pad))
    return sh


def _plural(n: int) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return "автотест"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return "автотести"
    return "автотестів"


def _missing(f: ImageFont.FreeTypeFont, ch: str) -> bool:
    m, nd = f.getmask(ch), f.getmask("\ue000")
    return ch != " " and m.size == nd.size and bytes(m) == bytes(nd)


def serif_runs(text: str, style: str, size: float) -> list[tuple[str, str]]:
    """Split text between the Cyrillic and Latin Literata subsets."""
    cyr = font(style, size)
    latin_style = style.replace("serif", "serif-latin")
    runs: list[tuple[str, str]] = []
    for ch in text:
        st = latin_style if _missing(cyr, ch) else style
        if runs and runs[-1][1] == st:
            runs[-1] = (runs[-1][0] + ch, st)
        else:
            runs.append((ch, st))
    return runs


def serif_text(c: Canvas, x, y, text, style, size, fill) -> float:
    for t, st in serif_runs(text, style, size):
        c.text(x, y, t, st, size, fill)
        x += font(st, size).getlength(t) / S
    return x


def render_cover(screens: list[Path], path: Path, tests_count: int) -> Path:
    CW, CH = 1600, 1200
    c = Canvas(CW, CH, PAPER)
    soft = (95, 100, 90)
    # brand row
    avatar(c, 90, 76, 56)
    x = serif_text(c, 162, 116, "Тиша", "serif-semibold", 36, INK)
    c.text(x + 18, 114, "чайна крамниця · демо-проєкт", "regular", 22, (120, 124, 114))
    # headline
    for i, line in enumerate(("Бот-консультант", "у Telegram для", "інтернет-магазину")):
        serif_text(c, 86, 244 + i * 78, line, "serif", 66, INK)
    c.text(90, 474, "Відповідає з каталогу магазину, підбирає товар,", "regular", 25, soft)
    c.text(90, 510, "передає заявки менеджеру.", "regular", 25, soft)
    c.text(90, 552, f"Python  ·  Claude API  ·  {tests_count} {_plural(tests_count)}", "bold", 22, CLAY)
    feats = [
        ("Відповіді з каталогу магазину", "Суми у відповіді звіряються з даними товарів", CLAY),
        ("Підбір чаю за 3 питання", "Рекомендація з фото, ціною і посиланням", LEAF),
        ("Заявка й відповідь менеджера", "Ім’я та телефон — у робочий чат, відповідь — клієнту", LEAF),
    ]
    y0 = 600
    for i, (t1, t2, col) in enumerate(feats):
        y = y0 + i * 108
        c.rect(88, y, 760, y + 92, (251, 248, 242), r=16, outline=(221, 211, 195), width=2)
        c.rect(110, y + 22, 117, y + 70, col, r=3)
        c.text(140, y + 40, t1, "bold", 25, INK)
        c.text(140, y + 74, t2, "regular", 21, soft)
    notes = [
        "Статус замовлення за номером і 4 цифрами телефону",
        "Працює й без API-ключа — в офлайн-режимі",
        "Ліміт повідомлень, логи без персональних даних",
    ]
    for i, n in enumerate(notes):
        yy = 966 + i * 42
        c.ellipse(92, yy - 12, 101, yy - 3, fill=LEAF)
        c.text(116, yy, n, "regular", 22, (60, 66, 58))
    c.text(90, 1140, "Вигаданий бренд. Скриншоти згенеровано симулятором діалогів бота в офлайн-режимі (без виклику Claude).", "regular", 18, (140, 140, 130))

    img = c.final().convert("RGBA")
    phones = [Image.open(p).convert("RGB") for p in screens[:2]]
    front = drop_shadow(phone_frame(phones[0], 400))
    back = drop_shadow(phone_frame(phones[1], 400))
    pad = 90  # drop_shadow padding (blur * 3)
    img.alpha_composite(back, (1150 - pad, 150 - pad))
    img.alpha_composite(front, (850 - pad, 330 - pad))
    out = img.convert("RGB")
    path.parent.mkdir(parents=True, exist_ok=True)
    out.save(path, quality=92)
    return path


def _no_photos(events):
    return [e for e in events if not e.photo]


# file name, scenario, optional filter. Filters stop a screen *before* the photo cards
# arrive, so the text answers stay readable; the cards have their own screen (catalog).
SCREENS = [
    ("01_faq", "faq", _no_photos),
    ("02_catalog", "catalog", None),
    ("03_quiz", "quiz", _no_photos),
    ("04_lead", "lead", None),
    ("06_order", "order", None),
    ("07_offtopic", "offtopic", _no_photos),
]


def render_all(results: dict, out_dir: Path) -> list[Path]:
    written = []
    for filename, name, flt in SCREENS:
        if name not in results:
            continue
        events, admin = results[name]
        written.append(render_screen(flt(events) if flt else events, out_dir / f"{filename}.png"))
        if name == "lead" and admin:
            written.append(render_screen(admin, out_dir / "05_manager_chat.png", keyboard=None))
    return written
