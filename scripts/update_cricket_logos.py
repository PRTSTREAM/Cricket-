import hashlib
import io
import math
import os
import re
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests
from PIL import Image, ImageDraw, ImageFilter, ImageFont

SOURCE_M3U_URL = os.getenv(
    "SOURCE_M3U_URL",
    "https://raw.githubusercontent.com/poonamchouhan54/Livesx/refs/heads/main/combined_events.m3u",
)
OUTPUT_FILE = os.getenv("OUTPUT_FILE", "cricket_live.m3u")
LOGO_DIR = "logos"

RAW_LOGO_BASE = os.getenv(
    "RAW_LOGO_BASE",
    "https://raw.githubusercontent.com/PRTSTREAM/Cricket/main/logos",
)

STREAM_REFERER = os.getenv("STREAM_REFERER", "https://tvope.com/")
STREAM_ORIGIN = os.getenv("STREAM_ORIGIN", "https://tvope.com")
MAX_WORKERS = int(os.getenv("MAX_WORKERS", "10"))
CHECK_LIVE = os.getenv("CHECK_LIVE", "true").lower() == "true"
FORCE_REGEN_LOGOS = os.getenv("FORCE_REGEN_LOGOS", "false").lower() == "true"
CLEANUP_UNUSED_LOGOS = os.getenv("CLEANUP_UNUSED_LOGOS", "true").lower() == "true"

COUNTRY_META = {
    "india": ("in", "INDIA"), "ind": ("in", "INDIA"),
    "sri lanka": ("lk", "SRI LANKA"), "srilanka": ("lk", "SRI LANKA"), "sl": ("lk", "SRI LANKA"),
    "australia": ("au", "AUSTRALIA"), "aus": ("au", "AUSTRALIA"),
    "england": ("gb", "ENGLAND"), "eng": ("gb", "ENGLAND"),
    "pakistan": ("pk", "PAKISTAN"), "pak": ("pk", "PAKISTAN"),
    "new zealand": ("nz", "NEW ZEALAND"), "nz": ("nz", "NEW ZEALAND"),
    "south africa": ("za", "SOUTH AFRICA"), "sa": ("za", "SOUTH AFRICA"),
    "bangladesh": ("bd", "BANGLADESH"), "ban": ("bd", "BANGLADESH"),
    "afghanistan": ("af", "AFGHANISTAN"), "afg": ("af", "AFGHANISTAN"),
    "zimbabwe": ("zw", "ZIMBABWE"), "zim": ("zw", "ZIMBABWE"),
    "ireland": ("ie", "IRELAND"), "ire": ("ie", "IRELAND"),
    "west indies": ("jm", "WEST INDIES"), "wi": ("jm", "WEST INDIES"),
    "nepal": ("np", "NEPAL"), "uae": ("ae", "UAE"), "oman": ("om", "OMAN"),
    "scotland": ("gb", "SCOTLAND"), "netherlands": ("nl", "NETHERLANDS"), "namibia": ("na", "NAMIBIA"),
}

# (inner_rgb, outer_rgb, border_rgba, accent_rgb)
GRADIENT_PALETTES = [
    ((22, 118, 196), (9, 26, 56), (145, 224, 255, 235), (255, 212, 54)),
    ((186, 48, 92), (42, 11, 32), (255, 168, 196, 235), (255, 226, 102)),
    ((16, 156, 128), (7, 38, 44), (132, 255, 222, 235), (255, 214, 72)),
    ((124, 58, 214), (24, 12, 54), (206, 168, 255, 235), (255, 206, 48)),
    ((224, 102, 28), (52, 18, 9), (255, 198, 126, 235), (255, 236, 118)),
    ((32, 148, 212), (12, 42, 66), (156, 234, 255, 235), (255, 196, 58)),
    ((154, 34, 138), (36, 10, 46), (255, 158, 238, 235), (126, 245, 214)),
    ((58, 158, 68), (14, 42, 24), (174, 255, 178, 235), (255, 218, 64)),
    ((208, 42, 56), (48, 10, 18), (255, 164, 172, 235), (255, 224, 92)),
    ((66, 92, 214), (15, 20, 56), (172, 192, 255, 235), (255, 202, 66)),
    ((198, 142, 26), (44, 29, 8), (255, 224, 128, 235), (120, 232, 255)),
    ((18, 132, 178), (10, 32, 48), (140, 235, 255, 235), (255, 182, 72)),
]

FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
]

LOGO_RE = re.compile(
    r"""tvg-logo=["']([^"']*cricket\.(?:jpg|jpeg|png|webp|pjg)(?:\?[^"']*)?)["']""",
    re.IGNORECASE,
)


def write_empty_m3u() -> None:
    with open(OUTPUT_FILE, "w", encoding="utf-8", newline="\n") as f:
        f.write("#EXTM3U\n")


def fetch_source_m3u(url: str, retries: int = 4) -> str:
    headers = {
        "User-Agent": "Mozilla/5.0 (Android 14; Mobile; rv:120.0) Gecko/120.0 Firefox/120.0",
        "Cache-Control": "no-cache",
    }
    last_err = None
    for attempt in range(retries):
        try:
            resp = requests.get(url, headers=headers, timeout=30)
            if resp.status_code in (429, 500, 502, 503, 504):
                raise requests.HTTPError(f"{resp.status_code} Server Error", response=resp)
            resp.raise_for_status()
            return resp.text
        except Exception as e:
            last_err = e
            if attempt < retries - 1:
                time.sleep(3 * (2 ** attempt))
    raise RuntimeError(f"Source fetch failed after {retries} tries: {last_err}")


def normalize_m3u_lines(m3u_text: str) -> list[str]:
    text = re.sub(r"\s+(#EXTINF:)", r"\n\1", m3u_text)
    text = re.sub(r'("[^\n]*?)\s+(https?://\S+)', r"\1\n\2", text)
    text = re.sub(r"(,[^\r\n]+?)\s+(https?://\S+)", r"\1\n\2", text)
    return text.splitlines()


