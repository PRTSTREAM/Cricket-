import io
import os
import re
import urllib.parse
import requests
from PIL import Image, ImageDraw, ImageFont, ImageOps

M3U_URL = "https://raw.githubusercontent.com/poonamchouhan54/Livesx/main/combined_events.m3u"
OUTPUT_M3U = "combined_events.m3u"
LOGO_DIR = "logos"

RAW_BASE = os.environ.get(
    "RAW_LOGO_BASE",
    "https://raw.githubusercontent.com/poonamchouhan54/Livesx/main/logos",
)

# true = sirf wahi channels rakho jinka cricket logo replace hua
# false = baaki channels bhi rakho, sirf cricket wale ka logo update hoga
ONLY_CRICKET_CHANNELS = os.environ.get("ONLY_CRICKET_CHANNELS", "true").lower() == "true"

COUNTRY_TO_ISO = {
    "india": "in", "ind": "in",
    "sri lanka": "lk", "srilanka": "lk", "sl": "lk",
    "australia": "au", "aus": "au",
    "england": "gb", "eng": "gb",
    "pakistan": "pk", "pak": "pk",
    "new zealand": "nz", "nz": "nz",
    "south africa": "za", "sa": "za",
    "bangladesh": "bd", "ban": "bd",
    "afghanistan": "af", "afg": "af",
    "zimbabwe": "zw", "zim": "zw",
    "ireland": "ie", "ire": "ie",
    "west indies": "jm", "wi": "jm",
    "nepal": "np", "uae": "ae", "oman": "om",
    "scotland": "gb", "netherlands": "nl", "namibia": "na",
}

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

def to_iso(team: str):
    if team in COUNTRY_TO_ISO:
        return COUNTRY_TO_ISO[team]
    parts = team.split()
    for size in (2, 1):
        if len(parts) >= size:
            key = " ".join(parts[-size:])
            if key in COUNTRY_TO_ISO:
                return COUNTRY_TO_ISO[key]
    return None

def fetch_flag(iso: str) -> Image.Image:
    url = f"https://flagcdn.com/w640/{iso}.png"
    r = requests.get(url, timeout=20)
    r.raise_for_status()
    return Image.open(io.BytesIO(r.content)).convert("RGBA")

def make_full_flag_card(flag: Image.Image, card_w: int, card_h: int, pad: int = 12) -> Image.Image:
    """Flag ko bina kaate (full visible) ek dark card ke andar fit karta hai."""
    card = Image.new("RGBA", (card_w, card_h), (18, 20, 28, 255))
    draw = ImageDraw.Draw(card)
    draw.rounded_rectangle(
        (2, 2, card_w - 2, card_h - 2),
        radius=20,
        outline=(60, 66, 84, 255),
        width=2,
    )

    inner_w = max(1, card_w - pad * 2)
    inner_h = max(1, card_h - pad * 2)
    fitted = ImageOps.contain(flag, (inner_w, inner_h), Image.Resampling.LANCZOS)

    x = (card_w - fitted.width) // 2
    y = (card_h - fitted.height) // 2
    card.paste(fitted, (x, y), fitted)
    return card

def build_vs_square_card(iso1: str, iso2: str, out_file: str, size: int = 512):
    f1 = fetch_flag(iso1)
    f2 = fetch_flag(iso2)

    # Square outer card
    canvas = Image.new("RGBA", (size, size), (11, 12, 16, 255))
    outer_pad = max(14, size // 32)
    gap = max(10, size // 45)

    # Top half: Team 1 full flag card, Bottom half: Team 2 full flag card
    # (Square card mein horizontal 2-row cards mein flags zyada clean aur full dikhte hain)
    card_w = size - outer_pad * 2
    card_h = (size - outer_pad * 2 - gap) // 2

    top_card = make_full_flag_card(f1, card_w, card_h, pad=max(8, size // 55))
    bot_card = make_full_flag_card(f2, card_w, card_h, pad=max(8, size // 55))

    canvas.paste(top_card, (outer_pad, outer_pad), top_card)
    canvas.paste(bot_card, (outer_pad, outer_pad + card_h + gap), bot_card)

    # Center VS badge
    cx, cy = size // 2, size // 2
    r = max(24, size // 14)
    draw = ImageDraw.Draw(canvas)
    draw.ellipse(
        (cx - r, cy - r, cx + r, cy + r),
        fill=(11, 12, 16, 255),
        outline=(255, 204, 0, 255),
        width=max(3, size // 140),
    )
    font = ImageFont.load_default()
    bbox = draw.textbbox((0, 0), "VS", font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    draw.text((cx - tw / 2, cy - th / 2), "VS", fill=(255, 255, 255, 255), font=font)

    os.makedirs(os.path.dirname(out_file), exist_ok=True)
    canvas.save(out_file)

def main():
    resp = requests.get(M3U_URL, timeout=30)
    resp.raise_for_status()
    lines = resp.text.splitlines()

    logo_re = re.compile(r'tvg-logo="([^"]*cricket\.(?:jpg|png))"', re.IGNORECASE)
    output_lines = []
    i = 0

    # Header (#EXTM3U) agar hai to rakho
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
                iso1, iso2 = to_iso(t1), to_iso(t2)
                if iso1 and iso2:
                    slug = re.sub(r"[^a-z0-9]+", "-", f"{t1}-vs-{t2}").strip("-")
                    filename = f"{slug}.png"
                    out_path = os.path.join(LOGO_DIR, filename)

                    if not os.path.exists(out_path):
                        try:
                            build_vs_square_card(iso1, iso2, out_path, size=512)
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
