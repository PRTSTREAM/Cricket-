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

# Split-stadium themes: (left_glow, left_dark, right_glow, right_dark, vs_gold, vs_blue, border_rgba)
STADIUM_THEMES = [
    ((245, 132, 34), (42, 18, 7), (28, 132, 225), (8, 24, 48), (255, 204, 68), (118, 208, 255), (255, 210, 110, 210)),
    ((229, 9, 20), (46, 8, 14), (14, 165, 233), (8, 26, 46), (255, 220, 72), (125, 228, 255), (255, 180, 120, 210)),
    ((234, 179, 8), (44, 30, 6), (124, 58, 237), (22, 10, 48), (255, 230, 96), (192, 152, 255), (255, 224, 130, 210)),
    ((16, 185, 129), (8, 36, 30), (239, 68, 68), (44, 10, 16), (255, 214, 72), (134, 255, 220), (165, 245, 220, 210)),
    ((249, 115, 22), (45, 16, 8), (59, 130, 246), (10, 20, 52), (255, 218, 84), (147, 197, 253), (255, 204, 128, 210)),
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
        r"([a-zA-Z0-9 .&'/-]{2,32}?)\s+(?:vs?\.?|v|@|-|–|—)\s+([a-zA-Z0-9 .&'/-]{2,32})(?:\s|$|:|\|)",
        cleaned,
        flags=re.I,
    )
    if not m:
        return None
    t1 = re.sub(r"\s+", " ", m.group(1)).strip().lower()
    t2 = re.sub(r"\s+", " ", m.group(2)).strip().lower()
    if not t1 or not t2:
        return None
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
    return bg, border_rgba, accent_rgb