def strip_stream_suffix(title: str) -> str:
    cleaned = re.sub(r"\s*[\(\[]?\bs-\d+\b[\)\]]?\s*$", "", title, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", cleaned).strip()


def extract_teams(title: str):
    cleaned = re.sub(r"\[[^\]]*\]|\([^\)]*\)", " ", title)
    cleaned = re.sub(
        r"\b(live|hd|fhd|4k|t20|odi|test|match|stream|cricket|women|w|s-\d+)\b",
        " ",
        cleaned,
        flags=re.I,
    )
    m = re.search(
        r"([a-zA-Z .'-]{2,25}?)\s+(?:vs?\.?|v|@|-|–|—)\s+([a-zA-Z .'-]{2,25})(?:\s|$|:|\|)",
        cleaned,
        flags=re.I,
    )
    if not m:
        return None
    t1 = re.sub(r"\s+", " ", m.group(1)).strip().lower()
    t2 = re.sub(r"\s+", " ", m.group(2)).strip().lower()
    return t1, t2


def resolve_team(team: str):
    if team in COUNTRY_META:
        return COUNTRY_META[team]
    parts = team.split()
    for size in (2, 1):
        if len(parts) >= size:
            key = " ".join(parts[-size:])
            if key in COUNTRY_META:
                return COUNTRY_META[key]
    return None


def make_unique_logo_filename(full_title: str, prefix: str = "match") -> str:
    norm = re.sub(r"\s+", " ", full_title).strip().lower()
    digest = hashlib.sha1(norm.encode("utf-8")).hexdigest()[:12]
    slug = re.sub(r"[^a-z0-9]+", "-", norm).strip("-")[:48] or "cricket"
    return f"{prefix}-{slug}-{digest}.png"


def load_bold_font(size: int) -> ImageFont.ImageFont:
    for path in FONT_CANDIDATES:
        if os.path.exists(path):
            return ImageFont.truetype(path, size=size)
    return ImageFont.load_default()


def pick_gradient_palette(seed_key: str):
    digest = hashlib.sha1(seed_key.encode("utf-8")).digest()
    idx = int.from_bytes(digest[:4], "big") % len(GRADIENT_PALETTES)
    return GRADIENT_PALETTES[idx], digest


def make_radial_bg(size: int, seed_key: str = "default"):
    palette, digest = pick_gradient_palette(seed_key)
    c_inner, c_outer, border_rgba, accent_rgb = palette

    shift_x = ((digest[4] / 255.0) - 0.5) * 0.18
    shift_y = ((digest[5] / 255.0) - 0.5) * 0.14
    cx, cy = size * (0.5 + shift_x), size * (0.36 + shift_y)
    max_r = math.hypot(size * 0.72, size * 0.72)

    scale = 2
    w = h = size // scale
    img = Image.new("RGBA", (w, h), (*c_outer, 255))
    px = img.load()
    scx, scy, smax = cx / scale, cy / scale, max_r / scale

    for y in range(h):
        dy = y - scy
        for x in range(w):
            t = min(1.0, math.hypot(x - scx, dy) / smax)
            t = t * t * (3 - 2 * t)
            px[x, y] = (
                int(c_inner[0] + (c_outer[0] - c_inner[0]) * t),
                int(c_inner[1] + (c_outer[1] - c_inner[1]) * t),
                int(c_inner[2] + (c_outer[2] - c_inner[2]) * t),
                255,
            )

    bg = img.resize((size, size), Image.Resampling.BICUBIC).filter(ImageFilter.GaussianBlur(radius=6))

    sheen = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    sd = ImageDraw.Draw(sheen)
    sd.polygon(
        [(0, 0), (int(size * 0.55), 0), (int(size * 0.18), size), (0, size)],
        fill=(255, 255, 255, 22),
    )
    sheen = sheen.filter(ImageFilter.GaussianBlur(radius=28))
    bg = Image.alpha_composite(bg, sheen)
    return bg, border_rgba, accent_rgb


def fetch_flag(iso: str) -> Image.Image:
    url = f"https://flagcdn.com/w640/{iso}.png"
    r = requests.get(url, timeout=20)
    r.raise_for_status()
    img = Image.open(io.BytesIO(r.content)).convert("RGBA")
    if img.width < 50 or img.height < 30:
        raise RuntimeError(f"Invalid flag image for {iso}")
    return img


def make_rounded_flag_with_shadow(flag: Image.Image, box_w: int, box_h: int) -> Image.Image:
    radius = max(18, int(min(box_w, box_h) * 0.14))
    border_w = max(5, int(box_w * 0.022))

    resized = flag.resize((box_w, box_h), Image.Resampling.LANCZOS)
    mask = Image.new("L", (box_w, box_h), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, box_w, box_h), radius=radius, fill=255)

    flag_card = Image.new("RGBA", (box_w, box_h), (0, 0, 0, 0))
    flag_card.paste(resized, (0, 0), mask)

    border = Image.new("RGBA", (box_w, box_h), (0, 0, 0, 0))
    ImageDraw.Draw(border).rounded_rectangle(
        (border_w // 2, border_w // 2, box_w - border_w // 2, box_h - border_w // 2),
        radius=radius,
        outline=(245, 248, 255, 255),
        width=border_w,
    )
    flag_card = Image.alpha_composite(flag_card, border)

    pad = 24
    out = Image.new("RGBA", (box_w + pad * 2, box_h + pad * 2), (0, 0, 0, 0))
    shadow = Image.new("RGBA", (box_w, box_h), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle((0, 6, box_w, box_h + 6), radius=radius, fill=(5, 10, 20, 150))
    shadow = shadow.filter(ImageFilter.GaussianBlur(radius=10))
    out.paste(shadow, (pad, pad), shadow)
    out.paste(flag_card, (pad, pad), flag_card)
    return out


def fit_text_width(draw: ImageDraw.ImageDraw, text: str, max_w: int, start_size: int, min_size: int = 22):
    size = start_size
    while size >= min_size:
        font = load_bold_font(size)
        bbox = draw.textbbox((0, 0), text, font=font)
        if (bbox[2] - bbox[0]) <= max_w:
            return font, bbox
        size -= 2
    font = load_bold_font(min_size)
    return font, draw.textbbox((0, 0), text, font=font)


def _draw_bat_and_ball_sticker(size: int) -> Image.Image:
    layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)

    cx, cy = int(size * 0.48), int(size * 0.47)

    bat_layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    bd = ImageDraw.Draw(bat_layer)

    handle_w = int(size * 0.068)
    handle_h = int(size * 0.21)
    blade_w = int(size * 0.175)
    blade_h = int(size * 0.34)

    hx0 = cx - handle_w // 2
    hy0 = cy - int(size * 0.33)
    bd.rounded_rectangle(
        (hx0, hy0, hx0 + handle_w, hy0 + handle_h),
        radius=14,
        fill=(176, 142, 104, 255),
        outline=(36, 28, 22, 255),
        width=6,
    )

    for gy in range(hy0 + 18, hy0 + handle_h - 14, 22):
        bd.line((hx0 + 4, gy, hx0 + handle_w - 4, gy + 6), fill=(112, 86, 60, 255), width=5)

    bx0 = cx - blade_w // 2
    by0 = hy0 + handle_h - 12
    bd.polygon(
        [
            (hx0 - 8, by0 + 14),
            (bx0, by0 + 42),
            (bx0, by0 + blade_h - 26),
            (bx0 + 24, by0 + blade_h),
            (bx0 + blade_w - 24, by0 + blade_h),
            (bx0 + blade_w, by0 + blade_h - 26),
            (bx0 + blade_w, by0 + 42),
            (hx0 + handle_w + 8, by0 + 14),
        ],
        fill=(222, 184, 132, 255),
        outline=(36, 28, 22, 255),
    )
    bd.line((cx, by0 + 10, cx, by0 + blade_h - 14), fill=(184, 140, 88, 255), width=6)

    bat_rot = bat_layer.rotate(-36, resample=Image.Resampling.BICUBIC, center=(cx, cy))

    alpha = bat_rot.split()[-1]
    sticker_w = max(12, int(size * 0.022))
    dilated = alpha.filter(ImageFilter.MaxFilter(sticker_w * 2 + 1))
    sticker = Image.new("RGBA", (size, size), (248, 250, 255, 255))
    sticker.putalpha(dilated)

    layer = Image.alpha_composite(layer, sticker)
    layer = Image.alpha_composite(layer, bat_rot)

    br = int(size * 0.125)
    bcx = int(size * 0.65)
    bcy = int(size * 0.66)

    d.ellipse((bcx - br - 14, bcy - br - 14, bcx + br + 14, bcy + br + 14), fill=(248, 250, 255, 255))
    d.ellipse((bcx - br, bcy - br, bcx + br, bcy + br), fill=(204, 34, 50, 255), outline=(28, 20, 24, 255), width=6)
    d.ellipse((bcx - br + 22, bcy - br + 18, bcx - 4, bcy - 10), fill=(255, 175, 175, 140))
    d.arc((bcx - br + 10, bcy - br + 6, bcx + br - 10, bcy + br - 6), start=28, end=148, fill=(255, 235, 235, 240), width=5)
    d.arc((bcx - br + 16, bcy - br + 14, bcx + br - 4, bcy + br - 2), start=28, end=148, fill=(255, 210, 210, 190), width=3)

    return layer


def draw_cricket_badge(
    draw: ImageDraw.ImageDraw,
    canvas: Image.Image,
    cx: int,
    cy: int,
    size: int,
    accent_rgb=(255, 206, 26),
    scale: float = 1.0,
    with_pill: bool = True,
):
    r = int(size * 0.185 * scale)
    ring_pad = max(10, int(12 * scale))

    glow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse((cx - r - 34, cy - r - 34, cx + r + 34, cy + r + 34), fill=(*accent_rgb, 65))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=24))
    canvas.paste(glow, (0, 0), glow)

    draw.ellipse(
        (cx - r - ring_pad, cy - r - ring_pad, cx + r + ring_pad, cy + r + ring_pad),
        fill=(250, 252, 255, 255),
    )
    draw.ellipse(
        (cx - r, cy - r, cx + r, cy + r),
        fill=(214, 34, 52, 255),
        outline=accent_rgb,
        width=max(8, int(10 * scale)),
    )

    sticker = _draw_bat_and_ball_sticker(int(size * 0.66 * scale))
    sx = cx - sticker.width // 2
    sy = cy - sticker.height // 2 + int(size * 0.012 * scale)
    canvas.paste(sticker, (sx, sy), sticker)

    if not with_pill:
        return

    pill_w = int(size * 0.56 * scale)
    pill_h = int(size * 0.105 * scale)
    px0 = cx - pill_w // 2
    py0 = cy + r + int(size * 0.045 * scale)
    draw.rounded_rectangle(
        (px0, py0, px0 + pill_w, py0 + pill_h),
        radius=pill_h // 2,
        fill=(12, 14, 20, 245),
        outline=accent_rgb,
        width=max(4, int(5 * scale)),
    )

    live_w = int(pill_w * 0.31)
    live_pad = max(10, int(12 * scale))
    lx0, ly0 = px0 + live_pad, py0 + live_pad
    lx1, ly1 = px0 + live_w, py0 + pill_h - live_pad
    draw.rounded_rectangle((lx0, ly0, lx1, ly1), radius=(ly1 - ly0) // 2, fill=(216, 34, 48, 255))

    dot_r = max(6, int((ly1 - ly0) * 0.21))
    dot_cx = lx0 + int((lx1 - lx0) * 0.22)
    dot_cy = (ly0 + ly1) // 2
    draw.ellipse((dot_cx - dot_r, dot_cy - dot_r, dot_cx + dot_r, dot_cy + dot_r), fill=(255, 255, 255, 255))

    live_font = load_bold_font(int((ly1 - ly0) * 0.58))
    lb = draw.textbbox((0, 0), "LIVE", font=live_font)
    draw.text(
        (dot_cx + dot_r + 12, (ly0 + ly1 - (lb[3] - lb[1])) / 2 - 2),
        "LIVE",
        fill=(255, 255, 255, 255),
        font=live_font,
    )

    cricket_font = load_bold_font(int(pill_h * 0.46))
    cb = draw.textbbox((0, 0), "CRICKET", font=cricket_font)
    rem_cx = (lx1 + (px0 + pill_w)) / 2
    draw.text(
        (rem_cx - (cb[2] - cb[0]) / 2, py0 + (pill_h - (cb[3] - cb[1])) / 2 - 2),
        "CRICKET",
        fill=accent_rgb,
        font=cricket_font,
    )


def _split_vs_lines(title: str, max_single_line_chars: int = 20) -> list[tuple[str, str | None, str]]:
    clean = re.sub(r"\s+", " ", title).strip().upper()
    m = re.match(r"^(.+?)\s+(?:VS\.?|V|-|–|—|@)\s+(.+)$", clean)
    if not m:
        return [(clean, None, "")]
    left, right = m.group(1).strip(), m.group(2).strip()
    if len(f"{left} VS {right}") <= max_single_line_chars:
        return [(left, "VS", right)]
    return [(left, None, ""), ("VS", None, right)]


def build_fallback_title_card(title: str, out_file: str, size: int = 1024):
    canvas, border_rgba, accent_rgb = make_radial_bg(size, seed_key=title)
    draw = ImageDraw.Draw(canvas)

    pad = int(size * 0.04)
    draw.rounded_rectangle(
        (pad, pad, size - pad, size - pad),
        radius=52,
        outline=border_rgba,
        width=6,
    )

    draw_cricket_badge(draw, canvas, size // 2, int(size * 0.30), size, accent_rgb=accent_rgb, scale=1.22, with_pill=True)

    lines = _split_vs_lines(title, max_single_line_chars=20)
    max_w = int(size * 0.90)

    if len(lines) == 1:
        left, vs_tok, right = lines[0]
        base_y = int(size * 0.85)
        if vs_tok:
            gap = int(size * 0.022)
            font, _ = fit_text_width(draw, f"{left}  {vs_tok}  {right}", max_w, start_size=70, min_size=38)
            b_l = draw.textbbox((0, 0), left, font=font)
            b_v = draw.textbbox((0, 0), vs_tok, font=font)
            b_r = draw.textbbox((0, 0), right, font=font)
            w_l, w_v, w_r = b_l[2] - b_l[0], b_v[2] - b_v[0], b_r[2] - b_r[0]
            x = (size - (w_l + gap + w_v + gap + w_r)) // 2
            y = base_y - (b_l[3] - b_l[1]) // 2

            draw.text((x + 4, y + 5), left, fill=(8, 16, 32, 210), font=font)
            draw.text((x, y), left, fill=(250, 252, 255, 255), font=font)

            vx = x + w_l + gap
            draw.text((vx + 3, y + 4), vs_tok, fill=(8, 16, 32, 210), font=font)
            draw.text((vx, y), vs_tok, fill=accent_rgb, font=font)

            rx = vx + w_v + gap
            draw.text((rx + 4, y + 5), right, fill=(8, 16, 32, 210), font=font)
            draw.text((rx, y), right, fill=(250, 252, 255, 255), font=font)
        else:
            font, bbox = fit_text_width(draw, left, max_w, start_size=78, min_size=40)
            x = (size - (bbox[2] - bbox[0])) // 2
            y = base_y - (bbox[3] - bbox[1]) // 2
            draw.text((x + 4, y + 5), left, fill=(8, 16, 32, 210), font=font)
            draw.text((x, y), left, fill=(250, 252, 255, 255), font=font)
    else:
        top_txt = lines[0][0]
        bot_txt = lines[1][2]
        font_top, b_top = fit_text_width(draw, top_txt, max_w, start_size=84, min_size=44)
        font_bot, b_bot = fit_text_width(draw, bot_txt, max_w, start_size=78, min_size=42)

        y1 = int(size * 0.75)
        y2 = int(size * 0.86)

        x1 = (size - (b_top[2] - b_top[0])) // 2
        draw.text((x1 + 4, y1 + 5), top_txt, fill=(8, 16, 32, 210), font=font_top)
        draw.text((x1, y1), top_txt, fill=(250, 252, 255, 255), font=font_top)

        if bot_txt.startswith("VS "):
            vs_part = "VS "
            team_part = bot_txt[3:]
            b_vs = draw.textbbox((0, 0), vs_part, font=font_bot)
            b_tm = draw.textbbox((0, 0), team_part, font=font_bot)
            total_w = (b_vs[2] - b_vs[0]) + (b_tm[2] - b_tm[0])
            x2 = (size - total_w) // 2
            draw.text((x2 + 3, y2 + 4), "VS", fill=(8, 16, 32, 210), font=font_bot)
            draw.text((x2, y2), "VS", fill=accent_rgb, font=font_bot)
            tx = x2 + (b_vs[2] - b_vs[0])
            draw.text((tx + 4, y2 + 5), team_part, fill=(8, 16, 32, 210), font=font_bot)
            draw.text((tx, y2), team_part, fill=(250, 252, 255, 255), font=font_bot)
        else:
            x2 = (size - (b_bot[2] - b_bot[0])) // 2
            draw.text((x2 + 4, y2 + 5), bot_txt, fill=(8, 16, 32, 210), font=font_bot)
            draw.text((x2, y2), bot_txt, fill=(250, 252, 255, 255), font=font_bot)

    os.makedirs(os.path.dirname(out_file), exist_ok=True)
    canvas.save(out_file)


def build_vs_poster_square(iso1: str, label1: str, iso2: str, label2: str, out_file: str, size: int = 1024):
    seed_key = f"{iso1}:{label1} vs {iso2}:{label2}"
    canvas, border_rgba, accent_rgb = make_radial_bg(size, seed_key=seed_key)
    draw = ImageDraw.Draw(canvas)

    pad = int(size * 0.04)
    draw.rounded_rectangle(
        (pad, pad, size - pad, size - pad),
        radius=52,
        outline=border_rgba,
        width=6,
    )

    draw_cricket_badge(draw, canvas, size // 2, int(size * 0.21), size, accent_rgb=accent_rgb, scale=0.95, with_pill=False)

    f1 = fetch_flag(iso1)
    f2 = fetch_flag(iso2)

    vs_font = load_bold_font(int(size * 0.068))
    vs_bbox = draw.textbbox((0, 0), "VS", font=vs_font)
    vs_w, vs_h = vs_bbox[2] - vs_bbox[0], vs_bbox[3] - vs_bbox[1]

    gap_vs = int(size * 0.032)
    side_margin = int(size * 0.05)
    flag_w = (size - side_margin * 2 - vs_w - gap_vs * 2) // 2
    flag_h = int(flag_w * 0.64)
    flag_y = int(size * 0.43)

    card1 = make_rounded_flag_with_shadow(f1, flag_w, flag_h)
    card2 = make_rounded_flag_with_shadow(f2, flag_w, flag_h)

    x1 = side_margin
    x2 = side_margin + flag_w + gap_vs * 2 + vs_w
    canvas.paste(card1, (x1 - 24, flag_y - 24), card1)
    canvas.paste(card2, (x2 - 24, flag_y - 24), card2)

    vs_x = side_margin + flag_w + gap_vs
    vs_y = flag_y + (flag_h - vs_h) // 2
    draw.text((vs_x + 2, vs_y + 3), "VS", fill=(10, 18, 36, 180), font=vs_font)
    draw.text((vs_x, vs_y), "VS", fill=accent_rgb, font=vs_font)

    label_y = flag_y + flag_h + int(size * 0.055)
    max_label_w = int(flag_w * 1.15)

    font1, bbox1 = fit_text_width(draw, label1, max_label_w, int(size * 0.056))
    lx1 = max(16, (x1 + flag_w // 2) - (bbox1[2] - bbox1[0]) // 2)
    draw.text((lx1 + 2, label_y + 3), label1, fill=(8, 16, 32, 180), font=font1)
    draw.text((lx1, label_y), label1, fill=(248, 250, 255, 255), font=font1)

    font2, bbox2 = fit_text_width(draw, label2, max_label_w, int(size * 0.056))
    lx2 = min(size - (bbox2[2] - bbox2[0]) - 16, (x2 + flag_w // 2) - (bbox2[2] - bbox2[0]) // 2)
    draw.text((lx2 + 2, label_y + 3), label2, fill=(8, 16, 32, 180), font=font2)
    draw.text((lx2, label_y), label2, fill=(248, 250, 255, 255), font=font2)

    os.makedirs(os.path.dirname(out_file), exist_ok=True)
    canvas.save(out_file)


def _resolve_url(base_url: str, ref: str) -> str:
    return urllib.parse.urljoin(base_url, ref.strip())


def _fetch_text(url: str, headers: dict[str, str], timeout: int = 12):
    r = requests.get(url, headers=headers, timeout=timeout, allow_redirects=True)
    r.raise_for_status()
    return r.text, r.url


def _probe_m3u8_once(stream_url: str, headers: dict[str, str]) -> bool:
    text, final_url = _fetch_text(stream_url, headers=headers, timeout=12)
    low = text.lstrip().lower()
    if low.startswith("<!doctype") or low.startswith("<html") or low.startswith("{"):
        return False
    if "#extm3u" not in low:
        return False

    if "#ext-x-stream-inf" in low:
        variant_url = None
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        for i, ln in enumerate(lines):
            if ln.startswith("#EXT-X-STREAM-INF") and i + 1 < len(lines):
                variant_url = _resolve_url(final_url, lines[i + 1])
                break
        if not variant_url:
            return False
        text, final_url = _fetch_text(variant_url, headers=headers, timeout=12)
        low = text.lstrip().lower()
        if "#extm3u" not in low:
            return False

    segment_url = None
    for ln in text.splitlines():
        s = ln.strip()
        if not s or s.startswith("#"):
            continue
        segment_url = _resolve_url(final_url, s)
        break

    if not segment_url:
        return False

    seg_headers = dict(headers)
    seg_headers["Range"] = "bytes=0-1024"
    seg_resp = requests.get(segment_url, headers=seg_headers, timeout=12, allow_redirects=True)
    return seg_resp.status_code in (200, 206) and len(seg_resp.content) > 0


def check_url_live(stream_url: str) -> bool:
    headers = {
        "User-Agent": "Mozilla/5.0 (Android 14; Mobile; rv:120.0) Gecko/120.0 Firefox/120.0",
        "Referer": STREAM_REFERER,
        "Origin": STREAM_ORIGIN,
        "Accept": "*/*",
    }
    try:
        if not _probe_m3u8_once(stream_url, headers):
            return False
        return _probe_m3u8_once(stream_url, headers)
    except Exception:
        return False


def parse_cricket_entries(m3u_text: str):
    lines = normalize_m3u_lines(m3u_text)
    entries = []
    i = 0
    if lines and lines[0].strip().startswith("#EXTM3U"):
        i = 1

    while i < len(lines):
        line = lines[i].strip()
        if line.startswith("#EXTINF"):
            extinf = line
            urls = []
            j = i + 1
            while j < len(lines) and not lines[j].strip().startswith("#EXTINF"):
                candidate = lines[j].strip()
                if candidate and not candidate.startswith("#"):
                    urls.append(candidate)
                j += 1

            if LOGO_RE.search(extinf) and urls:
                meta_part, raw_title = (extinf.split(",", 1) + [""])[:2]
                raw_title = raw_title.strip()
                clean_title = strip_stream_suffix(raw_title)
                entries.append({
                    "meta": meta_part,
                    "raw_title": raw_title,
                    "clean_title": clean_title or raw_title,
                    "url": urls[0],
                })
            i = j
        else:
            i += 1
    return entries


def cleanup_unused_logos(used_filenames: set[str]) -> None:
    if not os.path.isdir(LOGO_DIR):
        return
    removed = 0
    for name in os.listdir(LOGO_DIR):
        path = os.path.join(LOGO_DIR, name)
        if os.path.isfile(path) and name not in used_filenames:
            try:
                os.remove(path)
                removed += 1
            except Exception as e:
                print(f"Failed to remove unused logo {path}: {e}")
    if removed:
        print(f"Removed {removed} unused logos from {LOGO_DIR}/")


def main() -> None:
    try:
        raw_m3u = fetch_source_m3u(SOURCE_M3U_URL)
        entries = parse_cricket_entries(raw_m3u)
    except Exception as e:
        print(f"{e} -> keeping existing {OUTPUT_FILE}")
        return

    print(f"Cricket entries found: {len(entries)}")
    if not entries:
        write_empty_m3u()
        if CLEANUP_UNUSED_LOGOS:
            cleanup_unused_logos(set())
        print(f"No cricket channels in source -> emptied {OUTPUT_FILE}")
        return

    if CHECK_LIVE:
        live_map = {}
        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
            futures = {executor.submit(check_url_live, item["url"]): idx for idx, item in enumerate(entries)}
            for future in as_completed(futures):
                idx = futures[future]
                try:
                    live_map[idx] = future.result()
                except Exception:
                    live_map[idx] = False
    else:
        live_map = {idx: True for idx in range(len(entries))}

    live_entries = [item for idx, item in enumerate(entries) if live_map.get(idx, False)]
    print(f"LIVE cricket entries: {len(live_entries)}")

    if not live_entries:
        print(f"Cricket channels exist in source, but 0 LIVE -> keeping existing {OUTPUT_FILE}")
        return

    used_logos: set[str] = set()
    out_lines = ["#EXTM3U"]
    for item in live_entries:
        full_title = item["raw_title"] or item["clean_title"]
        title_for_logo = item["clean_title"] or full_title
        teams = extract_teams(title_for_logo)
        meta1 = resolve_team(teams[0]) if teams else None
        meta2 = resolve_team(teams[1]) if teams else None

        built_vs = False
        if meta1 and meta2:
            iso1, label1 = meta1
            iso2, label2 = meta2
            filename = make_unique_logo_filename(full_title, prefix="vs")
            out_path = os.path.join(LOGO_DIR, filename)
            if FORCE_REGEN_LOGOS or not os.path.exists(out_path):
                try:
                    build_vs_poster_square(iso1, label1, iso2, label2, out_path, size=1024)
                    built_vs = True
                except Exception as e:
                    print(f"Flag VS failed for {full_title}: {e}")
            else:
                built_vs = True

        if not built_vs:
            filename = make_unique_logo_filename(full_title, prefix="fallback")
            out_path = os.path.join(LOGO_DIR, filename)
            if FORCE_REGEN_LOGOS or not os.path.exists(out_path):
                build_fallback_title_card(title_for_logo, out_path, size=1024)

        used_logos.add(filename)
        if os.path.exists(out_path):
            print(f"LOGO READY: {out_path} ({os.path.getsize(out_path)} bytes)")

        new_url = f"{RAW_LOGO_BASE}/{urllib.parse.quote(filename)}"
        updated_meta = LOGO_RE.sub(f'tvg-logo="{new_url}"', item["meta"])
        out_lines.append(f"{updated_meta},{item['raw_title']}")
        out_lines.append(item["url"])

    if CLEANUP_UNUSED_LOGOS:
        cleanup_unused_logos(used_logos)

    with open(OUTPUT_FILE, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(out_lines) + "\n")
    print(f"Rewrote {OUTPUT_FILE} with {len(live_entries)} LIVE cricket channels.")


if __name__ == "__main__":
    main()
