"""Safe parsing of one line of student maths into SymPy objects.

Student text is untrusted, and SymPy's parser uses eval() internally, so every
line goes through a character whitelist and an identifier rewrite before it
reaches SymPy. Anything we cannot parse safely returns None and the caller
falls back to the language model.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import sympy as sp
from sympy.parsing.sympy_parser import (
    convert_xor,
    implicit_multiplication_application,
    parse_expr,
    standard_transformations,
)

_TRANSFORMS = standard_transformations + (implicit_multiplication_application, convert_xor)

# Only these SymPy names are reachable from student text.
_GLOBALS = {
    "Integer": sp.Integer,
    "Float": sp.Float,
    "Rational": sp.Rational,
    "Symbol": sp.Symbol,
    "Function": sp.Function,
    "Add": sp.Add,       # needed when parsing with evaluate=False
    "Mul": sp.Mul,
    "Pow": sp.Pow,
    "sqrt": sp.sqrt,
    "pi": sp.pi,
    "__builtins__": {},
}
# Letters are not in _GLOBALS, so SymPy turns every letter into a plain Symbol
# (I, E, N, S, O, Q never mean SymPy's special objects), and "x(x-5)" parses as x*(x-5).
_ALLOWED_WORDS = {"sqrt", "pi"}
_ALLOWED_CHARS = re.compile(r"^[0-9a-zA-Z+\-*/^().=\s]*$")
MAX_LEN = 200

_UNICODE = {
    "−": "-", "–": "-", "—": "-", "×": "*", "·": "*", "∙": "*", "÷": "/",
    "²": "^2", "³": "^3", "°": " deg", "√": "sqrt ", "π": "pi", "＝": "=", "：": ":",
    "[": "(", "]": ")", "{": "(", "}": ")",
}
_LEADING = re.compile(r"^\s*(?:=>|⇒|→|->|∴|(?:therefore|hence|so|thus|now)\b)\s*[,:]?\s*", re.I)
_NOT_FOR_SYMPY = re.compile(r"(sin|cos|tan|cot|sec|cosec|csc|log|ln|theta|alpha|beta|deg)", re.I)
_ALT_SPLIT = re.compile(r"\s*(?:\bor\b|\band\b|,|;)\s*", re.I)


def normalize_text(s: str) -> str:
    """Unicode maths symbols -> ASCII; strip 'therefore', '=>' and similar prefixes."""
    if s is None:
        return ""
    for k, v in _UNICODE.items():
        s = s.replace(k, v)
    s = s.strip()
    prev = None
    while prev != s:
        prev = s
        s = _LEADING.sub("", s)
    return s.strip()


def compact(s: str) -> str:
    """Whitespace-free, lower-case form used for string comparisons."""
    return re.sub(r"\s+", "", normalize_text(s)).replace("*", "").lower()


def safe_parse(s: str, evaluate: bool = True):
    """Parse one expression (no '=') or return None."""
    s = (s or "").strip()
    if not s or len(s) > MAX_LEN or not _ALLOWED_CHARS.match(s):
        return None
    # Trigonometry, logs and degrees: SymPy would misread "sin 60" as s*i*n*60 (and degrees as
    # radians), so these lines are left to the AI checker instead.
    if _NOT_FOR_SYMPY.search(s):
        return None
    # block huge powers such as 9^999 or 10^10^10
    if "**" in s or re.search(r"\^\s*\(?\s*-?\d{3,}", s) or re.search(r"\^[^+\-*/=()]*\^", s):
        return None

    def fix(m: re.Match) -> str:
        w = m.group(0)
        if w in _ALLOWED_WORDS:
            return w
        if w.isalpha():
            return w if len(w) == 1 else "*".join(w)  # "xy" -> x*y
        raise ValueError(w)

    try:
        s = re.sub(r"[A-Za-z_][A-Za-z0-9_]*", fix, s)
        expr = parse_expr(
            s,
            transformations=_TRANSFORMS,
            global_dict=dict(_GLOBALS),
            local_dict={},
            evaluate=evaluate,
        )
    except Exception:
        return None
    if not isinstance(expr, sp.Basic):
        return None
    if evaluate and expr.has(sp.Float):
        expr = sp.nsimplify(expr, rational=True)
    return expr


@dataclass
class Statement:
    """One parsed line.

    kind == "equation":   alts is a list of (lhs, rhs); alternatives joined by "or".
    kind == "expression": parts is a chain a = b = c ...; value is the last part.
    """
    kind: str
    raw: str
    alts: list = field(default_factory=list)
    parts: list = field(default_factory=list)
    raw_parts: list = field(default_factory=list)

    @property
    def value(self):
        return self.parts[-1] if self.parts else None

    def free_symbols(self) -> set:
        syms = set()
        for lhs, rhs in self.alts:
            syms |= lhs.free_symbols | rhs.free_symbols
        for p in self.parts:
            syms |= p.free_symbols
        return syms


def question_mode(math: str) -> str:
    """'equation' if the question is an equation with a variable, else 'expression'."""
    t = normalize_text(math)
    t = re.sub(r"^(solve|simplify|evaluate|find)\s*(for\s+[a-z])?\s*[:\-]?\s*", "", t, flags=re.I)
    if "=" in t:
        sides = [safe_parse(p) for p in t.split("=")]
        if all(p is not None for p in sides) and any(p.free_symbols for p in sides):
            return "equation"
    return "expression"


def strip_command(math: str) -> str:
    t = normalize_text(math)
    return re.sub(r"^(solve|simplify|evaluate|find)\s*(for\s+[a-z])?\s*[:\-]?\s*", "", t, flags=re.I).strip()


def parse_statement(line: str, mode: str) -> Statement | None:
    t = strip_command(line)
    if not t:
        return None

    if mode == "expression":
        if t.startswith("="):
            t = t[1:]
        raw_parts = [p.strip() for p in t.split("=") if p.strip()]
        parts = [safe_parse(p) for p in raw_parts]
        if not parts or any(p is None for p in parts):
            return None
        return Statement("expression", line, parts=parts, raw_parts=raw_parts)

    # equation mode
    pieces = [p for p in _ALT_SPLIT.split(t) if p.strip()]
    alts = []
    last_lhs = None
    for piece in pieces:
        if piece.count("=") == 1:
            l, r = piece.split("=")
            lhs, rhs = safe_parse(l), safe_parse(r)
            if lhs is None or rhs is None:
                return None
            alts.append((lhs, rhs))
            last_lhs = lhs if isinstance(lhs, sp.Symbol) else None
        elif piece.count("=") == 0 and last_lhs is not None:
            rhs = safe_parse(piece)  # "x = 2 or 3"
            if rhs is None:
                return None
            alts.append((last_lhs, rhs))
        else:
            return None
    if not alts:
        return None
    return Statement("equation", line, alts=alts)