def make_split_stadium_bg(size: int, seed_key: str = "stadium"):
    """Random/seeded split-stadium background inspired by the reference VS image."""
    digest = hashlib.sha1(seed_key.encode("utf-8")).digest()
    theme = STADIUM_THEMES[int.from_bytes(digest[:4], "big") % len(STADIUM_THEMES)]
    left_glow, left_dark, right_glow, right_dark, vs_gold, vs_blue, border_rgba = theme

    # Optionally swap left/right sides deterministically for variety
    if digest[4] % 2 == 1:
        left_glow, right_glow = right_glow, left_glow
        left_dark, right_dark = right_dark, left_dark

    mid_x = size // 2
    bg = Image.new("RGBA", (size, size), (10, 14, 22, 255))

    # Left & right vertical gradients
    left_col = Image.new("RGBA", (mid_x, size))
    right_col = Image.new("RGBA", (size - mid_x, size))
    ld = ImageDraw.Draw(left_col)
    rd = ImageDraw.Draw(right_col)
    for y in range(size):
        t = y / max(1, size - 1)
        lc = tuple(int(left_glow[i] * (1 - t) + left_dark[i] * t) for i in range(3)) + (255,)
        rc = tuple(int(right_glow[i] * (1 - t) + right_dark[i] * t) for i in range(3)) + (255,)
        ld.line((0, y, mid_x, y), fill=lc)
        rd.line((0, y, size - mid_x, y), fill=rc)

    bg.paste(left_col, (0, 0))
    bg.paste(right_col, (mid_x, 0))

    # Stadium bowl perspective lines + floodlight towers
    stadium = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    sd = ImageDraw.Draw(stadium)

    # Tiered stands arcs
    for r_idx in range(5):
        inset = 30 + r_idx * 34
        alpha = 42 - r_idx * 6
        sd.arc(
            (-size * 0.18 + inset, size * 0.12 + inset, size * 1.18 - inset, size * 1.15 - inset),
            start=195,
            end=345,
            fill=(255, 255, 255, max(12, alpha)),
            width=4,
        )

    # Pitch / turf lines at bottom
    horizon_y = int(size * 0.66)
    for k in range(-6, 7):
        top_x = mid_x + k * 26
        bot_x = mid_x + k * 125
        sd.line((top_x, horizon_y, bot_x, size), fill=(255, 245, 220, 28), width=2)

    # Floodlight grids on both sides
    tower_positions = [
        (int(size * 0.14), int(size * 0.24), -18),
        (int(size * 0.30), int(size * 0.16), -10),
        (int(size * 0.70), int(size * 0.16), 10),
        (int(size * 0.86), int(size * 0.24), 18),
    ]
    for tx, ty, angle in tower_positions:
        panel = Image.new("RGBA", (170, 86), (0, 0, 0, 0))
        pd = ImageDraw.Draw(panel)
        pd.rounded_rectangle((4, 4, 166, 82), radius=10, fill=(20, 24, 34, 210), outline=(255, 255, 255, 90), width=2)
        for gy in range(14, 74, 16):
            for gx in range(14, 158, 18):
                pd.rectangle((gx, gy, gx + 11, gy + 10), fill=(255, 250, 232, 235))
        rot = panel.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True)
        stadium.paste(rot, (tx - rot.width // 2, ty - rot.height // 2), rot)

        # Light beam cone
        beam = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        bd = ImageDraw.Draw(beam)
        glow_col = left_glow if tx < mid_x else right_glow
        bd.polygon(
            [(tx, ty + 24), (tx - 160, size), (tx + 160, size)],
            fill=(*glow_col, 34),
        )
        beam = beam.filter(ImageFilter.GaussianBlur(radius=36))
        stadium = Image.alpha_composite(stadium, beam)

    # Center vertical split seam & glow
    seam = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    smd = ImageDraw.Draw(seam)
    smd.line((mid_x, 0, mid_x, size), fill=(255, 255, 255, 70), width=4)
    smd.ellipse((mid_x - 190, size // 2 - 190, mid_x + 190, size // 2 + 190), fill=(255, 245, 220, 48))
    seam = seam.filter(ImageFilter.GaussianBlur(radius=18))

    # Dark vignette for crisp readable typography
    vignette = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    vd = ImageDraw.Draw(vignette)
    vd.rectangle((0, 0, size, size), fill=(6, 10, 18, 95))
    vd.rectangle((0, int(size * 0.56), size, size), fill=(5, 8, 15, 130))

    bg = Image.alpha_composite(bg, stadium)
    bg = Image.alpha_composite(bg, seam)
    bg = Image.alpha_composite(bg, vignette)
    return bg, border_rgba, vs_gold, vs_blue


def draw_center_vs_shield(canvas: Image.Image, cx: int, cy: int, radius: int, gold_rgb, blue_rgb):
    layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)

    pts = [
        (cx, cy - radius),
        (cx + int(radius * 0.92), cy - int(radius * 0.55)),
        (cx + int(radius * 0.78), cy + int(radius * 0.35)),
        (cx, cy + int(radius * 1.05)),
        (cx - int(radius * 0.78), cy + int(radius * 0.35)),
        (cx - int(radius * 0.92), cy - int(radius * 0.55)),
    ]

    glow = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    ImageDraw.Draw(glow).polygon(pts, fill=(255, 220, 120, 90))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=22))
    layer = Image.alpha_composite(layer, glow)

    d = ImageDraw.Draw(layer)
    d.polygon(pts, fill=(16, 24, 38, 245), outline=(235, 242, 250, 255))
    inner_pts = [
        (cx, cy - int(radius * 0.84)),
        (cx + int(radius * 0.76), cy - int(radius * 0.44)),
        (cx + int(radius * 0.64), cy + int(radius * 0.28)),
        (cx, cy + int(radius * 0.88)),
        (cx - int(radius * 0.64), cy + int(radius * 0.28)),
        (cx - int(radius * 0.76), cy - int(radius * 0.44)),
    ]
    d.polygon(inner_pts, fill=(24, 34, 52, 255), outline=gold_rgb)

    font = load_bold_font(int(radius * 0.76))
    bb = d.textbbox((0, 0), "VS", font=font)
    tx = cx - (bb[2] - bb[0]) // 2
    ty = cy - (bb[3] - bb[1]) // 2 - 4
    d.text((tx + 3, ty + 4), "VS", fill=(0, 0, 0, 220), font=font)
    d.text((tx, ty), "VS", fill=gold_rgb, font=font)

    canvas.paste(layer, (0, 0), layer)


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


def _wrap_title_lines(text: str, max_lines: int = 2) -> list[str]:
    words = re.sub(r"\s+", " ", text).strip().upper().split(" ")
    if len(words) <= 1 or max_lines == 1:
        return [" ".join(words)]
    mid = len(words) // 2
    l1 = " ".join(words[:mid])
    l2 = " ".join(words[mid:])
    return [l1, l2] if l2 else [l1]


def _draw_title_box(
    canvas: Image.Image,
    box: tuple[int, int, int, int],
    title_text: str,
    border_rgba,
    accent_rgb,
):
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    card = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    cd = ImageDraw.Draw(card)

    # Soft shadow
    cd.rounded_rectangle((x0 + 4, y0 + 8, x1 + 4, y1 + 8), radius=34, fill=(4, 8, 16, 170))
    # Glass dark card
    cd.rounded_rectangle((x0, y0, x1, y1), radius=34, fill=(10, 16, 28, 215), outline=border_rgba, width=5)
    # Top accent bar
    cd.rounded_rectangle((x0 + 28, y0 + 14, x1 - 28, y0 + 24), radius=5, fill=accent_rgb)

    canvas.paste(card, (0, 0), card)
    draw = ImageDraw.Draw(canvas)

    lines = _wrap_title_lines(title_text, max_lines=2 if len(title_text) > 10 else 1)
    max_text_w = int(w * 0.88)

    if len(lines) == 1:
        font, bbox = fit_text_width(draw, lines[0], max_text_w, start_size=68, min_size=30)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        tx = x0 + (w - tw) // 2
        ty = y0 + (h - th) // 2 + 4
        draw.text((tx + 3, ty + 4), lines[0], fill=(0, 0, 0, 210), font=font)
        draw.text((tx, ty), lines[0], fill=(252, 254, 255, 255), font=font)
    else:
        f1, b1 = fit_text_width(draw, lines[0], max_text_w, start_size=54, min_size=26)
        f2, b2 = fit_text_width(draw, lines[1], max_text_w, start_size=54, min_size=26)
        h1, h2 = b1[3] - b1[1], b2[3] - b2[1]
        gap = 12
        start_y = y0 + (h - (h1 + gap + h2)) // 2 + 6
        for line, font, bbox, ly in [
            (lines[0], f1, b1, start_y),
            (lines[1], f2, b2, start_y + h1 + gap),
        ]:
            tw = bbox[2] - bbox[0]
            tx = x0 + (w - tw) // 2
            draw.text((tx + 3, ly + 4), line, fill=(0, 0, 0, 210), font=font)
            draw.text((tx, ly), line, fill=(252, 254, 255, 255), font=font)


def build_fallback_title_card(title: str, out_file: str, size: int = 1024):
    """Fallback poster when flags are missing: split-stadium BG + both titles in clean boxes."""
    canvas, border_rgba, vs_gold, vs_blue = make_split_stadium_bg(size, seed_key=title)
    draw = ImageDraw.Draw(canvas)

    pad = int(size * 0.035)
    draw.rounded_rectangle((pad, pad, size - pad, size - pad), radius=48, outline=border_rgba, width=6)

    # Top LIVE CRICKET pill
    pill_w, pill_h = int(size * 0.38), 66
    px0 = (size - pill_w) // 2
    py0 = int(size * 0.08)
    draw.rounded_rectangle((px0, py0, px0 + pill_w, py0 + pill_h), radius=pill_h // 2, fill=(10, 14, 24, 235), outline=vs_gold, width=4)
    draw.ellipse((px0 + 22, py0 + 21, px0 + 46, py0 + 45), fill=(229, 9, 20, 255))
    p_font = load_bold_font(30)
    pb = draw.textbbox((0, 0), "LIVE CRICKET", font=p_font)
    draw.text((px0 + 62, py0 + (pill_h - (pb[3] - pb[1])) // 2 - 3), "LIVE CRICKET", fill=(255, 255, 255, 255), font=p_font)

    teams = extract_teams(title)
    if teams:
        t1, t2 = teams
        box_w = int(size * 0.37)
        box_h = int(size * 0.28)
        top_y = int(size * 0.37)
        left_box = (int(size * 0.06), top_y, int(size * 0.06) + box_w, top_y + box_h)
        right_box = (size - int(size * 0.06) - box_w, top_y, size - int(size * 0.06), top_y + box_h)

        _draw_title_box(canvas, left_box, t1, border_rgba, vs_gold)
        _draw_title_box(canvas, right_box, t2, border_rgba, vs_blue)
        draw_center_vs_shield(canvas, size // 2, top_y + box_h // 2, radius=74, gold_rgb=vs_gold, blue_rgb=vs_blue)
    else:
        full_box = (int(size * 0.08), int(size * 0.35), size - int(size * 0.08), int(size * 0.67))
        _draw_title_box(canvas, full_box, title, border_rgba, vs_gold)

    # Bottom match label strip
    clean_lbl = re.sub(r"\s+", " ", title).strip().upper()
    s_font, sb = fit_text_width(draw, clean_lbl, int(size * 0.84), start_size=40, min_size=24)
    sx = (size - (sb[2] - sb[0])) // 2
    sy = int(size * 0.83)
    draw.rounded_rectangle((sx - 28, sy - 14, sx + (sb[2] - sb[0]) + 28, sy + (sb[3] - sb[1]) + 16), radius=22, fill=(8, 12, 20, 200))
    draw.text((sx, sy), clean_lbl, fill=(245, 248, 255, 255), font=s_font)

    os.makedirs(os.path.dirname(out_file), exist_ok=True)
    canvas.save(out_file)


def build_vs_poster_square(iso1: str, label1: str, iso2: str, label2: str, out_file: str, size: int = 1024):
    seed_key = f"{iso1}:{label1} vs {iso2}:{label2}"
    canvas, border_rgba, accent_rgb = make_radial_bg(size, seed_key=seed_key)
    draw = ImageDraw.Draw(canvas)

    pad = int(size * 0.04)
    draw.rounded_rectangle((pad, pad, size - pad, size - pad), radius=52, outline=border_rgba, width=6)

    f1 = fetch_flag(iso1)
    f2 = fetch_flag(iso2)

    vs_font = load_bold_font(int(size * 0.068))
    vs_bbox = draw.textbbox((0, 0), "VS", font=vs_font)
    vs_w, vs_h = vs_bbox[2] - vs_bbox[0], vs_bbox[3] - vs_bbox[1]

    gap_vs = int(size * 0.032)
    side_margin = int(size * 0.05)
    flag_w = (size - side_margin * 2 - vs_w - gap_vs * 2) // 2
    flag_h = int(flag_w * 0.64)
    flag_y = int(size * 0.36)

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
