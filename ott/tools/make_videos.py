#!/usr/bin/env python3
"""Generate the test videos in ott/media (needs Pillow: pip install pillow).

Four short MJPEG loops (320x180, 3 s at 20 fps), each with its own colour and name,
a moving marker and a frame counter, so a viewer can tell the streams apart and
see that frames keep arriving. Based on the video generator from the joao branch.
"""
import math
import pathlib

from PIL import Image, ImageDraw, ImageFont

OUT = pathlib.Path(__file__).resolve().parents[1] / "media"
W, H, FRAMES = 320, 180, 60
VIDEOS = [("a", "#0A2943", "#61D8F4"), ("b", "#093630", "#9FE3A9"),
          ("c", "#392545", "#F5A07B"), ("d", "#1A214D", "#C1B4FF")]


def make(name, background, colour, k):
    font = ImageFont.load_default()
    with open(OUT / f"video_{name}.mjpeg", "wb") as f:
        for i in range(FRAMES):
            im = Image.new("RGB", (W, H), background)
            d = ImageDraw.Draw(im)
            for x in range(0, W, 20):
                d.line((x, 30, x, 150), fill="#576479")
            for y in range(30, 151, 20):
                d.line((0, y, W, y), fill="#576479")
            phase = i * 2 * math.pi / FRAMES
            wave = [(x, int(90 + 30 * math.sin(x / (18 + 8 * k) - phase))) for x in range(W)]
            d.line(wave, fill=colour, width=3)
            x = 20 + i * (W - 40) // (FRAMES - 1)
            d.ellipse((x - 8, wave[x][1] - 8, x + 8, wave[x][1] + 8), fill="#FFFFFF", outline=colour, width=2)
            d.text((10, 8), f"ESR OTT  |  VIDEO {name.upper()}", fill=colour, font=font)
            d.text((10, 160), f"320x180  20 fps  |  frame {i + 1:02}/{FRAMES}", fill="#FFFFFF", font=font)
            im.save(f, "JPEG", quality=30, optimize=True)


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    for k, (name, background, colour) in enumerate(VIDEOS):
        make(name, background, colour, k)
        print(OUT / f"video_{name}.mjpeg")
