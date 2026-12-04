# Find the Mistake: an AI maths tutor that follows your reasoning

When a student gets a maths problem wrong, the answer key just says "wrong". A good teacher does
something better: they look at the notebook and point at **the exact line** where things went off track.

This app does that. A Class 10 student uploads a photo of their working. The tutor reads it, checks it
line by line, finds where their thinking broke, and helps them fix it themselves. It never just hands
over the solution.

🎥 **Demo video:**  [seekhomathtutor.streamlit.app.demo](https://drive.google.com/file/d/1GbayR4jpAZcnIm8OWvy0Yfl7MOthMKqJ/view?usp=sharing)
🌐 **Live app:** [seekhomathtutor.streamlit.app](https://mathguide-m9t9ak7ctojr9cshlrzcau.streamlit.app/)

---

## How it works

1. **Upload a photo** of the question and your working.
2. **Check what it read.** The AI copies your lines exactly, mistakes included. You fix anything it
   misread before it checks your maths.
3. **See the map.** Your working sits next to the correct way. Correct lines turn green, a different
   but valid method shows in amber, and the first wrong line is marked in red, on the map and on your photo.
4. **Fix it with hints.** Type the line again, or send a new photo of your corrected page.
5. **Finish.** If you needed a lot of help, you get one quick practice question to make sure it stuck.

## The hints get easier as you struggle

| Level | What you get |
|---|---|
| 1 | A pointer to the line |
| 2 | A guiding question |
| 3 | The rule, named |
| 4 | A similar example with different numbers |
| 5 | The corrected line only (never the full solution) |

New hints come when you **get it wrong**, **press "I'm stuck"**, or **sound frustrated** ("idk", "this
is confusing"). Making the same mistake twice skips a level. If you're quietly thinking, it leaves you alone.

## What makes it different

- **It checks your reasoning, not just your answer.** Each line is checked against *your own* previous line,
  so any correct method is accepted, even one that isn't in the textbook.
- **Maths is checked exactly.** Algebra and plain arithmetic are verified with SymPy, a maths library,
  so a correct line is never marked wrong by an AI's guess. Proofs and trigonometry steps are judged by the AI.
- **It never gives the answer away.** Every hint is scanned for the final answer before you see it.

## Safety

- **NVIDIA NeMo Guardrails** checks what students type (no "just give me the answer", no off-topic or
  unsafe messages) and every hint before it's shown.
- **Fixed checks** catch the answer leaking, instructions hidden in the photo, and unsafe input to the
  maths parser.
- **No keys in the code.** Your API key lives in `.env`, which is never committed.

## Run it yourself

Needs Python 3.11+ and a free Groq key from [console.groq.com/keys](https://console.groq.com/keys).

```bash
git clone <this repo> && cd seekho-tutor
python -m venv .venv
.venv\Scripts\activate          # Mac/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env            # then add your GROQ_API_KEY
python selftest.py              # quick check that everything works
streamlit run app.py
```

No key? Pick **Offline demo** in the sidebar to try two sample students.

**Deploy free:** push to GitHub, create an app on [share.streamlit.io](https://share.streamlit.io)
with `app.py`, choose Python 3.12, and add `GROQ_API_KEY` under Secrets.

## Built with

[Streamlit](https://streamlit.io) · [Groq](https://groq.com) running Qwen 3.8 27B (reads handwriting,
writes hints) · [SymPy](https://www.sympy.org) (exact maths checks) ·
[NVIDIA NeMo Guardrails](https://github.com/NVIDIA-NeMo/Guardrails) · Pillow · Requests

## Limitations

- SymPy checks algebra and arithmetic. Trigonometry, geometry and proofs are judged by the AI, so they
  can occasionally vary.
- The red box on your photo is approximate.
- English only for now.
- Groq's free tier has per-minute limits, so the app sometimes pauses for a few seconds and tells you why.

AI coding tools were used to help build this project.
