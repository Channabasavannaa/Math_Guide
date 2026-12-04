"""Seekho AI maths tutor: find where the student's reasoning forked from a correct path.

Run:  streamlit run app.py
"""
from __future__ import annotations

import streamlit as st

from tutor.annotate import highlight
from tutor.chain_map import build_dot
from tutor.config import (BASE_URL, GROQ_API_KEY, IDLE_NUDGE_SECONDS, MODEL_NAME, REASONING_EFFORT,
                          TEXT_MODEL)
from tutor.engine import TutorSession
from tutor.fixtures import FIXTURES
from tutor.hints import LEVELS, REVEAL
from tutor.llm import GroqLLM, LLMError
from tutor.nemo_guard import load_guard
from tutor.offline import OfflineLLM, load_sample

st.set_page_config(page_title="Seekho Maths Tutor", page_icon="🧭", layout="wide")

st.markdown("""
<style>
.hint-badge {display:inline-block; font-size:0.75rem; padding:2px 8px; border-radius:999px;
             background:#EEF2FF; color:#3730A3; margin-bottom:4px;}
.legend span {display:inline-block; margin-right:12px; font-size:0.72rem; opacity:0.85;}
/* The map card stays pinned under the top bar while the page scrolls. */
.st-key-mapbox {position: sticky; top: 3.5rem; z-index: 990;
                box-shadow: 0 6px 12px -8px rgba(0,0,0,0.45);}
/* The student's photo stays small so the map and chat get the room. */
.st-key-photobox img {max-height: 260px; width: auto !important; object-fit: contain;}
.legend i {display:inline-block; width:11px; height:11px; border-radius:3px; margin-right:5px; vertical-align:-1px;}
</style>""", unsafe_allow_html=True)


# ------------------------------------------------------------------ state
def tutor() -> TutorSession | None:
    return st.session_state.get("tutor")


@st.cache_resource(show_spinner="Loading NeMo Guardrails…")
def get_guard():
    """Loaded once per server, shared by all sessions."""
    return load_guard(GROQ_API_KEY, MODEL_NAME, BASE_URL)


def new_session(offline: bool) -> TutorSession:
    llm = OfflineLLM() if offline else GroqLLM(GROQ_API_KEY, MODEL_NAME, BASE_URL, REASONING_EFFORT, TEXT_MODEL)
    guard = None if offline else get_guard()[0]
    t = TutorSession(llm, guard=guard)
    st.session_state.tutor = t
    return t


def stretch(fn, *args, **kwargs):
    """Full-width widget. Newer Streamlit uses width="stretch"; older versions use
    use_container_width=True (now deprecated)."""
    try:
        return fn(*args, width="stretch", **kwargs)
    except TypeError:
        return fn(*args, **kwargs)


def run_safely(fn, *args, **kwargs):
    """Run a tutor action. Errors are saved and shown after the page reloads
    (showing them directly would be wiped by st.rerun())."""
    try:
        return fn(*args, **kwargs)
    except LLMError as e:
        st.session_state.last_error = ("The AI model didn't answer properly (I already retried). "
                                       "Please try again in a moment, or switch to **Offline demo** in the sidebar.",
                                       str(e))
    except Exception as e:  # never fail silently
        import traceback

        traceback.print_exc()  # full details in the terminal
        st.session_state.last_error = ("Something went wrong while checking your working. Please try again.",
                                       f"{type(e).__name__}: {e}\n\n{traceback.format_exc()[-1500:]}")
    return None


def show_last_error():
    err = st.session_state.pop("last_error", None)
    if err:
        st.error(err[0])
        with st.expander("Error details"):
            st.code(err[1])


def run_with_progress(label: str, fn, *args):
    """Run a tutor action inside a status box that says what is happening, including any wait
    that Groq's free tier asks for, so the student never stares at a silent spinner."""
    t_ = tutor()
    with st.status(label, expanded=False) as box:
        if t_ is not None:
            t_.progress = lambda msg: box.update(label=msg)
            if hasattr(t_.llm, "on_wait"):
                t_.llm.on_wait = lambda secs: box.update(
                    label=f"Groq's free tier asks us to wait {secs:.0f}s… still working")
        result = run_safely(fn, *args)
        box.update(label="Done", state="complete")
    if t_ is not None:
        t_.progress = lambda msg: None
        if hasattr(t_.llm, "on_wait"):
            t_.llm.on_wait = None
    return result


