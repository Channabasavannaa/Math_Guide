"""The two-chain map as a Graphviz DOT string (Streamlit renders it in the browser).

Top row: the standard method. Bottom row: the student's own working.
Reference steps stay hidden ("?") until the student reaches them, so the map
never gives the answer away. Wrong attempts hang off the line they started from.
"""
from __future__ import annotations

import re
import textwrap

from .engine import TutorSession

STYLE = {
    "on_path": ('"#DCFCE7"', '"#16A34A"', "solid"),
    "detour": ('"#FEF3C7"', '"#D97706"', "solid"),
    "broken": ('"#FEE2E2"', '"#DC2626"', "bold"),
    "after_break": ('"#F3F4F6"', '"#9CA3AF"', "dashed"),
    "revealed": ('"#DBEAFE"', '"#2563EB"', "solid"),
    "attempt": ('"#FFFFFF"', '"#DC2626"', "dashed"),
    "ref": ('"#F1F5F9"', '"#64748B"', "solid"),
    "hidden": ('"#FFFFFF"', '"#CBD5E1"', "dashed"),
    "note": ('"#FFFFFF"', '"#94A3B8"', "dotted"),
}


def _pretty(s: str) -> str:
    """Make maths readable on the map: sqrt(3) -> √3, x^2 -> x², 2*x -> 2x."""
    s = s or ""
    s = re.sub(r"sqrt\(([^()]+)\)", r"√\1", s)
    s = s.replace("^2", "²").replace("^3", "³").replace("*", "")
    return s


def _esc(s: str, n: int = 24) -> str:
    """Escape for DOT and wrap onto at most two lines of about n characters."""
    s = _pretty(s).replace("\\", "").replace('"', "'").replace("\n", " ").strip()
    lines = textwrap.wrap(s, n) or [""]
    if len(lines) > 2:
        lines = [lines[0], lines[1][: n - 1] + "…"]
    return "\\n".join(lines)


def _node(nid: str, label: str, kind: str, extra: str = "") -> str:
    fill, color, style = STYLE[kind]
    style = f'"filled,{style}"' if style != "solid" else '"filled"'
    font = '"#9CA3AF"' if kind in ("after_break", "hidden") else '"#111827"'
    return (f'  {nid} [label="{label}", fillcolor={fill}, color={color}, style={style}, '
            f'fontcolor={font}{", " + extra if extra else ""}];')


