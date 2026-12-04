"""The tutoring session: two chains, the fork between them, and the hint ladder.

Framework-free on purpose: the Streamlit app and selftest.py both drive it.

Vocabulary
- reference chain: the standard method (from the model, checked by SymPy).
- student chain:   the photo steps, then steps accepted in chat.
- anchor:          the student's last valid line. Everything restarts from here,
                   never from the start of the standard method.
- bridge:          the shortest correct path from the anchor to the answer,
                   in the student's own method where possible. Hints come from it.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

import sympy as sp

from . import prompts as P
from .guardrails import (clean_student_text, fallback_hint, leaks_answer,
                         looks_like_injection)
from .hints import LEVELS, REVEAL, HintState
from .llm import LLM, LLMError
from .mathparse import (Statement, compact, parse_statement, question_mode,
                        strip_command)
from .verifier import (Verdict, _finite_list, check_expression_step, check_step, is_final,
                       pick_variable, solution_set)

STUCK = re.compile(r"^\s*(\?+|idk|i\s*don'?t\s*know|no\s*idea|help|hint|hint\s*please|give\s*(me\s*)?a\s*hint|need\s*help|stuck|i'?m\s*stuck|pata\s*nahi|"
                   r"samajh\s*nahi\s*aaya|nahi\s*pata|skip)\s*[.!?]*\s*$", re.I)
# Signs of frustration anywhere in a message: these also bring the next, easier hint.
FRUSTRATED = re.compile(r"\b(ugh+|confus\w*|frustrat\w*|don'?t\s+(get|understand)|not\s+getting|"
                        r"(too|so|very)\s+hard|this\s+is\s+hard|i\s+give\s+up|makes?\s+no\s+sense|"
                        r"lost|samajh\s+nahi|kuch\s+samajh)\b", re.I)


@dataclass
class Step:
    as_written: str
    math: str
    source: str = "photo"          # photo | chat | revealed
    status: str = "unchecked"      # valid | broken | after_break | attempt_wrong
    route: str = ""                # on_path | detour
    ref_match: int | None = None   # index into reference if on_path
    note: str = ""
    box: list | None = None
    confidence: float = 1.0
    checked_by: str = ""
    reason: str = ""
    attach: str = ""               # for wrong attempts: node id they hang off
    stmt: Statement | None = field(default=None, repr=False)
    model_says_final: bool = False
    partial: bool = False          # e.g. "x = 5" after "x(x-5) = 0": right, but only one of the solutions


class TutorSession:
    def __init__(self, llm: LLM, language: str = "English", clock=time.time, guard=None):
        self.llm, self.language, self.clock = llm, language, clock
        self.guard = guard               # NeMo Guardrails (optional judgement layer)
        self.progress = lambda msg: None  # the app shows these while the student waits
        self.first_hint: str | None = None
        self.ref_labels: dict = {}
        self.phase = "upload"            # upload | confirm | tutor | check | done
        self.image: bytes | None = None
        self.mime = "image/png"
        self.transcript: dict | None = None
        self.warnings: list[str] = []

        self.question_text = self.question_math = ""
        self.mode: str | None = None
        self.var = None
        self.q_stmt: Statement | None = None

        self.steps: list[Step] = []      # photo steps
        self.cont: list[Step] = []       # accepted steps after the photo (chat / revealed)
        self.attempts: list[Step] = []   # wrong attempts typed in chat
        self.break_idx: int | None = None
        self.photo_anchor = -1           # last valid photo step (-1 = the question)

        self.reference: list[dict] = []
        self.ref_method = ""
        self.final_math: str | None = None
        self.concepts: list[str] = []

        self.target: dict = {}
        self.diag: dict | None = None
        self.hint = HintState()
        self.hint_texts: list[str] = []
        self.messages: list[dict] = []
        self.max_level = -1
        self.wrong_tries = 0
        self.revealed = False
        self.check: dict | None = None
        self.check_passed: bool | None = None
        self.events: list[str] = []

    # ------------------------------------------------------------------ helpers
    def now(self) -> float:
        return self.clock()

    def _say(self, text: str, level: int | None = None, kind: str = "tutor") -> None:
        self.messages.append({"role": "tutor", "text": text, "level": level, "kind": kind})

    def _log(self, s: str) -> None:
        self.events.append(s)

    # NeMo rails. If a rail call itself fails, we don't block the student: the fixed
    # checks in guardrails.py still run on everything.
    def _input_ok(self, text: str) -> bool:
        if self.guard is None:
            return True
        try:
            ok = self.guard.allow_input(text)
        except Exception as e:
            self._log(f"NeMo input rail error, skipped: {e}")
            return True
        if not ok:
            self._log("NeMo input rail blocked a message")
        return ok

    def _safe_to_show(self, text: str) -> bool:
        if self.guard is None:
            return True
        try:
            ok = self.guard.allow_output(text)
        except Exception as e:
            self._log(f"NeMo output rail error, skipped: {e}")
            return True
        if not ok:
            self._log("NeMo output rail blocked a hint; regenerating")
        return ok

    @property
    def var_name(self) -> str | None:
        return str(self.var) if self.var is not None else None

    def anchor(self) -> tuple[Statement | None, str, str]:
        """(statement, text, node id) of the student's last valid line."""
        # A partial line ("x = 5", one root of two) is accepted but is not a starting point:
        # the next line is checked against the last complete line, so "x = 0 or x = 5" still counts.
        for j in range(len(self.cont) - 1, -1, -1):
            s = self.cont[j]
            if not s.partial:
                return s.stmt, s.math, f"C{j}"
        if self.photo_anchor >= 0:
            s = self.steps[self.photo_anchor]
            return s.stmt, s.math, f"S{self.photo_anchor}"
        return self.q_stmt, self.question_math, "Q"

    def valid_chain(self) -> list[Step]:
        return [s for s in self.steps[: self.photo_anchor + 1] if s.status != "note"] + list(self.cont)

    def next_step_number(self) -> int:
        # photo lines keep their numbers (notes included), chat lines continue after them
        return self.photo_anchor + 1 + len(self.cont) + 1

    # ------------------------------------------------------------------ phase 1: read photo
    def read_photo(self, image: bytes, mime: str) -> dict:
        from .vision import transcribe

        self.image, self.mime = image, mime
        self.transcript = transcribe(self.llm, image, mime)
        self.warnings = list(self.transcript.get("warnings", []))
        if self.transcript["ok"]:
            self.phase = "confirm"
        return self.transcript

    # ------------------------------------------------------------------ phase 2: analyse
    def start(self, question_text: str, question_math: str, rows: list[dict]) -> None:
        self.question_text = (question_text or question_math or "").strip()
        self.question_math = strip_command(question_math or question_text or "")
        self.mode = question_mode(self.question_math)
        self.q_stmt = parse_statement(self.question_math, self.mode)
        if self.q_stmt is not None and self.mode == "equation":
            self.var = pick_variable(self.q_stmt)
        if self.q_stmt is None or (self.mode == "equation" and self.var is None):
            self._log("question not checkable by SymPy; the model judges every step")

        self.steps = [Step(as_written=r.get("as_written") or r["math"], math=r["math"],
                           box=r.get("box"), confidence=float(r.get("confidence", 1.0) or 0))
                      for r in rows if (r.get("math") or "").strip()]

        self._analyse_page()

        if self.break_idx is not None:
            self._open_with_break()
        elif self.steps and self._is_final(self.steps[-1]):
            self._say(self._chain_summary() + " And your final answer is correct. Well done! 🎉")
            self._finish(already_announced=True)
        else:
            self._open_incomplete()
        if self.phase not in ("check", "done"):
            self.phase = "tutor"

    def _analyse_page(self) -> None:
        """ONE model call does it all: the textbook solution, a verdict for every line, and (if
        needed) the diagnosis, the way back and the first hint. SymPy then re-checks every line it
        can read and overrides the model where they disagree."""
        self.progress("Checking every line and building the correct solution…")
        data = self.llm.json("analyse", P.ANALYSE.format(
            question=self.question_math, error_types=P.ERROR_TYPES,
            student="\n".join(f"S{i+1}: {st.math}" for i, st in enumerate(self.steps)) or "(no lines)"),
            temperature=0.1)

        # --- textbook solution and final answer
        self.reference = []
        for r in (data.get("steps") or [])[:6]:
            m = r.get("math") if isinstance(r, dict) else r
            if m:
                self.reference.append({"math": str(m), "why": r.get("why", "") if isinstance(r, dict) else ""})
        self.final_math = (data.get("final_answer") or {}).get("math") if isinstance(data.get("final_answer"), dict) \
            else data.get("final_answer")
        self.concepts = [data["concept"]] if data.get("concept") else []
        self._fix_final_with_sympy()

        # --- the model's verdict on each line
        by_line = {}
        for item in data.get("lines", []) or []:
            try:
                by_line[int(item.get("line", 0)) - 1] = item
            except (TypeError, ValueError, AttributeError):
                pass
        self.ref_labels = {i: {"match": it.get("match")} for i, it in by_line.items()}

        # --- walk the chain; SymPy has the last word on lines it can read
        self.break_idx, self.photo_anchor = None, -1
        prev = self.q_stmt
        prev_text = self.question_math
        for i, st in enumerate(self.steps):
            st.status, st.route, st.ref_match, st.note = "unchecked", "", None, ""
            item = by_line.get(i, {})
            kind = item.get("kind", "step")
            stmt = parse_statement(st.math, self.mode) if self._sympy_ok() else None
            v = None
            if stmt is not None and prev is not None:
                v = check_step(prev, stmt, self.mode, self.var)
                if v.status == "unknown":
                    v = None
            num = None
            if v is None and not self._sympy_ok():
                num = self._numeric_check(prev_text, st.math)
                if num is not None:
                    stmt, v = num[0], Verdict("valid", "equal", checked_by="sympy")
            if v is None:
                if kind == "note":
                    st.status, st.checked_by = "note", "model"
                    continue
                v = Verdict("valid" if item.get("valid") else "broken", "model_judgement", "", checked_by="model")
            st.stmt, st.checked_by, st.reason = stmt, v.checked_by, v.reason
            st.model_says_final = num[1] if num is not None else bool(item.get("is_final"))
            if v.status == "valid":
                st.status = "valid"
                self.photo_anchor = i
                prev = stmt or prev
                prev_text = st.math
                if self._is_final(st):
                    self.steps = self.steps[: i + 1]
                    break
            else:
                st.status, st.note = "broken", v.detail
                self.break_idx = i
                for later in self.steps[i + 1:]:
                    later.status = "after_break"
                break
        self._label_routes(self.valid_chain())

        # --- diagnosis + first hint from the same call, if the model found the same mistake
        diag = data.get("diagnosis") if isinstance(data.get("diagnosis"), dict) else None
        model_first = data.get("first_mistake")
        same_line = (self.break_idx is not None and model_first == self.break_idx + 1) or \
                    (self.break_idx is None and not model_first)
        self.diag, self.first_hint = None, None
        if diag and same_line:
            bridge = [{"math": str(b.get("math", b)) if isinstance(b, dict) else str(b), "why": ""}
                      for b in diag.get("bridge", []) or [] if b]
            reason = self.steps[self.break_idx].reason if self.break_idx is not None else ""
            self.diag = {
                "error_type": reason if reason in ("lost_solution", "extra_solution") else diag.get("error_type", "other"),
                "what_went_wrong": diag.get("what_went_wrong", ""),
                "concept": diag.get("concept", "") or (self.concepts[0] if self.concepts else ""),
                "bridge": bridge or [dict(r) for r in self.reference],
                "for_line": self.steps[self.break_idx].math if self.break_idx is not None else None,
            }
            self.first_hint = (diag.get("hint") or "").strip() or None

    def _fix_final_with_sympy(self) -> None:
        """Where SymPy can compute the final answer, it overrides the model's."""
        if not self._sympy_ok():
            return
        try:
            if self.mode == "equation":
                sols = _finite_list(solution_set(self.q_stmt, self.var))
                if sols is not None:
                    self.final_math = " or ".join(f"{self.var} = {sp.sstr(v)}" for v in sols) or "no real solution"
            else:
                llm_final = parse_statement(self.final_math or "", "expression")
                if llm_final is None or sp.simplify(llm_final.value - self.q_stmt.value) != 0:
                    self.final_math = sp.sstr(sp.nsimplify(self.q_stmt.value))
        except Exception as e:  # pragma: no cover
            self._log(f"final answer check failed: {e}")

    def _sympy_ok(self) -> bool:
        return self.q_stmt is not None and (self.mode == "expression" or self.var is not None)

    @staticmethod
    def _numeric(text: str) -> Statement | None:
        """A line that is only numbers (e.g. "= 5/4 + 16/3 - 1" or "= 67/12"), or None."""
        st = parse_statement(text or "", "expression")
        if st is None or st.free_symbols():
            return None
        return st

    def _numeric_check(self, prev_text: str, line: str):
        """Even when SymPy can't read the problem (trigonometry, a proof), two number-only lines in a
        row can be compared exactly. Returns (stmt, is_final) if `line` equals the previous line, else None."""
        a, b = self._numeric(prev_text), self._numeric(line)
        if a is None or b is None:
            return None
        try:
            if check_expression_step(a, b).status != "valid":
                return None
        except Exception:
            return None
        final = self._numeric(self.final_math or "")
        is_last = False
        if final is not None:
            try:
                is_last = is_final(b, "expression", None, final, self.final_math)
            except Exception:
                is_last = False
        return b, is_last

    def _check(self, prev_stmt, prev_text: str, line: str) -> tuple[Statement | None, Verdict, str, bool]:
        """Check one line against the previous valid line. Returns (stmt, verdict, kind, model_final)."""
        stmt = parse_statement(line, self.mode) if self._sympy_ok() else None
        if prev_stmt is not None and stmt is not None:
            v = check_step(prev_stmt, stmt, self.mode, self.var)
            if v.status != "unknown":
                return stmt, v, "step", False
        if not self._sympy_ok():
            num = self._numeric_check(prev_text, line)
            if num is not None:  # same value as the previous line: certainly a valid step, no AI call
                return num[0], Verdict("valid", "equal", checked_by="sympy"), "step", num[1]
        # fall back to the model
        data = self.llm.json("judge_step", P.JUDGE_STEP.format(
            question=self.question_math, previous=prev_text, line=line), temperature=0.0)
        kind = data.get("kind", "step")
        status = "valid" if data.get("valid") else "broken"
        v = Verdict(status, "model_judgement", str(data.get("reason", "")), checked_by="model")
        return stmt, v, kind, bool(data.get("is_final_answer"))

    def _build_reference(self) -> None:
        data = {}
        for attempt in range(2):
            data = self.llm.json("reference", P.REFERENCE.format(
                question=self.question_math,
                student="\n".join(f"S{i+1}: {s.math}" for i, s in enumerate(self.steps)) or "(none)"),
                temperature=0.2)
            steps = [s for s in data.get("steps", []) if s.get("math")]
            if self._reference_is_valid(steps) or attempt == 1:
                break
            self._log("reference chain failed the SymPy check; regenerating")
        self.reference = [{"math": s["math"], "why": s.get("why", "")} for s in data.get("steps", []) if s.get("math")]
        self.ref_method = data.get("method", "")
        self.concepts = data.get("concepts", []) or []
        self.final_math = (data.get("final_answer") or {}).get("math")
        # route labels for the photo lines come back in the same call (one model call instead of two)
        self.ref_labels = {}
        for lab in data.get("labels", []) or []:
            try:
                self.ref_labels[int(lab.get("step", 0)) - 1] = lab
            except (TypeError, ValueError):
                pass

        # SymPy has the last word on the final answer where it can compute it.
        if self._sympy_ok():
            try:
                if self.mode == "equation":
                    sols = _finite_list(solution_set(self.q_stmt, self.var))
                    if sols is not None:
                        self.final_math = " or ".join(f"{self.var} = {sp.sstr(v)}" for v in sols) or "no real solution"
                else:
                    llm_final = parse_statement(self.final_math or "", "expression")
                    if llm_final is None or sp.simplify(llm_final.value - self.q_stmt.value) != 0:
                        self.final_math = sp.sstr(sp.nsimplify(self.q_stmt.value))
            except Exception as e:  # pragma: no cover
                self._log(f"final answer check failed: {e}")

    def _reference_is_valid(self, steps: list[dict]) -> bool:
        if not self._sympy_ok() or not steps:
            return True
        prev = self.q_stmt
        for s in steps:
            stmt = parse_statement(s["math"], self.mode)
            if stmt is None:
                continue
            if check_step(prev, stmt, self.mode, self.var).status == "broken":
                return False
            prev = stmt
        return True

    def _judge_whole_chain(self) -> list[tuple[Verdict, str, bool]]:
        """When SymPy can't read the problem (e.g. a proof in words), judge all lines in ONE model
        call instead of one call per line: much faster."""
        data = self.llm.json("judge_chain", P.JUDGE_CHAIN.format(
            question=self.question_math,
            reference=" -> ".join(r["math"] for r in self.reference) or "(not available)",
            student="\n".join(f"S{i+1}: {s.math}" for i, s in enumerate(self.steps))), temperature=0.0)
        by_line = {}
        for item in data.get("lines", []) or []:
            try:
                by_line[int(item.get("line", 0)) - 1] = item
            except (TypeError, ValueError):
                pass
        out = []
        for i in range(len(self.steps)):
            item = by_line.get(i, {})
            kind = item.get("kind", "step")
            status = "valid" if (item.get("valid") or kind == "note") else "broken"
            out.append((Verdict(status, "model_judgement", str(item.get("reason", "")), checked_by="model"),
                        "note" if kind == "note" else "step", bool(item.get("is_final"))))
        return out

    def _walk_photo_chain(self) -> None:
        prev_stmt, prev_text = self.q_stmt, self.question_math
        batch = None if self._sympy_ok() else self._judge_whole_chain()
        for i, st in enumerate(self.steps):
            if batch is not None:
                v, kind, model_final = batch[i]
                stmt = None
            else:
                stmt, v, kind, model_final = self._check(prev_stmt, prev_text, st.math)
            st.stmt, st.checked_by, st.reason, st.model_says_final = stmt, v.checked_by, v.reason, model_final
            if kind == "note":
                st.status = "note"  # "multiply both sides by 5/2": fine, but not a line to check against
                continue
            if v.status == "valid":
                st.status = "valid"
                self.photo_anchor = i
                prev_stmt, prev_text = (stmt or prev_stmt), st.math
                if self._is_final(st):
                    for later in self.steps[i + 1:]:
                        later.status = "after_break"
                        later.note = "after the final answer"
                    self.steps = self.steps[: i + 1]
                    return
            else:
                st.status = "broken"
                st.note = v.detail
                self.break_idx = i
                for later in self.steps[i + 1:]:
                    later.status = "after_break"
                return

    def _is_final(self, st: Step) -> bool:
        if self._sympy_ok() and st.stmt is not None:
            try:
                return is_final(st.stmt, self.mode, self.var, self.q_stmt, self.final_math)
            except Exception:
                return False
        return st.model_says_final

    def _label_routes(self, valid: list[Step]) -> None:
        """Mark each valid step as on the standard road or a valid detour."""
        valid = [s for s in valid if s.status != "note"]
        if not valid:
            return
        ref_c = [compact(r["math"]) for r in self.reference]
        labels = getattr(self, "ref_labels", {})  # from the reference call
        for i, s in enumerate(valid):
            if s.route:
                continue
            lab = labels.get(i)
            m = None
            if lab and str(lab.get("match", "")).strip().upper() == "Q":
                s.route = "on_path"  # just rewrites the question
                continue
            if lab and lab.get("match"):
                mm = re.search(r"\d+", str(lab["match"]))
                m = int(mm.group(0)) - 1 if mm else None
            if m is None and compact(s.math) in ref_c:
                m = ref_c.index(compact(s.math))
            if m is not None and 0 <= m < len(self.reference):
                s.route, s.ref_match = "on_path", m
            else:
                s.route = "detour"
                s.note = (lab or {}).get("note") or "A different route from the textbook method, and it's valid."

    # ------------------------------------------------------------------ diagnosis + bridge
    def _diagnose(self, wrong_line: str | None, checker: str = "") -> None:
        valid = self.valid_chain()
        valid_txt = "\n".join(f"Step {i+1}: {s.math}" for i, s in enumerate(valid)) or "(none yet: only the question)"
        broken_part = f"Wrong line (step {self.target.get('n')}): {wrong_line}" if wrong_line else ""
        task = P.DIAGNOSE_TASK_BROKEN.format(checker=checker or "not equivalent") if wrong_line else P.DIAGNOSE_TASK_NEXT
        anchor_stmt, _, _ = self.anchor()
        data = {}
        for attempt in range(2):
            data = self.llm.json("diagnose", P.DIAGNOSE.format(
                question=self.question_math,
                reference=" -> ".join(r["math"] for r in self.reference),
                final=self.final_math, valid_steps=valid_txt, broken_part=broken_part, task=task,
                error_types=P.ERROR_TYPES), temperature=0.2)
            bridge = [b for b in data.get("bridge", []) if b.get("math")]
            if not bridge:
                continue
            first = parse_statement(bridge[0]["math"], self.mode) if self._sympy_ok() else None
            if anchor_stmt is None or first is None:
                break
            if check_step(anchor_stmt, first, self.mode, self.var).status != "broken":
                break
            self._log("bridge's first line failed the SymPy check; regenerating")
        bridge = [b for b in data.get("bridge", []) if b.get("math")] or [dict(r) for r in self.reference]
        error_type = data.get("error_type", "other")
        if checker in ("lost_solution", "extra_solution"):
            error_type = checker  # SymPy knows this for certain
        self.diag = {
            "error_type": error_type,
            "what_went_wrong": data.get("what_went_wrong", ""),
            "concept": data.get("concept", "") or (self.concepts[0] if self.concepts else ""),
            "bridge": bridge,
            "for_line": wrong_line,
        }

    def _ensure_diag(self) -> None:
        if self.diag is None:
            line = self.target.get("line") if self.target.get("kind") == "fix" else None
            self._diagnose(line, self.target.get("checker", ""))

    # ------------------------------------------------------------------ openings
    def _chain_summary(self) -> str:
        if self.photo_anchor < 0:
            return "I read your working and checked it line by line."
        last = self.photo_anchor + 1
        msg = ("I read your working and checked it line by line. "
               + (f"Steps 1–{last} are correct ✓" if last > 1 else "Step 1 is correct ✓"))
        detours = [i for i, st in enumerate(self.steps[:last]) if st.status == "valid" and st.route == "detour"]
        if detours:
            msg += f" (and in step {detours[0] + 1} you took a different route from the textbook, which is perfectly valid)"
        return msg + "."

    def _open_with_break(self) -> None:
        st = self.steps[self.break_idx]
        self.target = {"kind": "fix", "n": self.break_idx + 1, "line": st.math, "checker": st.reason}
        self.diag = None
        self.hint = HintState.for_break(self.now())
        # writing the same wrong line again later counts as a repeated mistake
        self.hint.last_wrong, self.hint.last_reason = compact(st.math), st.reason
        if self.break_idx == 0:
            self._say("I read your working and checked it line by line. Your working and the correct path "
                      "split right at the first step.")
        else:
            self._say(self._chain_summary() + f" Then, at step {self.break_idx + 1}, your working and the correct path split.")
        self._give_hint(0, "mistake found in the photo")

    def _open_incomplete(self) -> None:
        _, text, _ = self.anchor()
        self.target = {"kind": "next", "n": self.next_step_number(), "line": text, "checker": ""}
        self.diag = None
        self.hint = HintState.for_next_step(self.now())
        if self.steps:
            self._say(self._chain_summary() + " You haven't reached the final answer yet. What's your next step?")
        else:
            self._say("Let's solve this together. What would you write as the first step?")

    # ------------------------------------------------------------------ hints
    def _give_hint(self, level: int, why: str) -> None:
        level = max(0, min(level, REVEAL))
        self.hint.move_to(level, self.now(), why)
        self.max_level = max(self.max_level, level)
        self._log(f"hint level {level} ({LEVELS[level][0]}): {why}")
        if level == REVEAL:
            self._reveal()
            return
        text = self._hint_text(level)
        self.hint_texts.append(text)
        self._say(text, level=level, kind="hint")

    @staticmethod
    def _tidy(text: str) -> str:
        """The AI sees lines labelled S1, S2…; students should read 'step 6', not 'S6'."""
        text = re.sub(r"\b(?:line|step)\s+S(\d+)\b", r"step \1", text, flags=re.I)
        return re.sub(r"\bS(\d+)\b", r"step \1", text)

    def _hint_text(self, level: int) -> str:
        return self._tidy(self._hint_text_raw(level))

    def _hint_text_raw(self, level: int) -> str:
        if level == 0 and self.first_hint:
            text, self.first_hint = self.first_hint, None
            if not leaks_answer(text, 0, REVEAL, self.final_math, self.var_name,
                                (self.diag or {}).get("bridge", [{}])[0].get("math") if self.diag and self.diag.get("bridge") else None,
                                self.question_math) and self._safe_to_show(text):
                return text
        self._ensure_diag()
        d = self.diag
        corrected = d["bridge"][0]["math"] if d["bridge"] else ""
        extra = ""
        for _ in range(3):
            try:
                data = self.llm.json("hint", P.HINT.format(
                    level=level + 1, level_name=LEVELS[level][1], question=self.question_math,
                    working="\n".join(f"Step {i+1}: {s.math}" for i, s in enumerate(self.valid_chain())) or "(no correct steps yet)",
                    n=self.target["n"], line=self.target["line"], error_type=d["error_type"],
                    what_went_wrong=d["what_went_wrong"], concept=d["concept"], corrected=corrected,
                    final=self.final_math, previous_hints=" | ".join(self.hint_texts[-3:]) or "none",
                    language=self.language, extra=extra), temperature=0.5)
                text = str(data.get("hint", "")).strip()
            except LLMError as e:
                self._log(f"hint generation failed: {e}")
                break
            if (text and not leaks_answer(text, level, REVEAL, self.final_math, self.var_name, corrected, self.question_math)
                    and self._safe_to_show(text)):
                return text
            self._log("hint rejected by answer-leak check; regenerating")
            extra = "Your previous attempt revealed too much. Do NOT include the answer or the corrected line."
        return fallback_hint(level, self.target["n"], self.target["line"], d["concept"], corrected)

    def _reveal(self) -> None:
        self._ensure_diag()
        d = self.diag
        if not d["bridge"]:
            d["bridge"] = [{"math": self.final_math or "", "why": "final answer"}]
        corrected = d["bridge"][0]["math"]
        explanation = ""
        try:
            data = self.llm.json("hint", P.HINT.format(
                level=5, level_name=LEVELS[REVEAL][1], question=self.question_math,
                working="\n".join(f"Step {i+1}: {s.math}" for i, s in enumerate(self.valid_chain())) or "(none)",
                n=self.target["n"], line=self.target["line"], error_type=d["error_type"],
                what_went_wrong=d["what_went_wrong"], concept=d["concept"], corrected=corrected,
                final=self.final_math, previous_hints=" | ".join(self.hint_texts[-3:]) or "none",
                language=self.language, extra=""), temperature=0.3)
            explanation = str(data.get("hint", "")).strip()
        except LLMError as e:
            self._log(f"reveal text failed: {e}")
        stmt = parse_statement(corrected, self.mode) if self._sympy_ok() else None
        step = Step(as_written=corrected, math=corrected, source="revealed", status="valid", stmt=stmt,
                    route="on_path", checked_by="sympy" if stmt else "model")
        is_last = self._is_final(step) if stmt is not None else len(d["bridge"]) == 1
        step.model_says_final = is_last
        # the reveal must never hand over the whole answer unless the corrected line IS the answer
        if not explanation or (not is_last and leaks_answer(explanation, 0, REVEAL, self.final_math,
                                                            self.var_name, None, self.question_math)) \
                or not self._safe_to_show(explanation):
            explanation = fallback_hint(REVEAL, self.target["n"], self.target["line"], d["concept"], corrected)
        if corrected not in explanation:
            explanation += f"\n\nCorrected step {self.target['n']}: `{corrected}`"
        self.revealed = True
        self.hint_texts.append(explanation)
        self._say(self._tidy(explanation), level=REVEAL, kind="hint")
        self.cont.append(step)
        d["bridge"] = d["bridge"][1:]
        if is_last:
            self._finish()
        else:
            self._after_progress(praise=None)

    # ------------------------------------------------------------------ student turns
    def tick(self) -> bool:
        """Call regularly. After a long silence, gives ONE gentle nudge (never past the guiding
        question). True if something new was said."""
        if self.phase != "tutor":
            return False
        if self.hint.due_by_time(self.now()):
            self._give_hint(self.hint.level + 1, "long silence: gentle nudge")
            return True
        return False

    def seconds_to_next_hint(self) -> float | None:
        if self.phase != "tutor":
            return None
        return self.hint.seconds_left(self.now())

    def ask_hint(self) -> None:
        if self.phase != "tutor":
            return
        self.messages.append({"role": "student", "text": "I'm stuck 🙋", "level": None, "kind": "stuck"})
        self._give_hint(self.hint.level + 1, "student asked")

    def add_photo(self, image: bytes, mime: str) -> None:
        """The student sends a new photo during the conversation.

        - A whole page (the question is on it, or it has at least as many lines as before) is the
          student's updated working: it REPLACES the old page, is checked again from the top, and
          the map is redrawn. Fixing the mistake moves the student on; the same mistake again moves
          the hints up the ladder.
        - Just a few new lines: each one is checked in order, like a typed line.
        """
        from .vision import transcribe

        if self.phase not in ("tutor", "check"):
            return
        self.messages.append({"role": "student", "text": "📷 Sent a photo of my working", "level": None, "kind": "photo"})
        self.progress("Reading your handwriting…")
        try:
            tr = transcribe(self.llm, image, mime)
        except LLMError as e:
            self._log(f"photo reading failed: {e}")
            self._say("Sorry, I couldn't read that photo just now (the AI service is busy). "
                      "Wait a few seconds and send it again, or type the line instead.")
            return
        self.warnings += tr.get("warnings", [])
        if not tr["ok"]:
            self._say("I couldn't read any working in that photo. Try a clearer, closer photo, or type the line instead.")
            return
        lines = [r for r in tr["steps"] if compact(r["math"]) != compact(self.question_math)]
        if not lines:
            self._say("I read the photo, but I couldn't find any lines of working on it.")
            return

        if self.phase == "check":
            self._say("I read: " + "  →  ".join(f"`{r['as_written']}`" for r in lines))
            self.answer_check(lines[-1]["math"], echo=False)
            return

        whole_page = bool(tr.get("question_text", "").strip()) or len(lines) >= max(2, len(self.steps))
        if whole_page:
            self._recheck_page(image, mime, lines)
            return

        seen = {compact(x.math) for x in self.valid_chain()}
        new = [r for r in lines if compact(r["math"]) not in seen]
        if not new:
            self._say("I read the photo, but I don't see any new lines since last time. "
                      "Write your next step and send it again.")
            return
        self._say("I read: " + "  →  ".join(f"`{r['as_written']}`" for r in new) + ". Checking each line now.")
        for r in new:
            wrong_before = self.wrong_tries
            self.student_says(r["math"], echo=False)
            if self.wrong_tries > wrong_before or self.phase != "tutor":
                break  # stop at the first mistake (later lines build on it) or when finished

    def _recheck_page(self, image: bytes, mime: str, lines: list[dict]) -> None:
        """A corrected page: replace the working, check it again, and react to what changed."""
        old_idx = self.break_idx
        old_hint = self.hint

        self.image, self.mime = image, mime  # the map and the marked photo now show the new page
        self.steps = [Step(as_written=r.get("as_written") or r["math"], math=r["math"], box=r.get("box"),
                           confidence=float(r.get("confidence", 1.0) or 0)) for r in lines]
        self.cont, self.attempts = [], []
        self._say("I read your updated page: " + "  →  ".join(f"`{r['as_written']}`" for r in lines)
                  + ". Checking it again from the top.")
        self._analyse_page()

        if self.break_idx is None:
            if self.steps and self._is_final(self.steps[-1]):
                self._say("Every line is correct now, and so is your final answer. Well done! 🎉")
                self._finish(already_announced=True)
            else:
                self._say(f"Every line is correct now ✓. That fixes step {old_idx + 1}." if old_idx is not None
                          else "Every line is correct ✓.")
                _, text, _ = self.anchor()
                self.target = {"kind": "next", "n": self.next_step_number(), "line": text, "checker": ""}
                self.hint = HintState.for_next_step(self.now())
                self._say("What's your next step?")
            return

        st = self.steps[self.break_idx]
        self.target = {"kind": "fix", "n": self.break_idx + 1, "line": st.math, "checker": st.reason}
        if old_idx is None or self.break_idx > old_idx:
            # progress: the old mistake is fixed, a new one later on
            if old_idx is not None:
                self._say(f"Nice, step {old_idx + 1} is fixed ✓. Now step {self.break_idx + 1} needs a look.")
            self.hint = HintState.for_break(self.now())
            self.hint.last_wrong, self.hint.last_reason = compact(st.math), st.reason
            self._give_hint(0, "new mistake after a corrected photo")
            return
        # same place (or earlier): still stuck, so the next hint is easier
        self.wrong_tries += 1
        self.hint, self.first_hint = old_hint, None
        self._say(f"Not quite yet: step {self.break_idx + 1} still doesn't follow from the line before it.")
        level = self.hint.target_after_wrong(compact(st.math), st.reason)
        self._give_hint(level, "corrected photo still has a mistake")

    def student_says(self, raw: str, echo: bool = True) -> None:
        text = clean_student_text(raw)
        if not text:
            return
        if self.phase == "check":
            self.answer_check(text, echo=echo)
            return
        if self.phase != "tutor":
            return
        if echo:
            self.messages.append({"role": "student", "text": text, "level": None, "kind": "student"})
        if STUCK.match(text):
            self._give_hint(self.hint.level + 1, "student said they are stuck")
            return
        if FRUSTRATED.search(text) and self.hint.level < REVEAL - 1:
            self._say("No worries, this one is tricky. Let me make it a bit easier.")
            self._give_hint(self.hint.level + 1, "student sounds frustrated")
            return
        is_maths = self._sympy_ok() and parse_statement(text, self.mode) is not None
        # Pure maths lines already passed a strict whitelist, so only free text goes to NeMo.
        if looks_like_injection(text) or (not is_maths and not self._input_ok(text)):
            self._say("Let's stay with this problem. I can't hand over the full answer (that wouldn't help you in the exam!). "
                      f"But we're close. Try writing step {self.target['n']}, or press **I'm stuck** for a bigger hint.")
            return

        anchor_stmt, anchor_text, anchor_id = self.anchor()
        try:
            stmt, v, kind, model_final = self._check(anchor_stmt, anchor_text, text)
        except LLMError as e:
            self._log(f"line check failed: {e}")  # full details in the 'Behind the scenes' panel
            self._say("Sorry, I couldn't check that line just now. Please send it again.")
            return

        if kind == "note":
            self._say("Sounds like a plan 👍 Now write the line you get when you do that.")
            return
        if kind != "step":
            self._respond(text)
            return

        if v.status == "valid":
            step = Step(as_written=text, math=text, source="chat", status="valid", stmt=stmt,
                        checked_by=v.checked_by, reason=v.reason, model_says_final=model_final,
                        partial=v.partial)
            self._label_chat_step(step)
            was_fixing = self.target.get("kind") == "fix"
            self.cont.append(step)
            self._advance_bridge(text)
            if self._is_final(step):
                praise = "Yes! ✅ That's the correct final answer. 🎉"
                if step.route == "detour":
                    praise += " You took your own route there, and it works."
                self._say(praise)
                self._finish(already_announced=True)
                return
            if was_fixing:
                praise = f"Yes! ✅ That fixes step {self.target['n']}. Your working is back on track."
            elif v.partial:
                praise = "✅ That's one solution. Are there any others?"
            else:
                praise = "✅ Correct."
            if step.route == "detour" and not v.partial:
                praise += " That's a different route from the textbook one, and it's perfectly valid."
            self._after_progress(praise)
            return

        # wrong attempt
        self.wrong_tries += 1
        self.attempts.append(Step(as_written=text, math=text, source="chat", status="attempt_wrong",
                                  attach=anchor_id, reason=v.reason, checked_by=v.checked_by))
        feedback = {
            "lost_solution": "Not quite. Your new line has fewer solutions than the line before it, so a solution got lost on the way.",
            "extra_solution": "Not quite. Your new line allows a value that doesn't satisfy the line before it.",
        }.get(v.reason, f"Not quite. That line doesn't follow from `{anchor_text}`.")
        self._say(feedback)
        level = self.hint.target_after_wrong(compact(text), v.reason)
        self.target = {"kind": "fix", "n": self.target.get("n", self.next_step_number()),
                       "line": text, "checker": v.reason}
        if self.diag is None or self.diag.get("for_line") != text:
            self.diag = None  # re-diagnose for this new mistake when a hint needs it
        self._give_hint(level, "wrong attempt" + (" (repeated)" if level - max(self.hint.level, 0) > 1 else ""))

    def _label_chat_step(self, step: Step) -> None:
        ref_c = [compact(r["math"]) for r in self.reference]
        bridge_c = [compact(b["math"]) for b in (self.diag or {}).get("bridge", [])]
        c = compact(step.math)
        if c in ref_c:
            step.route, step.ref_match = "on_path", ref_c.index(c)
        elif c in bridge_c:
            step.route = "on_path"
        else:
            step.route = "detour"
            step.note = "A different route from the textbook method, and it's valid."

    def _advance_bridge(self, text: str) -> None:
        if self.diag and self.diag.get("bridge") and compact(self.diag["bridge"][0]["math"]) == compact(text):
            self.diag["bridge"] = self.diag["bridge"][1:]
            self.diag["for_line"] = None
        else:
            self.diag = None  # student went their own way; re-plan from where they are

    def _after_progress(self, praise: str | None) -> None:
        _, text, _ = self.anchor()
        self.target = {"kind": "next", "n": self.next_step_number(), "line": text, "checker": ""}
        # Re-plan the bridge from the new anchor the next time a hint is needed.
        self.diag = None
        self.hint = HintState.for_next_step(self.now())
        msg = praise if praise and praise.endswith("?") else (praise + " " if praise else "") + "What's your next step?"
        self._say(msg)

    def _respond(self, message: str) -> None:
        self._ensure_diag()
        try:
            data = self.llm.json("respond", P.RESPOND.format(
                question=self.question_math, n=self.target["n"], line=self.target["line"],
                what_went_wrong=self.diag["what_went_wrong"], concept=self.diag["concept"],
                level_name=LEVELS[max(self.hint.level, 0)][1], message=message,
                language=self.language, final=self.final_math), temperature=0.5)
            reply = str(data.get("reply", "")).strip()
        except LLMError:
            reply = ""
        corrected = self.diag["bridge"][0]["math"] if self.diag["bridge"] else None
        if not reply or leaks_answer(reply, 0, REVEAL, self.final_math, self.var_name, corrected, self.question_math) \
                or not self._safe_to_show(reply):
            reply = "Good question. Look at the last hint again and try writing the line, or press **I'm stuck** for a bigger hint."
        self._say(self._tidy(reply))

    # ------------------------------------------------------------------ finish + check question
    def _finish(self, already_announced: bool = False) -> None:
        if not already_announced:
            self._say("That's the correct final answer. 🎉")
        needs_check = self.revealed or self.max_level >= 3
        if needs_check:
            self._make_check_question()
        if self.check:
            self.phase = "check"
            self._say("You needed some help on this one, so here's one quick check to make sure it stuck. "
                      f"No hints this time:\n\n**{self.check['question_text']}**\n\nType your final answer.")
        else:
            self.phase = "done"

    def _make_check_question(self) -> None:
        self._ensure_diag()
        try:
            data = self.llm.json("check_question", P.CHECK_QUESTION.format(
                what_went_wrong=self.diag["what_went_wrong"], concept=self.diag["concept"],
                question=self.question_math), temperature=0.7)
        except LLMError as e:
            self._log(f"check question failed: {e}")
            return
        q_math = strip_command(data.get("question_math") or data.get("question_text") or "")
        if not q_math:
            return
        mode = question_mode(q_math)
        q_stmt = parse_statement(q_math, mode)
        var = pick_variable(q_stmt) if (q_stmt is not None and mode == "equation") else None
        answer = data.get("answer_math", "")
        try:
            if q_stmt is not None and mode == "equation" and var is not None:
                sols = _finite_list(solution_set(q_stmt, var))
                if sols is not None:
                    answer = " or ".join(f"{var} = {sp.sstr(v)}" for v in sols)
            elif q_stmt is not None and mode == "expression":
                answer = sp.sstr(sp.nsimplify(q_stmt.value))
        except Exception:
            pass
        self.check = {"question_text": data.get("question_text") or q_math, "question_math": q_math,
                      "answer_math": answer, "mode": mode, "var": var, "q_stmt": q_stmt}

    def answer_check(self, text: str, echo: bool = True) -> None:
        if echo:
            self.messages.append({"role": "student", "text": text, "level": None, "kind": "student"})
        c = self.check
        ok = False
        stmt = parse_statement(text, c["mode"]) if c["q_stmt"] is not None else None
        if stmt is not None:
            try:
                ok = is_final(stmt, c["mode"], c["var"], c["q_stmt"], c["answer_math"])
            except Exception:
                ok = False
        else:
            try:
                data = self.llm.json("judge_step", P.JUDGE_STEP.format(
                    question=c["question_math"], previous=c["question_math"], line=text), temperature=0.0)
                ok = bool(data.get("valid")) and bool(data.get("is_final_answer"))
            except LLMError:
                ok = compact(text) == compact(c["answer_math"])
        self.check_passed = ok
        if ok:
            self._say("✅ Spot on, and with no hints. The idea has stuck. Great work today! 🎉")
        else:
            self._say(f"Not quite. The answer is `{c['answer_math']}`. Compare it with your working, and look at "
                      f"the rule we used: **{(self.diag or {}).get('concept', '')}**. It's worth one more practice "
                      "question like this tomorrow.")
        self.phase = "done"

    # ------------------------------------------------------------------ summary
    def summary(self) -> dict:
        return {
            "hint levels used": self.max_level + 1,
            "wrong attempts": self.wrong_tries,
            "corrected step shown": self.revealed,
            "check question": None if self.check_passed is None else ("passed" if self.check_passed else "missed"),
            "different-but-valid steps": sum(1 for s in self.valid_chain() if s.route == "detour"),
        }