def scroll_chat_to_bottom(n_messages: int) -> None:
    """Keep the newest chat message in view inside the chat box (Streamlit doesn't do this itself)."""
    import streamlit.components.v1 as components

    components.html(f"""<!-- {n_messages} --><script>
    const d = window.parent.document;
    function go() {{
      d.querySelectorAll('.st-key-chatbox, .st-key-chatbox [data-testid="stVerticalBlockBorderWrapper"]')
       .forEach(el => {{ if (el.scrollHeight > el.clientHeight + 4) el.scrollTop = el.scrollHeight; }});
    }}
    function pin() {{
      // Pin the map card: sticky must sit on the outermost wrapper (a direct child of the page's
      // main column), and it needs the page's background colour so the chat doesn't show through.
      const app = d.querySelector('.stApp') || d.body;
      const bg = getComputedStyle(app).backgroundColor;
      const main = d.querySelector('[data-testid="stMainBlockContainer"]') || d.querySelector('.block-container');
      d.querySelectorAll('.st-key-mapbox').forEach(el => {{
        let n = el;
        while (main && n.parentElement && n.parentElement !== main && n.parentElement.parentElement !== main) {{
          n = n.parentElement;
        }}
        [el, n].forEach(x => {{
          x.style.position = 'sticky'; x.style.top = '3.5rem'; x.style.zIndex = '990';
          x.style.backgroundColor = bg;
        }});
      }});
    }}
    function all() {{ go(); pin(); }}
    all(); setTimeout(all, 150); setTimeout(all, 600); setTimeout(all, 1500);
    </script>""", height=0)


# ------------------------------------------------------------------ sidebar
with st.sidebar:
    st.title("🧭 Find the fork")
    st.caption("An AI maths tutor that compares *your* chain of reasoning with a correct one, "
               "finds the exact line where they split, and guides you back. It doesn't hand you the answer.")
    have_key = bool(GROQ_API_KEY)
    mode = st.radio("Model", ["Live (Groq)", "Offline demo"], index=0 if have_key else 1,
                    help="Offline demo uses pre-written model text for the two sample photos. "
                         "Maths checking, hint timing and guardrails are real in both modes.")
    if mode == "Live (Groq)" and not have_key:
        st.warning("No GROQ_API_KEY found. Add it to `.env` (local) or app secrets (deployed).")
    offline = mode == "Offline demo" or not have_key
    if offline:
        st.caption("🛡️ NeMo Guardrails: off in offline mode (fixed checks still on)")
    else:
        st.caption(f"🤖 Model: {MODEL_NAME} on Groq"
                   + (f" · text: {TEXT_MODEL}" if TEXT_MODEL != MODEL_NAME else ""))
        st.caption(f"🛡️ NeMo Guardrails: {get_guard()[1]}")
    if stretch(st.button, "↺ Start over"):
        st.session_state.pop("tutor", None)
        st.session_state.upload_round = st.session_state.get("upload_round", 0) + 1
        st.rerun()

    st.divider()
    st.markdown("**Hint ladder**: each level is easier than the last")
    for i, (_, name) in enumerate(LEVELS):
        st.markdown(f"{i+1}. {name}")
    st.caption("A new hint comes when you **try and get it wrong**, press **I'm stuck**, or say you're "
               "confused. The same mistake twice, or a 3rd wrong try, skips a level. "
               f"If you go quiet for {IDLE_NUDGE_SECONDS // 60} minutes you get one gentle nudge, nothing more.")
    t = tutor()
    if t and (t.events or getattr(t.llm, "notes", None)):
        with st.expander("Behind the scenes"):
            st.caption(f"Model: {t.llm.name}")
            for e in (t.events + getattr(t.llm, "notes", []))[-15:]:
                st.text(e)

t = tutor()
show_last_error()

# ------------------------------------------------------------------ phase: upload
if t is None or t.phase == "upload":
    st.header("Show me your working")
    st.write("Upload a photo of the question and your attempt. I'll find the line where your reasoning "
             "went off track, and help you fix it yourself.")
    c1, c2 = st.columns([3, 2])
    with c1:
        rnd = st.session_state.get("upload_round", 0)
        up = st.file_uploader("Photo of your notebook", type=["png", "jpg", "jpeg", "webp"], key=f"up_{rnd}")
    with c2:
        st.markdown("**Or try a sample student**")
        sample = None
        for key, fx in FIXTURES.items():
            if stretch(st.button, fx["title"], key=f"sample_{key}"):
                sample = key
    image = mime = None
    if sample:
        image, mime = load_sample(sample), "image/png"
    elif up is not None:
        image, mime = up.getvalue(), up.type or "image/png"
    if image:
        t = new_session(offline)
        st.session_state.tutor = t
        res = run_with_progress("Reading your handwriting…", t.read_photo, image, mime)
        show_last_error()
        if res and not res["ok"]:
            st.warning(res["problem"] or "I couldn't read a maths attempt in that photo.")
        elif res:
            st.rerun()
    st.stop()

