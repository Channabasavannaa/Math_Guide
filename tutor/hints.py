"""The hint ladder.

Five levels, each easier than the last. Hints are driven by signs of frustration,
not by the clock:
- each wrong attempt moves up one level;
- the same mistake again, or a 3rd wrong try on the same line, skips a level
  (help speeds up the more stuck the student is);
- "I'm stuck" or a frustrated message moves up one level;
- silence only brings one gentle nudge (never past the guiding question), so a
  student who is thinking is left alone.
The last level (showing the corrected step) needs a request or another wrong try
at level 4.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .config import IDLE_NUDGE_SECONDS, NEXT_STEP_FIRST_WAIT, TIME_MAX_LEVEL

LEVELS = [
    ("point", "Point at the line"),
    ("question", "Guiding question"),
    ("concept", "Name the concept"),
    ("example", "Similar worked example"),
    ("reveal", "Show the corrected step"),
]
MAX_LEVEL = len(LEVELS) - 1
REVEAL = MAX_LEVEL


@dataclass
class HintState:
    level: int = -1                 # -1: no hint shown yet for this target
    since: float = 0.0              # when the current level was reached
    first_wait: float = 0.0         # wait before level 0 (0 = straight away)
    last_wrong: str | None = None   # compact form of the last wrong attempt
    last_reason: str | None = None
    wrong_here: int = 0             # wrong attempts on this line so far
    history: list = field(default_factory=list)

    @classmethod
    def for_break(cls, now: float) -> "HintState":
        return cls(level=-1, since=now, first_wait=0.0)

    @classmethod
    def for_next_step(cls, now: float) -> "HintState":
        return cls(level=-1, since=now, first_wait=NEXT_STEP_FIRST_WAIT)

    def wait_for_next(self) -> float | None:
        """Seconds of silence before a gentle nudge, or None if only an attempt / request moves on."""
        nxt = self.level + 1
        if nxt == 0:
            return self.first_wait
        if nxt > TIME_MAX_LEVEL:
            return None  # beyond the guiding question, only wrong tries or "I'm stuck" bring more help
        return IDLE_NUDGE_SECONDS

    def due_by_time(self, now: float) -> bool:
        w = self.wait_for_next()
        return w is not None and now - self.since >= w

    def seconds_left(self, now: float) -> float | None:
        w = self.wait_for_next()
        if w is None:
            return None
        return max(0.0, w - (now - self.since))

    def target_after_wrong(self, wrong_compact: str, reason: str) -> int:
        specific = reason in ("lost_solution", "extra_solution")  # same kind of mistake, known for certain
        repeated = wrong_compact == self.last_wrong or (specific and reason == self.last_reason)
        self.wrong_here += 1
        step = 2 if self.level >= 0 and (repeated or self.wrong_here >= 3) else 1
        self.last_wrong, self.last_reason = wrong_compact, reason
        target = self.level + step
        if self.level < REVEAL - 1:
            target = min(target, REVEAL - 1)  # reach the reveal one level at a time
        return min(target, REVEAL)

    def move_to(self, level: int, now: float, why: str) -> None:
        self.level = level
        self.since = now
        self.history.append((level, why))
