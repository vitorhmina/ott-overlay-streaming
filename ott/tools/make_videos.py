#!/usr/bin/env python3
"""Generate the test videos in ott/media (needs Pillow: pip install pillow).

Four 3 s loops at 256x144 with a name, a moving marker and a frame counter. Frames are
about 1.6 KB (2 packets), so both flows of a server fit in the underlay's 1 Mbit/s
O10-O8 link. Each image is drawn at twice the size and scaled down, to smooth the lines.

    python3 make_videos.py [--scale 2 --quality 25 --out DIR]

A larger scale gives sharper videos. With scale 2 and quality 25, one flow takes about
850 kbit/s, so the O10-O8 link has room for only one.
"""
import argparse
import math
import pathlib

from PIL import Image, ImageDraw, ImageFont

OUT = pathlib.Path(__file__).resolve().parents[1] / "media"
W, H, FRAMES, QUALITY, SS = 256, 144, 60, 20, 2
VIDEOS = [("a", "#0A2943", "#61D8F4"), ("b", "#093630", "#9FE3A9"),
          ("c", "#392545", "#F5A07B"), ("d", "#1A214D", "#C1B4FF")]


def make(name, background, colour, k, out=OUT, scale=1, quality=QUALITY):
    font = ImageFont.load_default(size=10 * SS * scale) if scale > 1 else ImageFont.load_default()
    width, height, ss = W * scale, H * scale, SS * scale
    path = out / f"video_{name}.mjpeg"
    with open(path, "wb") as f:
        for i in range(FRAMES):
            im = Image.new("RGB", (W * ss, H * ss), background)
            d = ImageDraw.Draw(im)
            phase = i * 2 * math.pi / FRAMES
            mid, amp, period = H * ss / 2, H * ss / 6, (14 + 6 * k) * ss
            wave = [(x, int(mid + amp * math.sin(x / period - phase))) for x in range(W * ss)]
            d.line(wave, fill=colour, width=3 * ss)
            if scale > 1:             # a thick line leaves notches where its short pieces meet
                b = 3 * ss / 2
                for px, py in wave:
                    d.ellipse((px - b, py - b, px + b, py + b), fill=colour)
            x = (16 + i * (W - 32) // (FRAMES - 1)) * ss
            r = 7 * ss
            d.ellipse((x - r, wave[x][1] - r, x + r, wave[x][1] + r), fill="#FFFFFF")
            if scale == 1:            # small text is easier to read when it isn't scaled down
                im = im.resize((width, height), Image.LANCZOS)
                d = ImageDraw.Draw(im)
            t = im.width // W
            d.text((8 * t, 6 * t), f"ESR OTT | VIDEO {name.upper()}", fill=colour, font=font)
            d.text((8 * t, im.height - 16 * t), f"frame {i + 1:02}/{FRAMES}", fill="#FFFFFF",
                   font=font)
            im = im.resize((width, height), Image.LANCZOS)
            im.save(f, "JPEG", quality=quality, optimize=True, subsampling=2)
    return path


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="generate the test videos")
    ap.add_argument("--scale", type=int, default=1, help="size, in multiples of 256x144")
    ap.add_argument("--quality", type=int, default=QUALITY, help="JPEG quality")
    ap.add_argument("--out", type=pathlib.Path, default=OUT)
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    for k, (name, background, colour) in enumerate(VIDEOS):
        print(make(name, background, colour, k, args.out, args.scale, args.quality))