# ------------------------------------------------------------------ phase: confirm
if t.phase == "confirm":
    tr = t.transcript
    st.header("Did I read it right?")
    st.write("Check each line against your page and fix anything I misread **before** I check your maths. "
             "I copy your working exactly as written, mistakes included. Please don't fix your own mistakes here!")
    for w in t.warnings:
        st.info("🛡️ " + w)
    c1, c2 = st.columns([2, 3])
    with c1:
        stretch(st.image, t.image)
    with c2:
        q_text = st.text_input("Question (as written)", tr["question_text"])
        q_math = st.text_input("Question (maths)", tr["question_math"] or tr["question_text"],
                               help="Plain maths: ^ for powers, sqrt() for roots.")
        rows = [{"Line as written": s["as_written"], "Maths": s["math"],
                 "Read confidence": "⚠️ check" if s["confidence"] < 0.7 else "ok"} for s in tr["steps"]]
        edited = stretch(st.data_editor, rows, num_rows="dynamic", key="steps_editor",
                                column_config={"Read confidence": st.column_config.TextColumn(disabled=True)})
        if hasattr(edited, "to_dict"):  # a DataFrame, depending on the Streamlit version
            edited = edited.to_dict("records")
        if stretch(st.button, "✅ Looks right, check my working", type="primary"):
            boxes = [s.get("box") for s in tr["steps"]]
            out_rows = []
            for i, r in enumerate(edited):
                math = (r.get("Maths") or r.get("Line as written") or "").strip()
                if not math:
                    continue
                out_rows.append({"as_written": (r.get("Line as written") or math).strip(), "math": math,
                                 "box": boxes[i] if i < len(boxes) else None})
            run_with_progress("Checking every line and building the correct solution…",
                              t.start, q_text, q_math, out_rows)
            st.rerun()
    st.stop()

# ------------------------------------------------------------------ phase: tutor / check / done
st.markdown(f"#### {t.question_text or t.question_math}")

# The map sits on its own card at the top. The chat scrolls inside its own box below, so
# scrolling the conversation never moves the map out of view.
try:
    map_card = st.container(border=True, key="mapbox")
except TypeError:  # older Streamlit without container keys
    map_card = st.container(border=True)
with map_card:
    stretch(st.graphviz_chart, build_dot(t))
    st.markdown(
        '<div class="legend">'
        '<span><i style="background:#DCFCE7;border:1px solid #16A34A"></i>correct</span>'
        '<span><i style="background:#FEF3C7;border:1px solid #D97706"></i>correct, your own way</span>'
        '<span><i style="background:#FEE2E2;border:1px solid #DC2626"></i>mistake</span>'
        '<span><i style="background:#F3F4F6;border:1px dashed #9CA3AF"></i>built on the mistake</span>'
        '<span><i style="background:#fff;border:1px dotted #94A3B8"></i>a note</span>'
        '<span><i style="background:#fff;border:1px dashed #DC2626"></i>tried, not right</span>'
        '<span><i style="background:#DBEAFE;border:1px solid #2563EB"></i>shown by tutor</span>'
        '<span><i style="background:#fff;border:1px dashed #CBD5E1"></i>hidden / still to find</span></div>',
        unsafe_allow_html=True)
    st.caption("Your way vs the correct way. Get your path to the **Answer** circle; "
               "correct steps appear as you reach them.")

left, right = st.columns([3, 7], gap="medium")

