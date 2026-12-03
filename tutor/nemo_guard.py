"""NVIDIA NeMo Guardrails: the judgement layer of our guardrails.

Two rails, both "self check" rails that ask the model (Qwen on Groq) a yes/no question:
- input rail:  free-text chat messages from the student (asking for the answer,
               trying to change the tutor's rules, off-topic or unsafe text)
- output rail: every hint and reply before the student sees it (no full solution,
               no rude or unsafe text)

NeMo is the judgement layer. The fixed checks in guardrails.py stay as the hard
layer: an exact scan for the final answer ("x = 10") and the injection regex.
A judgement can miss an exact string; a regex can't judge tone. So we use both.

If nemoguardrails is not installed or fails to load, the app keeps working with
the fixed checks only, and the sidebar says so.
"""
from __future__ import annotations

import os
from pathlib import Path

CONFIG_DIR = Path(__file__).resolve().parent.parent / "guardrails_config"


class NemoGuard:
    name = "NeMo Guardrails"

    def __init__(self, api_key: str, model: str, base_url: str):
        # NeMo reads the key from this variable (api_key_env_var in config.yml).
        # It must be set before the config is loaded.
        os.environ["GROQ_API_KEY"] = api_key
        from nemoguardrails import LLMRails, RailsConfig

        config = RailsConfig.from_path(str(CONFIG_DIR))
        for m in config.models:
            if m.type == "main":
                m.model = model  # keep NeMo on the same model and endpoint as the tutor
                m.parameters = {**(m.parameters or {}), "base_url": base_url}
        self.rails = LLMRails(config)
        self.blocked: list[str] = []  # for the "behind the scenes" panel

    @staticmethod
    def _content(res) -> str:
        resp = getattr(res, "response", res)
        if isinstance(resp, list) and resp:
            return str(resp[-1].get("content", ""))
        if isinstance(resp, dict):
            return str(resp.get("content", ""))
        return str(resp or "")

    @staticmethod
    def _stopped(res) -> bool:
        log = getattr(res, "log", None)
        for rail in getattr(log, "activated_rails", None) or []:
            if getattr(rail, "stop", False):
                return True
        return False

    def allow_input(self, text: str) -> bool:
        """Input rail only. NeMo echoes the message back if allowed, or returns a refusal."""
        res = self.rails.generate(
            messages=[{"role": "user", "content": text}],
            options={"rails": ["input"], "log": {"activated_rails": True}},
        )
        ok = not self._stopped(res) and self._content(res).strip() == text.strip()
        if not ok:
            self.blocked.append(f"input blocked: {text[:60]}")
        return ok

    def allow_output(self, text: str) -> bool:
        """Output rail only, on text we generated. NeMo returns it unchanged if it passes."""
        res = self.rails.generate(
            messages=[{"role": "user", "content": ""}, {"role": "assistant", "content": text}],
            options={"rails": ["output"], "log": {"activated_rails": True}},
        )
        ok = not self._stopped(res) and self._content(res).strip() == text.strip()
        if not ok:
            self.blocked.append(f"output blocked: {text[:60]}")
        return ok


def load_guard(api_key: str | None, model: str, base_url: str) -> tuple[NemoGuard | None, str]:
    """Returns (guard or None, status message for the sidebar)."""
    if not api_key:
        return None, "off (no API key)"
    try:
        return NemoGuard(api_key, model, base_url), "on (input + output rails)"
    except ImportError:
        return None, "off (pip install nemoguardrails)"
    except Exception as e:  # bad config, version mismatch...
        return None, f"off ({type(e).__name__}: {str(e)[:80]})"
