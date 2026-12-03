"""Settings. Secrets come from environment variables, a local .env file,
or Streamlit secrets when deployed. Nothing secret lives in the code."""
from __future__ import annotations

import os

try:
    from dotenv import load_dotenv

    load_dotenv()
except Exception:  # python-dotenv is optional
    pass


def get_setting(name: str, default: str | None = None) -> str | None:
    value = os.getenv(name)
    if value:
        return value
    try:
        import streamlit as st

        if name in st.secrets:
            return str(st.secrets[name])
    except Exception:
        pass
    return default


# The AI model: Qwen on Groq (free tier, fast, reads images).
GROQ_API_KEY = get_setting("GROQ_API_KEY")
BASE_URL = get_setting("TUTOR_BASE_URL", "https://api.groq.com/openai/v1")
MODEL_NAME = get_setting("TUTOR_MODEL", "qwen/qwen3.8-27b")          # reads photos
# Text-only tasks (hints, checking, the standard solution). Same model by default. If Qwen's
# per-minute limit is too tight, set TUTOR_TEXT_MODEL=openai/gpt-oss-20b to spread the load.
TEXT_MODEL = get_setting("TUTOR_TEXT_MODEL", MODEL_NAME)
# "none" switches off the model's step-by-step thinking: much faster, and SymPy checks the maths anyway.
REASONING_EFFORT = get_setting("TUTOR_REASONING_EFFORT", "none")

# Photos are shrunk to this many pixels on the longest side before upload (faster, cheaper).
MAX_IMAGE_SIDE = 1600

# Hints are driven by frustration, not by the clock:
# - every wrong attempt unlocks the next hint; a repeated mistake (or the 3rd wrong try
#   on the same line) skips a level;
# - "I'm stuck" or a frustrated message ("idk", "this is confusing") also unlocks the next hint;
# - silence only ever brings ONE gentle nudge, and never past the guiding question.
IDLE_NUDGE_SECONDS = 120
TIME_MAX_LEVEL = 1          # 0 = point at the line, 1 = guiding question
# When the student is mid-way with no mistake, wait this long before the first nudge.
NEXT_STEP_FIRST_WAIT = 120
