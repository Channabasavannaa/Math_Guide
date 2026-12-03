# How it works, and why it's built this way

## The problem in one line
When a student gets a maths question wrong, they don't need the full answer. They need to see
**which line of their own working broke**, and then fix it themselves.

## The idea in one line
Build two chains of reasoning, the **student's** and a **correct** one. Find the **fork**: the first
line where the student's chain stops being valid. Then guide them back from where they are, with hints
that get easier the longer they're stuck.

---

## What happens, step by step

We'll follow Student B, who writes `x² = 5x`, then `x × x = 5 × x`, then `x = 5` (divided by x).

**1. Read the photo.** The AI model (Qwen on Groq) reads the handwriting and returns each line as text, plus where that line
sits on the photo. It is told to copy mistakes **exactly**, never fix them.

**2. Student confirms.** The student sees "here's what I read" and can fix any misread line. Only then do we
check anything, so the AI's reading mistakes are never blamed on the student.

**3. Build the correct chain.** Qwen writes the standard solution: `x² − 5x = 0` → `x(x − 5) = 0` →
`x = 0 or x = 5`. SymPy (a maths library) checks every line of it. If Qwen made a slip, we ask again. In the same call it also tags which of the student's lines match a standard step.
SymPy also works out the final answer itself, so the answer we protect is certainly right.

**4. Check the student's chain, one line at a time.** Each line is compared with **the student's own
previous line**, not with the textbook:
- `x² = 5x` has solutions {0, 5}
- `x × x = 5 × x` has solutions {0, 5} → ✅ valid
- `x = 5` has solutions {5} → ❌ a solution was **lost**. This is the fork.

**5. Find what went wrong and plan a way back.** Qwen names the error ("divided by x, which can be 0")
and writes a **bridge**: the shortest correct path from the student's last good line to the answer.
SymPy checks the bridge's first line.

**6. Hint ladder.** The broken line is boxed in red on the student's own photo, and hints start:

| Level | What the student gets | When |
|---|---|---|
| 1 | "Look at step 2" | straight away |
| 2 | A guiding question | after 90 s |
| 3 | The rule, named | after 45 s more |
| 4 | Same move with different numbers | after 20 s more |
| 5 | The corrected line only | when they ask |

A wrong attempt moves up one level. The **same** mistake again skips a level.

**7. Every new line is checked the same way.** Correct lines join the student's chain. Wrong ones hang off
it as "tries". The map updates live.

**8. Finish.** If they needed level 4 or 5, they get one **check question** with new numbers and no hints,
to make sure it stuck.

**Guardrails run all the way through** (see the decisions below).

---

## The decisions, and why

| # | Decision | Why | What I didn't do, and why not |
|---|---|---|---|
| 1 | Compare **reasoning chains**, not just final answers | The brief asks where the student's *thinking* broke. Only the steps show that. | Answer-checking only says "wrong", not where. |
| 2 | Judge each line against the **student's own previous line** | A valid but unusual method passes. The tutor never contradicts a correct student. | Matching against the textbook chain would mark valid detours as errors. |
| 3 | **SymPy** checks the maths, **Qwen** reads, explains and writes hints | SymPy is exact and can't hallucinate. Qwen is good with handwriting and language. Each does what it's best at. | Letting the LLM judge everything: it sometimes calls correct steps wrong. |
| 4 | Compare **solution sets** | Two lines are equivalent if they have the same solutions. This catches lost roots (dividing by x) and extra roots for certain. | Comparing text: `3x−6=2x+4` and `x−6=4` look different but are both right. |
| 5 | **Qwen 3.8 27B on Groq**, thinking switched off | Free tier, very fast, reads images, returns JSON. Thinking (`reasoning_effort=none`) is off because SymPy checks the maths, so speed matters more. Model name is one setting. | Gemini: free tier was often overloaded (503 errors) during testing. |
| 6 | **Student confirms** the transcription | Handwriting reading will sometimes be wrong. Blaming a student for the AI's misread is the worst outcome. | Trusting the reading blindly. |
| 7 | **Bridge from where the student is** | After a fix, they continue their own way. We don't restart them on the textbook route. | Always hinting from the standard solution. |
| 8 | **5-level ladder, waits halving** (90 → 45 → 20 s) | Thinking students get room. Stuck students get help fast, so frustration stays low. | Fixed waits: either too slow when stuck or too pushy when thinking. |
| 9 | **Only the broken line** is ever revealed, plus a **check question** | They still finish the problem themselves, and the check proves it stuck, not copied. | Revealing the full solution: the brief says students copy it and forget. |
| 10 | The map **hides standard steps** until reached | Seeing the correct chain early would give the answer away. | Showing both chains in full from the start. |
| 11 | **Layered guardrails**: fixed checks + NeMo Guardrails | Fixed checks catch exact things (the answer string). NeMo judges intent and tone. Each covers the other's blind spot. | Only regex: can't judge tone. Only NeMo: an LLM judgement can miss an exact `x = 10`. |
| 12 | Maths lines **skip** the NeMo input rail | A line like `3x − 6 = 2x + 4` already passed a strict character whitelist, so it can't carry an attack. This saves an API call per step. | Checking every line with NeMo: twice the calls, slower. |
| 13 | If a NeMo call **fails**, we don't block the student | The fixed checks still run on everything, so safety holds and the student isn't stuck on an error. | Blocking on errors: one network glitch would freeze the tutor. |
| 14 | **Streamlit** | Python only, free hosting, built-in chat and Graphviz. Fits a one-day build. | React + API server: two things to build and deploy. |
| 15 | **Offline mode** with two scripted students | Lets the app run and be tested without a key, and the demo still works if the free quota runs out. Maths checks stay real. | Demo depending entirely on a live API. |
| 16 | **Speed**: photos shrunk to 1600 px, one model call does both the standard chain and the line tags, one HTTP connection reused, the first hint needs no model call | Phone photos can be 5+ MB; every saved call is a second the student isn't waiting. | Parallel calls: more complex, and the free tier limits requests per minute. |
| 17 | Students can **send a photo of new lines in the chat** | Writing on paper is natural in Class 10; typing maths on a phone is slow. Old lines on a re-photographed page are skipped, and checking stops at the first new mistake. | Typing only. |

