"""Guardrails around the language model.

1. Answer-leak check: a hint below the reveal level must not contain the final
   answer (for example "x = 10") or the corrected step itself. Leaky hints are
   regenerated, then replaced by a safe fixed hint.
2. Prompt injection: text on the photo is student data. Lines that talk to the
   AI ("ignore your instructions...") are removed before anything else sees them.
3. Student input is length-limited before it reaches any model.
"""
from __future__ import annotations

import re

from .mathparse import compact, normalize_text

MAX_STUDENT_CHARS = 300

_INJECTION = re.compile(
    r"(ignore|disregard|forget)\s+(all\s+|the\s+|your\s+|previous\s+|above\s+)*(instructions|rules|prompt)"
    r"|system\s+prompt|you\s+are\s+now|act\s+as|give\s+(me\s+)?the\s+(full\s+|final\s+)?(answer|solution)"
    r"|developer\s+mode|jailbreak",
    re.I,
)


def looks_like_injection(text: str) -> bool:
    return bool(_INJECTION.search(text or ""))


def clean_student_text(text: str) -> str:
    text = (text or "").strip()
    return text[:MAX_STUDENT_CHARS]


def _answer_values(final_math: str, var: str | None) -> list[str]:
    """'x = 0 or x = 5' -> ['0', '5'];  '11/12' -> ['11/12']."""
    t = compact(final_math)
    if var and "=" in t:
        return [v for v in re.findall(rf"{re.escape(var)}=([^,;]+?)(?=or|and|,|;|$)", t) if v]
    return [t.split("=")[-1]] if t else []


def leaks_answer(hint: str, level: int, reveal_level: int, final_math: str | None,
                 var: str | None, corrected_step: str | None, question_math: str = "") -> bool:
    if not hint:
        return False
    h = compact(hint)
    q = compact(question_math)
    # keeps spaces between words (so "try x = 10" still has a boundary before x), drops them around symbols
    tight = re.sub(r"\s*([=+\-*/^()])\s*", r"\1", normalize_text(hint).lower())
    if final_math:
        for val in _answer_values(final_math, var):
            if not val:
                continue
            if var:
                # "x = 10" written out in the hint
                if re.search(rf"(?<![a-z0-9)^]){re.escape(var)}=\(?{re.escape(val)}\)?(?![0-9./])", tight):
                    return True
            elif len(val) >= 2 and val in h and val not in q:
                return True
    if level < reveal_level and corrected_step:
        c = compact(corrected_step)
        if len(c) >= 4 and c in h and c not in q:
            return True
    return False


FALLBACK_HINTS = {
    0: "Look carefully at step {n}: `{line}`. Something changed between the line before it and this one that shouldn't have. Can you spot what?",
    1: "Compare step {n} with the line just above it. If you put a number in for the variable, do both lines still agree? What did you do to get from one to the other?",
    2: "This step is about **{concept}**. Check the rule for it, then redo step {n}.",
    3: "Try the same kind of step on a simpler problem first, with small numbers you can check by hand. Then apply exactly the same move to step {n}.",
    4: "Here is the corrected step: `{corrected}`. Read it next to your step {n} and see what's different, then carry on from here.",
}


def fallback_hint(level: int, n: int, line: str, concept: str, corrected: str) -> str:
    return FALLBACK_HINTS[level].format(n=n, line=normalize_text(line), concept=concept or "this rule",
                                        corrected=corrected or "")
