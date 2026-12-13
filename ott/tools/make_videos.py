#!/usr/bin/env python3
"""Generate the test videos in ott/media (needs Pillow: pip install pillow).

Four 3 s loops at 256x144 with a name, a moving marker and a frame counter. Frames are
about 1.6 KB (2 packets), so both flows of a server fit in the underlay's 1 Mbit/s
O10-O8 link. Each image is drawn at twice the size and scaled down, to smooth the lines.
"""
import math
import pathlib

from PIL import Image, ImageDraw, ImageFont

OUT = pathlib.Path(__file__).resolve().parents[1] / "media"
W, H, FRAMES, QUALITY, SS = 256, 144, 60, 20, 2
VIDEOS = [("a", "#0A2943", "#61D8F4"), ("b", "#093630", "#9FE3A9"),
          ("c", "#392545", "#F5A07B"), ("d", "#1A214D", "#C1B4FF")]


def make(name, background, colour, k):
    font = ImageFont.load_default()
    with open(OUT / f"video_{name}.mjpeg", "wb") as f:
        for i in range(FRAMES):
            im = Image.new("RGB", (W * SS, H * SS), background)
            d = ImageDraw.Draw(im)
            phase = i * 2 * math.pi / FRAMES
            mid, amp, period = H * SS / 2, H * SS / 6, (14 + 6 * k) * SS
            wave = [(x, int(mid + amp * math.sin(x / period - phase))) for x in range(W * SS)]
            d.line(wave, fill=colour, width=3 * SS)
            x = (16 + i * (W - 32) // (FRAMES - 1)) * SS
            r = 7 * SS
            d.ellipse((x - r, wave[x][1] - r, x + r, wave[x][1] + r), fill="#FFFFFF")
            im = im.resize((W, H), Image.LANCZOS)
            d = ImageDraw.Draw(im)
            d.text((8, 6), f"ESR OTT | VIDEO {name.upper()}", fill=colour, font=font)
            d.text((8, H - 16), f"frame {i + 1:02}/{FRAMES}", fill="#FFFFFF", font=font)
            im.save(f, "JPEG", quality=QUALITY, optimize=True, subsampling=2)


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    for k, (name, background, colour) in enumerate(VIDEOS):
        make(name, background, colour, k)
        print(OUT / f"video_{name}.mjpeg")
