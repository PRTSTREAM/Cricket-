import io
import math
import os
import re
import urllib.parse
import requests
from PIL import Image, ImageDraw, ImageFilter, ImageFont

M3U_URL = "https://raw.githubusercontent.com/poonamchouhan54/Livesx/main/combined_events.m3u"
OUTPUT_M3U = "combined_events.m3u"
LOGO_DIR = "logos"

RAW_BASE = os.environ.get(
    "RAW_LOGO_BASE",
    "https://raw.githubusercontent.com/poonamchouhan54/Livesx/main/logos",
)
ONLY_CRICKET_CHANNELS = os.environ.get("ONLY_CRICKET_CHANNELS", "true").lower() == "true"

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

FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
]

def load_bold_font(size: int) -> ImageFont.ImageFont:
    for path in FONT_CANDIDATES:
        if os.path.exists(path):
            return ImageFont.truetype(path, size=size)
    return ImageFont.load_default()

def extract_teams(title: str):
    cleaned = re.sub(r"\[[^\]]*\]|\([^\)]*\)", " ", title)
    cleaned = re.sub(
        r"\b(live|hd|fhd|4k|t20|odi|test|match|stream|cricket|women|w)\b",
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

def make_radial_bg(size: int) -> Image.Image:
    # Reference jaisa radial navy/slate glow background
    img = Image.new("RGBA", (size, size), (22, 46, 86, 255))
    px = img.load()
    cx, cy = size * 0.5, size * 0.44
    max_r = math.hypot(size * 0.65, size * 0.65)
    c_inner = (88, 124, 168)   # soft steel-blue center glow
    c_outer = (16, 33, 64)     # deep navy edge

    for y in range(size):
        dy = y - cy
        for x in range(size):
            t = min(1.0, math.hypot(x - cx, dy) / max_r)
            t = t * t * (3 - 2 * t)
            r = int(c_inner[0] + (c_outer[0] - c_inner[0]) * t)
            g = int(c_inner[1] + (c_outer[1] - c_inner[1]) * t)
            b = int(c_inner[2] + (c_outer[2] - c_inner[2]) * t)
            px[x, y] = (r, g, b, 255)
    return img.filter(ImageFilter.GaussianBlur(radius=2))

def fetch_flag(iso: str) -> Image.Image:
    url = f"https://flagcdn.com/w640/{iso}.png"
    r = requests.get(url, timeout=20)
    r.raise_for_status()
    return Image.open(io.BytesIO(r.content)).convert("RGBA")

def make_rounded_flag_with_shadow(flag: Image.Image, box_w: int, box_h: int) -> Image.Image:
    # Poora flag bina crop kiye fit + rounded white border + subtle shadow
    radius = max(18, int(min(box_w, box_h) * 0.14))
    border_w = max(5, int(box_w * 0.022))

    resized = flag.resize((box_w, box_h), Image.Resampling.LANCZOS)
    mask = Image.new("L", (box_w, box_h), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, box_w, box_h), radius=radius, fill=255)

    flag_card = Image.new("RGBA", (box_w, box_h), (0, 0, 0, 0))
    flag_card.paste(resized, (0, 0), mask)

    # White border
    border = Image.new("RGBA", (box_w, box_h), (0, 0, 0, 0))
    ImageDraw.Draw(border).rounded_rectangle(
        (border_w // 2, border_w // 2, box_w - border_w // 2, box_h - border_w // 2),
        radius=radius,
        outline=(245, 248, 255, 255),
        width=border_w,
    )
    flag_card = Image.alpha_composite(flag_card, border)

    # Drop shadow
    pad = 24
    out = Image.new("RGBA", (box_w + pad * 2, box_h + pad * 2), (0, 0, 0, 0))
    shadow = Image.new("RGBA", (box_w, box_h), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle((0, 6, box_w, box_h + 6), radius=radius, fill=(5, 10, 20, 150))
    shadow = shadow.filter(ImageFilter.GaussianBlur(radius=10))
    out.paste(shadow, (pad, pad), shadow)
    out.paste(flag_card, (pad, pad), flag_card)
    return out

def fit_text_width(draw: ImageDraw.ImageDraw, text: str, max_w: int, start_size: int, min_size: int = 24):
    size = start_size
    while size >= min_size:
        font = load_bold_font(size)
        bbox = draw.textbbox((0, 0), text, font=font)
        if (bbox[2] - bbox[0]) <= max_w:
            return font, bbox
        size -= 2
    font = load_bold_font(min_size)
    return font, draw.textbbox((0, 0), text, font=font)

def build_vs_poster_square(iso1: str, label1: str, iso2: str, label2: str, out_file: str, size: int = 1024):
    canvas = make_radial_bg(size)
    draw = ImageDraw.Draw(canvas)

    f1 = fetch_flag(iso1)
    f2 = fetch_flag(iso2)

    # Reference jaisa horizontal 2-flag square layout
    vs_font = load_bold_font(int(size * 0.068))
    vs_bbox = draw.textbbox((0, 0), "VS", font=vs_font)
    vs_w = vs_bbox[2] - vs_bbox[0]
    vs_h = vs_bbox[3] - vs_bbox[1]

    gap_vs = int(size * 0.035)
    side_margin = int(size * 0.045)
    flag_w = (size - side_margin * 2 - vs_w - gap_vs * 2) // 2
    flag_h = int(flag_w * 0.66)

    flag_y = int(size * 0.32)
    card1 = make_rounded_flag_with_shadow(f1, flag_w, flag_h)
    card2 = make_rounded_flag_with_shadow(f2, flag_w, flag_h)

    x1 = side_margin
    x2 = side_margin + flag_w + gap_vs * 2 + vs_w
    canvas.paste(card1, (x1 - 24, flag_y - 24), card1)
    canvas.paste(card2, (x2 - 24, flag_y - 24), card2)

    # Center VS (lavender/periwinkle jaise screenshot mein)
    vs_x = side_margin + flag_w + gap_vs
    vs_y = flag_y + (flag_h - vs_h) // 2
    draw.text((vs_x + 2, vs_y + 3), "VS", fill=(10, 18, 36, 150), font=vs_font)
    draw.text((vs_x, vs_y), "VS", fill=(166, 162, 255, 255), font=vs_font)

    # Country labels below flags
    label_y = flag_y + flag_h + int(size * 0.075)
    max_label_w = int(flag_w * 1.15)

    font1, bbox1 = fit_text_width(draw, label1, max_label_w, int(size * 0.056))
    tw1 = bbox1[2] - bbox1[0]
    lx1 = max(16, (x1 + flag_w // 2) - tw1 // 2)
    draw.text((lx1 + 2, label_y + 3), label1, fill=(8, 16, 32, 160), font=font1)
    draw.text((lx1, label_y), label1, fill=(245, 248, 255, 255), font=font1)

    font2, bbox2 = fit_text_width(draw, label2, max_label_w, int(size * 0.056))
    tw2 = bbox2[2] - bbox2[0]
    lx2 = min(size - tw2 - 16, (x2 + flag_w // 2) - tw2 // 2)
    draw.text((lx2 + 2, label_y + 3), label2, fill=(8, 16, 32, 160), font=font2)
    draw.text((lx2, label_y), label2, fill=(245, 248, 255, 255), font=font2)

    os.makedirs(os.path.dirname(out_file), exist_ok=True)
    canvas.save(out_file)

def main():
    resp = requests.get(M3U_URL, timeout=30)
    resp.raise_for_status()
    lines = resp.text.splitlines()

    logo_re = re.compile(r'tvg-logo="([^"]*cricket\.(?:jpg|png))"', re.IGNORECASE)
    output_lines = []
    i = 0

    if lines and lines[0].startswith("#EXTM3U"):
        output_lines.append(lines[0])
        i = 1

    while i < len(lines):
        line = lines[i]
        if line.startswith("#EXTINF"):
            block = [line]
            j = i + 1
            while j < len(lines) and not lines[j].startswith("#EXTINF"):
                block.append(lines[j])
                j += 1

            m_logo = logo_re.search(line)
            title = line.split(",", 1)[1].strip() if "," in line else ""
            teams = extract_teams(title) if m_logo else None
            replaced = False

            if m_logo and teams:
                t1, t2 = teams
                meta1, meta2 = resolve_team(t1), resolve_team(t2)
                if meta1 and meta2:
                    iso1, label1 = meta1
                    iso2, label2 = meta2
                    slug = re.sub(r"[^a-z0-9]+", "-", f"{label1}-vs-{label2}").strip("-")
                    filename = f"{slug}.png"
                    out_path = os.path.join(LOGO_DIR, filename)

                    if not os.path.exists(out_path):
                        try:
                            build_vs_poster_square(iso1, label1, iso2, label2, out_path, size=1024)
                        except Exception as e:
                            print(f"Failed logo for {title}: {e}")

                    if os.path.exists(out_path):
                        new_url = f"{RAW_BASE}/{urllib.parse.quote(filename)}"
                        block[0] = logo_re.sub(f'tvg-logo="{new_url}"', line)
                        replaced = True

            if replaced or not ONLY_CRICKET_CHANNELS:
                output_lines.extend(block)

            i = j
        else:
            if not ONLY_CRICKET_CHANNELS:
                output_lines.append(line)
            i += 1

    with open(OUTPUT_M3U, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(output_lines) + ("\n" if output_lines else ""))

if __name__ == "__main__":
    main()
