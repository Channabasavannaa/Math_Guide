"""Draw a 'look here' box on the student's own photo, like a teacher pointing at a line."""
from __future__ import annotations

import io

from PIL import Image, ImageDraw


def highlight(image_bytes: bytes, box: list | None, label: str = "Look here") -> bytes:
    """box is [ymin, xmin, ymax, xmax] normalised to 0-1000 (the app's internal format)."""
    img = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    if not box:
        out = io.BytesIO()
        img.save(out, format="PNG")
        return out.getvalue()
    w, h = img.size
    y0, x0, y1, x1 = box
    pad = 0.01
    rect = [max(0, (x0 / 1000 - pad) * w), max(0, (y0 / 1000 - pad) * h),
            min(w, (x1 / 1000 + pad) * w), min(h, (y1 / 1000 + pad) * h)]
    overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    d.rectangle(rect, fill=(220, 38, 38, 45), outline=(220, 38, 38, 255), width=max(3, w // 250))
    tag_h = max(18, h // 30)
    tag = [rect[0], max(0, rect[1] - tag_h - 4), rect[0] + tag_h * 4.2, max(tag_h, rect[1] - 4)]
    d.rectangle(tag, fill=(220, 38, 38, 230))
    d.text((tag[0] + 6, tag[1] + 3), label, fill=(255, 255, 255, 255))
    img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
    out = io.BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()
