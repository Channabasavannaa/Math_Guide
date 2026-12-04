"""Model access. Everything goes through LLM.json(task, prompt, image=None),
so the provider can be swapped (or replaced by the offline script) by
changing one class."""
from __future__ import annotations

import base64
import json
import re
import time

from .prompts import SYSTEM


class LLMError(RuntimeError):
    pass


def parse_json(text: str) -> dict:
    text = (text or "").strip()
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()  # just in case reasoning leaks through
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.S)
        if not m:
            raise LLMError("Model did not return JSON")
        try:
            data = json.loads(m.group(0))
        except json.JSONDecodeError as e:
            raise LLMError(f"Model returned broken JSON: {e}")
    if not isinstance(data, dict):
        raise LLMError("Model returned JSON that is not an object")
    return data


class LLM:
    name = "base"
    notes: list[str] = []

    def json(self, task: str, prompt: str, image: bytes | None = None, mime: str = "image/png",
             temperature: float = 0.3) -> dict:
        raise NotImplementedError


# Most tokens each task may write. Groq's free tier can cap output at ~1,000 tokens per minute, and a
# request that doesn't set a limit asks for the model's maximum, which is rejected at once.
MAX_TOKENS = {
    "transcribe": 900, "reference": 600, "analyse": 950, "judge_chain": 500, "diagnose": 450,
    "judge_step": 300, "hint": 300, "respond": 250, "check_question": 250,
}


class GroqLLM(LLM):
    """Groq's OpenAI-compatible chat API (works with any OpenAI-compatible provider).

    Speed choices:
    - reasoning switched off (reasoning_effort="none"): no long thinking before each answer;
    - JSON mode, so replies parse first time;
    - one HTTP session reused for every call (no new connection each time).
    - each task asks for only as many output tokens as it needs (MAX_TOKENS);
    - photo reading uses the vision model; text-only tasks can use a different model (TEXT_MODEL).
    Reliability: a rate limit (429) waits as long as Groq's retry-after header says (max 30s);
    a busy server (5xx) is retried after 2s, then 4s.
    """

    WAITS = (2, 4, 8)

    def __init__(self, api_key: str, model: str, base_url: str, reasoning_effort: str | None = "none",
                 text_model: str | None = None):
        if not api_key:
            raise LLMError("No GROQ_API_KEY set. Add it to .env or Streamlit secrets, or use offline mode.")
        import requests

        self.http = requests.Session()
        self.http.headers["Authorization"] = f"Bearer {api_key}"
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.model = model
        self.text_model = text_model or model
        self.name = f"Groq ({model})" + (f" + {self.text_model} for text" if self.text_model != model else "")
        self.reasoning_effort = reasoning_effort
        self.no_reasoning_params: set[str] = set()  # models that rejected the reasoning settings
        self.json_mode = True
        self.notes: list[str] = []
        self.on_wait = None  # the app sets this to show "waiting Ns" while rate-limited

    def json(self, task, prompt, image=None, mime="image/png", temperature=0.3):
        import requests

        content = [{"type": "text", "text": prompt}]
        if image is not None:
            b64 = base64.b64encode(image).decode()
            content.insert(0, {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}})
        model = self.model if image is not None else self.text_model
        effort = self.reasoning_effort
        if effort == "none" and model.startswith("openai/gpt-oss"):
            effort = "low"  # gpt-oss can't switch reasoning off; "low" is its fastest
        budget = MAX_TOKENS.get(task, 400)
        if model.startswith("openai/gpt-oss"):
            budget = min(budget * 2, 1000)  # its (hidden) reasoning also uses output tokens
        last_err = None
        json_mode = self.json_mode   # may be switched off for this call only
        bad_json = 0
        for attempt in range(len(self.WAITS) + 3):
            body = {"model": model, "temperature": temperature,
                    "max_completion_tokens": budget,
                    "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": content}]}
            if json_mode:
                body["response_format"] = {"type": "json_object"}
            if effort and model not in self.no_reasoning_params:
                body["reasoning_effort"] = effort
                body["reasoning_format"] = "hidden"  # required with JSON mode; we never show reasoning
            t0 = time.time()
            try:
                r = self.http.post(self.url, json=body, timeout=60)
            except requests.RequestException as e:
                last_err = e
                continue
            if r.status_code == 200:
                try:
                    data = parse_json(r.json()["choices"][0]["message"]["content"])
                    self.notes.append(f"{task}: {time.time() - t0:.1f}s")
                    return data
                except (LLMError, KeyError, IndexError, ValueError) as e:
                    last_err = e
                    try:
                        if r.json()["choices"][0].get("finish_reason") == "length":
                            last_err = LLMError(f"{task}: answer was cut off at {MAX_TOKENS.get(task, 400)} tokens")
                    except Exception:
                        pass
                    continue
            last_err = f"{r.status_code} {r.text[:200]}"
            text = r.text.lower()
            if r.status_code == 400 and "reasoning" in text and model not in self.no_reasoning_params:
                self.no_reasoning_params.add(model)  # this model doesn't take the reasoning settings
                continue
            if r.status_code == 400 and self.json_mode and "response_format" in text:
                self.json_mode = json_mode = False  # the prompt still asks for JSON
                continue
            if r.status_code == 400 and ("json_validate_failed" in text or "failed to generate json" in text):
                # Groq rejected the model's reply as broken JSON. Retry once as is, then once
                # without Groq's JSON check (our own parser can often repair the reply).
                bad_json += 1
                self.notes.append(f"{task}: model wrote broken JSON, retrying ({bad_json})")
                if bad_json >= 2:
                    json_mode = False
                if bad_json <= 3:
                    continue
            if r.status_code == 429 and attempt < len(self.WAITS):
                try:
                    wait = float(r.headers.get("retry-after", "")) + 0.5
                except ValueError:
                    wait = self.WAITS[attempt] * 2
                wait = min(max(wait, 1.0), 30.0)
                self.notes.append(f"{task}: Groq rate limit, waiting {wait:.0f}s")
                if self.on_wait:
                    try:
                        self.on_wait(wait)
                    except Exception:
                        pass
                time.sleep(wait)
                continue
            if r.status_code in (500, 502, 503, 504) and attempt < len(self.WAITS):
                self.notes.append(f"{task}: server busy ({r.status_code}), retrying in {self.WAITS[attempt]}s")
                time.sleep(self.WAITS[attempt])
                continue
            break
        raise LLMError(f"{task}: {last_err}")
