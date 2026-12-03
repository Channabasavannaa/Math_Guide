"""Reading the photo: handwriting -> a list of steps (with positions)."""
from __future__ import annotations

import io

from .config import MAX_IMAGE_SIDE
from .guardrails import looks_like_injection
from .llm import LLM
from .prompts import TRANSCRIBE


def shrink(image: bytes, mime: str) -> tuple[bytes, str]:
    """Phone photos are often 3-8 MB. Shrinking to ~1600px JPEG makes the upload and the
    model's reading much faster, and handwriting stays readable."""
    try:
        from PIL import Image, ImageOps

        img = Image.open(io.BytesIO(image))
        if max(img.size) <= MAX_IMAGE_SIDE and len(image) <= 1_500_000:
            return image, mime
        img = ImageOps.exif_transpose(img).convert("RGB")  # respect phone rotation
        img.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))
        out = io.BytesIO()
        img.save(out, format="JPEG", quality=85)
        return out.getvalue(), "image/jpeg"
    except Exception:
        return image, mime


def _box(s: dict):
    """Return [ymin, xmin, ymax, xmax] on a 0-1000 scale, or None.
    The model gives "bbox" as [x1, y1, x2, y2] (Qwen's native order); older data uses "box_2d"."""
    try:
        if s.get("bbox"):
            x1, y1, x2, y2 = [float(v) for v in s["bbox"]]
            b = [y1, x1, y2, x2]
        elif s.get("box_2d"):
            b = [float(v) for v in s["box_2d"]]
        else:
            return None
        if len(b) == 4 and all(0 <= v <= 1000 for v in b) and b[0] < b[2] and b[1] < b[3]:
            return b
    except Exception:
        pass
    return None


def transcribe(llm: LLM, image: bytes, mime: str) -> dict:
    image, mime = shrink(image, mime)
    data = llm.json("transcribe", TRANSCRIBE, image=image, mime=mime, temperature=0.0)
    out = {
        "ok": bool(data.get("is_math_attempt", True)),
        "problem": data.get("problem") or "",
        "question_text": (data.get("question") or {}).get("as_written", "") or "",
        "question_math": (data.get("question") or {}).get("math", "") or "",
        "steps": [],
        "warnings": [],
    }
    for msg in data.get("messages_to_ai") or []:
        if msg:
            out["warnings"].append(f"Ignored text on the page that was addressed to the AI: “{msg[:80]}”")
    for s in data.get("steps") or []:
        written, math = str(s.get("as_written", "")).strip(), str(s.get("math", "")).strip()
        if not (written or math):
            continue
        if looks_like_injection(written) or looks_like_injection(math):
            out["warnings"].append(f"Ignored a line that looked like an instruction to the AI: “{written[:80]}”")
            continue
        out["steps"].append({
            "as_written": written or math,
            "math": math or written,
            "confidence": float(s.get("confidence", 1.0) or 0),
            "box": _box(s),
        })
    if out["ok"] and not out["steps"]:
        out["ok"] = False
        out["problem"] = out["problem"] or "I couldn't find any working on this photo. Try a clearer, closer photo."
    return out
