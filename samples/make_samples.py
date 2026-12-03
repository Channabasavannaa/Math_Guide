"""Generate the two sample 'notebook photos' used by offline mode and for quick tests.

Run from the project root:  python samples/make_samples.py
Writes samples/student_a.png, samples/student_b.png and a .json with each line's box.
For the real demo, also photograph your own handwritten attempts.
"""
import json
import random
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from tutor.fixtures import FIXTURES  # noqa: E402

FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSansCondensed-Oblique.ttf",
    "/System/Library/Fonts/Supplemental/Bradley Hand Bold.ttf",
    "C:/Windows/Fonts/segoepr.ttf",
    "DejaVuSans-Oblique.ttf",
]


def font(size):
    for f in FONT_CANDIDATES:
        try:
            return ImageFont.truetype(f, size)
        except OSError:
            continue
    return ImageFont.load_default()


def draw_page(fx, seed):
    rnd = random.Random(seed)
    W, H = 1000, 1300
    img = Image.new("RGB", (W, H), (252, 251, 245))
    d = ImageDraw.Draw(img)
    for y in range(140, H, 70):  # ruled lines
        d.line([(0, y), (W, y)], fill=(190, 210, 235), width=2)
    d.line([(90, 0), (90, H)], fill=(235, 170, 170), width=2)  # margin

    ink = (25, 45, 140)
    f_big, f_small = font(46), font(30)
    boxes = []
    y = 70 + 70
    q = fx["question"]["as_written"]
    d.text((110, y - 52), "Q.", font=f_big, fill=ink)
    d.text((170, y - 52), q, font=f_big, fill=ink)
    y += 70 * 2
    for s in fx["steps"]:
        x = 130 + rnd.randint(-12, 18)
        text = s["as_written"]
        main, _, side = text.partition("   (")
        bb = d.textbbox((x, y - 52), main, font=f_big)
        d.text((x, y - 52), main, font=f_big, fill=ink)
        if side:
            d.text((bb[2] + 30, y - 40), "(" + side, font=f_small, fill=ink)
            bb = (bb[0], bb[1], d.textbbox((bb[2] + 30, y - 40), "(" + side, font=f_small)[2], bb[3])
        boxes.append([round(bb[1] / H * 1000), round(bb[0] / W * 1000),
                      round(bb[3] / H * 1000), round(bb[2] / W * 1000)])
        y += 70 * 2
    img = img.rotate(rnd.uniform(-1.2, 1.2), fillcolor=(252, 251, 245)).filter(ImageFilter.GaussianBlur(0.6))
    return img, boxes


if __name__ == "__main__":
    for i, (key, fx) in enumerate(FIXTURES.items()):
        img, boxes = draw_page(fx, seed=i + 7)
        img.save(ROOT / "samples" / f"{key}.png")
        (ROOT / "samples" / f"{key}.json").write_text(json.dumps({"boxes": boxes}, indent=1))
        print("wrote", key, boxes)
