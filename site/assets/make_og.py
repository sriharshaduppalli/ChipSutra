"""Regenerate site/og-image.png (1200x630 social card). Needs Pillow.

    python site/assets/make_og.py
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

W, H = 1200, 630
BG, GRID, ACC, TXT, MUTED = "#0a0f0d", "#14231e", "#2ee59d", "#e6efeb", "#93aaa1"

FONTS = Path("C:/Windows/Fonts")


def font(names, size):
    for n in names:
        for base in (FONTS, Path("/usr/share/fonts/truetype/dejavu")):
            p = base / n
            if p.exists():
                return ImageFont.truetype(str(p), size)
    return ImageFont.load_default()


bold = lambda s: font(["segoeuib.ttf", "DejaVuSans-Bold.ttf"], s)
reg = lambda s: font(["segoeui.ttf", "DejaVuSans.ttf"], s)
mono = lambda s: font(["consola.ttf", "DejaVuSansMono.ttf"], s)

img = Image.new("RGB", (W, H), BG)
d = ImageDraw.Draw(img)

for x in range(0, W, 48):
    d.line([(x, 0), (x, H)], fill=GRID)
for y in range(0, H, 48):
    d.line([(0, y), (W, y)], fill=GRID)

# logo tile
d.rounded_rectangle([72, 64, 152, 144], radius=18, fill="#0e1714", outline=ACC, width=3)
d.rounded_rectangle([96, 88, 128, 120], radius=4, outline=ACC, width=3)
for off in (100, 112, 124):
    d.line([(off, 76), (off, 88)], fill=ACC, width=3)
    d.line([(off, 120), (off, 132)], fill=ACC, width=3)
    d.line([(84, off - 8), (96, off - 8)], fill=ACC, width=3)
    d.line([(128, off - 8), (140, off - 8)], fill=ACC, width=3)
d.line([(100, 112), (106, 112), (106, 100), (114, 100), (114, 112), (122, 112)], fill=TXT, width=3)

d.text((172, 82), "ChipSutra", font=bold(48), fill=TXT)

d.text((72, 210), "The verification copilot that", font=bold(62), fill=TXT)
d.text((72, 285), "tells you what it actually proved.", font=bold(62), fill=ACC)
d.text(
    (72, 392),
    "RTL or spec in. Testbench, SVA and coverage out —",
    font=reg(32),
    fill=MUTED,
)
d.text((72, 436), "compiled, simulated and honestly labelled.", font=reg(32), fill=MUTED)

# waveform strip
y0 = 540
pts, x, hi = [], 72, False
while x < W - 72:
    pts += [(x, y0 + (0 if hi else 36))]
    x += 36
    pts += [(x, y0 + (0 if hi else 36))]
    hi = not hi
    pts += [(x, y0 + (0 if hi else 36))]
d.line(pts, fill=ACC, width=4, joint="curve")

d.text((72, 580), "chipsutra.org  ·  open source  ·  made in India", font=mono(24), fill=MUTED)

out = Path(__file__).resolve().parent.parent / "og-image.png"
img.save(out, optimize=True)
print("wrote", out, out.stat().st_size, "bytes")