with left:
    try:
        photo_box = st.container(key="photobox")
    except TypeError:
        photo_box = st.container()
    with photo_box:
        box = None
        if t.break_idx is not None and not t.cont and t.phase == "tutor":
            box = t.steps[t.break_idx].box
        if t.image:
            stretch(st.image, highlight(t.image, box), caption="Your page" + (" (the line to look at is marked)" if box else ""),
                     use_container_width=True)
        with st.expander("Line-by-line check", expanded=t.phase == "done"):
            for i, s in enumerate(t.steps):
                icon = {"valid": "✅", "broken": "❌", "after_break": "⬜", "note": "📝"}.get(s.status, "•")
                who = "checked with SymPy" if s.checked_by == "sympy" else "checked by the AI model"
                st.markdown(f"{icon} **Step {i+1}:** `{s.as_written}` <span style='color:#6B7280;font-size:0.8rem'>· {who}</span>",
                            unsafe_allow_html=True)
                if s.status == "valid" and s.route == "detour":
                    st.caption(f"↪︎ {s.note}")
                if s.status == "note":
                    st.caption("A note about what you're doing next. Nothing to check here.")
                if s.status == "after_break":
                    st.caption("Built on the mistake, so it gets redone after the fix.")
            for j, s in enumerate(t.cont):
                n = t.photo_anchor + 1 + j + 1
                tag = "shown by tutor" if s.source == "revealed" else "you, in chat"
                st.markdown(f"✅ **Step {n}:** `{s.as_written}` <span style='color:#6B7280;font-size:0.8rem'>· {tag}</span>",
                            unsafe_allow_html=True)

with right:
    try:
        chat = st.container(height=380, key="chatbox")
    except TypeError:  # older Streamlit without container keys
        chat = st.container(height=380)
    with chat:
        for m in t.messages:
            role = "assistant" if m["role"] == "tutor" else "user"
            with st.chat_message(role, avatar="🧑‍🏫" if role == "assistant" else "🧒"):
                if m.get("level") is not None:
                    lvl = m["level"]
                    st.markdown(f'<span class="hint-badge">Hint {lvl+1}/5 · {LEVELS[lvl][1]}</span>',
                                unsafe_allow_html=True)
                st.markdown(m["text"])
    scroll_chat_to_bottom(len(t.messages))

    if t.phase == "tutor":
        @st.fragment(run_every=5)
        def hint_timer():
            tt = tutor()
            if tt is None or tt.phase != "tutor":
                return
            try:
                if tt.tick():
                    st.rerun()
            except LLMError as e:
                st.error(f"Couldn't fetch the next hint: {e}")
                return
            nxt = tt.hint.level + 1
            if nxt >= REVEAL:
                st.caption("Still stuck? Press **Show me the corrected line**.")
            elif tt.hint.level >= 0:
                st.caption("Take your time. Have a go at the line: if it's not right, I'll give you an "
                           "easier hint. Or press **I'm stuck**.")

        hint_timer()
        b1, b2 = st.columns([1, 2])
        with b1:
            label = "Show me the corrected line" if t.hint.level + 1 >= REVEAL else "I'm stuck 🙋"
            if stretch(st.button, label):
                run_with_progress("Thinking of an easier hint…", t.ask_hint)
                st.rerun()
        with b2:
            st.caption(f"Working on **step {t.target.get('n')}**. Type one line at a time, "
                       "or send a photo of your page.")

    if t.phase in ("tutor", "check"):
        show_last_error()  # errors from the last action, shown here where the student is looking
        prnd = st.session_state.get("photo_round", 0)
        more = st.file_uploader("📷 Send a photo of your corrected page (or just your new lines)",
                                type=["png", "jpg", "jpeg", "webp"], key=f"more_{prnd}")
        if more is not None:
            run_with_progress("Reading your page…", t.add_photo, more.getvalue(), more.type or "image/png")
            st.session_state.photo_round = prnd + 1  # clears the uploader so the photo isn't read twice
            st.rerun()

        msg = st.chat_input("Type your next line (or ask a question)…" if t.phase == "tutor"
                            else "Type your final answer to the check question…")
        if msg:
            run_with_progress("Checking your line…", t.student_says, msg)
            st.rerun()

    if t.phase == "done":
        st.success("Session complete")
        s = t.summary()
        c = st.columns(4)
        c[0].metric("Hint levels used", f"{s['hint levels used']}/5")
        c[1].metric("Wrong tries", s["wrong attempts"])
        c[2].metric("Corrected line shown", "yes" if s["corrected step shown"] else "no")
        c[3].metric("Check question", s["check question"] or "not needed")
        if stretch(st.button, "Try another problem", type="primary"):
            st.session_state.pop("tutor", None)
            st.session_state.upload_round = st.session_state.get("upload_round", 0) + 1
            st.rerun()