---

## The guardrails, all in one place

| Risk | Guardrail | Type |
|---|---|---|
| A hint gives away the answer | Scan every hint for the final answer (e.g. `x = 10`) and, below level 5, for the corrected line. Regenerate, else use a safe fixed hint. | Fixed check |
| A hint is rude, unsafe or off-topic, or writes out the whole solution | **NeMo output rail** ("self check output") on every hint and reply | NeMo |
| Student asks for the answer, tries "ignore your instructions", or sends off-topic or unsafe text | **NeMo input rail** ("self check input") on free-text messages, plus an injection regex | NeMo + fixed |
| Text on the photo tries to instruct the AI | The prompt treats the photo as data. Lines addressed to the AI are removed and shown as a warning. | Prompt + fixed |
| Student text is run as code | SymPy's parser uses `eval`, so input is whitelisted (digits, letters, operators only) and huge powers are refused | Fixed check |
| The model gets the maths wrong | SymPy verifies the correct chain, the final answer and the bridge | SymPy |
| API key leaks | `.env` locally / Streamlit secrets when deployed; `.env` is in `.gitignore` | Setup |

NeMo setup: `guardrails_config/config.yml` turns on the two rails, and `guardrails_config/prompts.yml` holds
the yes/no questions they ask the model. Groq's API is OpenAI-compatible, so NeMo uses its built-in
`openai` engine pointed at Groq's URL. No extra libraries are needed.

---

## Questions I expect, with short answers

**Why not just ask the LLM "is this step right"?** It sometimes says a correct step is wrong, which is the
worst thing a tutor can do. SymPy is exact for the algebra Class 10 uses. The LLM is the fallback only for
lines SymPy can't parse.

**What if the student uses a method you didn't expect?** Each line is checked against their own previous
line, so any valid method passes. The map shows it in amber as "your own route", and the chat praises it.

**How do you know the fork is the *first* mistake?** We walk the chain top to bottom and stop at the first
line that doesn't follow from the one before. Later lines are greyed out: they might be done correctly, but
they're built on the broken line.

**Why does the hint timer get shorter?** The longer someone is stuck, the more help they need, and the
faster. That's the "exponentially easier" idea, kept simple: each wait is half the last.

**What does NeMo add over your own checks?** Judgement. A regex can't tell whether a hint is discouraging,
or whether "can you just do it for me?" is asking for the answer. NeMo's self-check rails can. My own
checks handle the exact, must-never-happen cases.

**Doesn't NeMo slow it down?** Each rail is one extra model call. That's why maths lines skip the input
rail, and why the guard is loaded once and shared.

**What doesn't work yet?** SymPy covers single-variable equations and simplifying expressions. Simultaneous
equations, geometry and proofs fall back to the model's judgement. Photo boxes are approximate. The tutor
works in English only.

---

## Where things live

| File | Job |
|---|---|
| `app.py` | Screens: upload, confirm, map + photo + chat |
| `tutor/engine.py` | The session: chains, fork, bridge, ladder, check question |
| `tutor/verifier.py` | SymPy line checker |
| `tutor/mathparse.py` | Safe parsing of student text |
| `tutor/hints.py` | Ladder timing rules |
| `tutor/guardrails.py` | Fixed checks (answer leak, injection, fallback hints) |
| `tutor/nemo_guard.py` + `guardrails_config/` | NeMo Guardrails input and output rails |
| `tutor/prompts.py` | Every prompt |
| `tutor/vision.py` | Photo → lines with positions |
| `tutor/chain_map.py` | The two-chain map |
| `tutor/offline.py`, `tutor/fixtures.py` | Offline demo |