def build_dot(s: TutorSession) -> str:
    done = s.phase == "done"
    # Light "cards" behind each row, so the map reads well in both light and dark mode.
    card = ('fontname="Helvetica"; fontsize=12; fontcolor="#334155"; color="#CBD5E1"; '
            'style="rounded,filled"; fillcolor="#F8FAFC"; labeljust="l";')
    lines = [
        "digraph G {",
        '  rankdir=LR; bgcolor="transparent"; nodesep=0.3; ranksep=0.4;',
        '  node [shape=box, style="rounded,filled", fontname="Helvetica", fontsize=11, margin="0.14,0.07"];',
        '  edge [color="#94A3B8", arrowsize=0.6, fontname="Helvetica", fontsize=9];',
        _node("Q", "QUESTION\\n" + _esc(s.question_text or s.question_math, 26), "ref", 'shape=box, penwidth=1.5'),
    ]

    edges: list[str] = []  # emitted after the groups so the question box stays outside both

    # which textbook steps the student has reached
    seen = {st.ref_match for st in s.valid_chain() if st.ref_match is not None}
    reached = max(seen) if seen else -1

    lines.append(f'  subgraph cluster_ref {{ label="THE CORRECT WAY (textbook)  ·  each step appears when you reach it"; {card}')
    prev = "Q"
    i = 0
    while i < len(s.reference):
        if done or i <= reached:
            lines.append(_node(f"R{i}", f"Correct step {i+1}\\n{_esc(s.reference[i]['math'])}", "ref"))
            edges.append(f"  {prev} -> R{i};")
            prev = f"R{i}"
            i += 1
            continue
        # all the remaining hidden steps share one box: a shorter, more readable map
        j = len(s.reference) - 1
        label = (f"Correct step {i+1}\\n(hidden for now)" if i == j
                 else f"Correct steps {i+1}–{j+1}\\n(hidden for now)")
        lines.append(_node(f"R{i}", label, "hidden"))
        edges.append(f"  {prev} -> R{i};")
        break
    lines.append("  }")

    lines.append(f'  subgraph cluster_me {{ label="YOUR WAY  ·  from your photo and the chat"; {card}')
    prev = "Q"
    for i, st in enumerate(s.steps):
        n = i + 1
        if st.status == "after_break":
            # every line after the mistake shares one grey box
            last_n = len(s.steps)
            head = (f"Step {n}: built on the mistake" if n == last_n
                    else f"Steps {n}–{last_n}: built on the mistake")
            lines.append(_node(f"S{i}", f"{head}\\n(redo these after the fix)", "after_break"))
            edges.append(f"  {prev} -> S{i};")
            break
        if st.status == "valid":
            kind = st.route or "on_path"
            head = f"✓ Step {n}: correct, your own way" if kind == "detour" else f"✓ Step {n}: correct"
        elif st.status == "broken":
            kind, head = "broken", f"✗ Step {n}: mistake here"
        else:
            kind, head = "note", f"Step {n}: a note"
        lines.append(_node(f"S{i}", f"{head}\\n{_esc(st.as_written)}", kind))
        edges.append(f"  {prev} -> S{i}" + (' [color="#DC2626", penwidth=2, label=" mistake ", '
                                              'fontcolor="#DC2626"]' if st.status == "broken" else "") + ";")
        prev = f"S{i}"

    prev = f"S{s.photo_anchor}" if s.photo_anchor >= 0 else "Q"
    base = s.photo_anchor + 1
    for j, st in enumerate(s.cont):
        n = base + j + 1
        if st.source == "revealed":
            kind, head = "revealed", f"Step {n}: shown by tutor"
        else:
            kind = st.route or "on_path"
            head = f"✓ Step {n}: correct, your own way" if kind == "detour" else f"✓ Step {n}: correct"
        if j == 0 and s.break_idx is not None and n == s.break_idx + 1:
            head = head.replace(f"Step {n}:", f"Step {n} (fixed):")
        lines.append(_node(f"C{j}", f"{head}\\n{_esc(st.as_written)}", kind))
        edges.append(f"  {prev} -> C{j} [penwidth=1.5];")
        prev = f"C{j}"
    last = prev

    for k, a in enumerate(s.attempts):
        lines.append(_node(f"A{k}", f"✗ Tried, not right\\n{_esc(a.as_written, 20)}", "attempt", "fontsize=9"))
        lines.append(f'  {a.attach} -> A{k} [style=dashed, color="#DC2626", arrowhead=none];')

    if not done:
        remaining = len((s.diag or {}).get("bridge", [])) or 1
        for b in range(min(remaining, 4)):
            label = "Next step:\\nyours to find" if b == 0 else "Step still\\nto find"
            lines.append(_node(f"B{b}", label, "hidden", "fontsize=9"))
            lines.append(f'  {last} -> B{b} [style=dotted];')
            last = f"B{b}"
        lines.append(_node("ANS", "Answer\\n(hidden)", "hidden", "shape=doublecircle, fontsize=9"))
    else:
        lines.append(_node("ANS", "✓ Answer\\n" + _esc(s.final_math or "", 20), "on_path", "shape=doublecircle, fontsize=9"))
    lines.append(f"  {last} -> ANS [style=dotted];")
    lines.append("  }")

    # link the student's steps to the textbook step they match
    linked = [(f"S{i}", st) for i, st in enumerate(s.steps) if st.status == "valid"]
    linked += [(f"C{j}", st) for j, st in enumerate(s.cont)]
    for nid, st in linked:
        if st.ref_match is not None and (done or st.ref_match <= reached):
            lines.append(f'  {nid} -> R{st.ref_match} [style=dashed, color="#16A34A", arrowhead=none, '
                         f'constraint=false, label=" same as correct step ", fontcolor="#16A34A", fontsize=8];')
    lines.extend(edges)
    lines.append("}")
    return "\n".join(lines)
