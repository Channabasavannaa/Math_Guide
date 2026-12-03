"""Offline mode: scripted model answers for the two sample photos.

This lets you run and test the whole app without an API key or internet
(and record the demo even if the free-tier quota runs out). The maths checking
(SymPy), the hint ladder, the timers and the guardrails are all real in this
mode. Only the model's text is pre-written. The app labels this mode clearly.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from .llm import LLM, LLMError
from .mathparse import compact

SAMPLES_DIR = Path(__file__).resolve().parent.parent / "samples"

from .fixtures import FIXTURES  # noqa: E402


def sample_path(key: str) -> Path:
    return SAMPLES_DIR / f"{key}.png"


def load_sample(key: str) -> bytes:
    return sample_path(key).read_bytes()


class OfflineLLM(LLM):
    name = "Offline demo (scripted model text, real maths checking)"

    def __init__(self):
        self.by_hash = {}
        for key in FIXTURES:
            p = sample_path(key)
            if p.exists():
                self.by_hash[hashlib.sha256(p.read_bytes()).hexdigest()] = key
        self.current: str | None = None

    def _boxes(self, key: str) -> list:
        p = SAMPLES_DIR / f"{key}.json"
        if p.exists():
            return json.loads(p.read_text()).get("boxes", [])
        return []

    def _fixture_for(self, prompt: str) -> dict | None:
        for key, fx in FIXTURES.items():
            if compact(fx["question"]["math"]) in compact(prompt):
                self.current = key
                return fx
        return FIXTURES.get(self.current) if self.current else None

    def json(self, task, prompt, image=None, mime="image/png", temperature=0.3):
        if task == "transcribe":
            key = self.by_hash.get(hashlib.sha256(image or b"").hexdigest())
            if not key:
                return {"is_math_attempt": False,
                        "problem": "Offline mode can only read the two sample photos. Add a GROQ_API_KEY to read your own photo.",
                        "steps": []}
            self.current = key
            fx = FIXTURES[key]
            boxes = self._boxes(key)
            steps = []
            for i, s in enumerate(fx["steps"]):
                steps.append({**s, "confidence": 0.95, "box_2d": boxes[i] if i < len(boxes) else None})
            return {"is_math_attempt": True, "problem": "", "question": fx["question"], "steps": steps,
                    "language_of_page": "English", "messages_to_ai": []}

        fx = self._fixture_for(prompt)
        if fx is None:
            raise LLMError("offline mode has no script for this problem")

        if task == "reference":
            # lines that only rewrite the question count as on the road; the app compares the
            # rest with the standard method itself
            rest = {compact(x) for x in fx.get("restatements", [])}
            lines = re.findall(r"^S(\d+): (.+)$", prompt, re.M)
            labels = [{"step": int(n), "match": "Q"} for n, line in lines if compact(line) in rest]
            return {**fx["reference"], "labels": labels}
        if task == "diagnose":
            return {**fx["diagnose"], "bridge": self._bridge(fx, prompt)}
        if task == "hint":
            level = int(re.search(r"level (\d) of 5", prompt).group(1))
            return {"hint": fx["hints"].get(level, "Look at that line again carefully.")}
        if task == "respond":
            return {"reply": "Good question! Have another look at the last hint and try writing that line again."}
        if task == "check_question":
            return fx["check"]
        if task == "judge_step":
            line = re.search(r"<student_message>\s*(.*?)\s*</student_message>", prompt, re.S)
            text = line.group(1) if line else ""
            if "?" in text or len(re.findall(r"[a-zA-Z]{3,}", text)) >= 2:
                return {"kind": "question", "valid": False, "is_final_answer": False, "reason": "a question"}
            return {"kind": "step", "valid": False, "is_final_answer": False, "reason": "could not verify"}
        raise LLMError(f"offline mode has no script for task '{task}'")

    @staticmethod
    def _bridge(fx: dict, prompt: str) -> list:
        """Continue from the student's last valid line along the standard method."""
        ref = fx["reference"]["steps"]
        valid = re.findall(r"^Step \d+: (.+)$", prompt.split("</student_work>")[0], re.M)
        if not valid:
            return list(ref)
        last = compact(valid[-1])
        for i, r in enumerate(ref):
            if compact(r["math"]) == last:
                return ref[i + 1:] or ref[-1:]
        if last in {compact(x) for x in fx.get("restatements", [])}:
            return list(ref)
        return ref[-1:]  # student is on their own route: head for the answer
