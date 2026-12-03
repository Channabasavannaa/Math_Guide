"""Deterministic step checking with SymPy.

The central rule of the tutor: a step is judged by whether it follows validly
from the student's own previous step, never by whether it matches the
standard method. That is what lets an unusual but correct approach through.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

import sympy as sp

from .mathparse import Statement, compact, safe_parse


@dataclass
class Verdict:
    status: str               # "valid" | "broken" | "unknown"
    reason: str = ""          # machine label, e.g. "lost_solution"
    detail: str = ""          # private explanation for prompts / debugging
    partial: bool = False     # valid, but only some of the solutions kept (allowed after "or")
    checked_by: str = "sympy"


def _zero(e) -> bool:
    try:
        d = sp.simplify(e)
        if d == 0:
            return True
        r = d.equals(0)
        return bool(r)
    except Exception:
        return False


def _same(a, b) -> bool:
    return _zero(a - b)


def solution_set(stmt: Statement, var: sp.Symbol):
    """Real solution set of an equation statement (alternatives are unioned)."""
    total = sp.EmptySet
    for lhs, rhs in stmt.alts:
        total = sp.Union(total, sp.solveset(sp.Eq(lhs, rhs), var, domain=sp.S.Reals))
    return total


def _finite_list(s):
    if s == sp.EmptySet:
        return []
    if isinstance(s, sp.FiniteSet):
        return list(s)
    return None


def _contains(big: list, small: list) -> bool:
    return all(any(_same(x, y) for y in big) for x in small)


def _is_branching(stmt: Statement, var) -> bool:
    """True if the step is 'x = a or x = b' or a product equal to zero.

    After such a step, keeping only some solutions is legitimate (e.g. rejecting
    a negative length). After any other step, losing a solution is an error,
    typically from dividing both sides by the variable.
    """
    if len(stmt.alts) > 1:
        return True
    lhs, rhs = stmt.alts[0]
    for side, other in ((lhs, rhs), (rhs, lhs)):
        if other == 0 and isinstance(side, sp.Mul):
            if sum(1 for f in side.args if f.has(var)) >= 2:
                return True
    return False


def check_equation_step(prev: Statement, cur: Statement, var) -> Verdict:
    extra = cur.free_symbols() - {var}
    if extra:
        return Verdict("unknown", "other_symbols", f"step uses {sorted(map(str, extra))}")
    try:
        sp_prev, sp_cur = solution_set(prev, var), solution_set(cur, var)
    except Exception as e:  # pragma: no cover
        return Verdict("unknown", "solver_error", str(e))
    a, b = _finite_list(sp_prev), _finite_list(sp_cur)
    if a is None or b is None:
        if sp_prev == sp_cur:
            return Verdict("valid", "same_solutions")
        return Verdict("unknown", "non_finite", f"{sp_prev} vs {sp_cur}")

    if len(a) == len(b) and _contains(a, b) and _contains(b, a):
        return Verdict("valid", "same_solutions")
    if b and _contains(a, b) and len(b) < len(a):
        if _is_branching(prev, var):
            return Verdict("valid", "picked_root", partial=True)
        return Verdict(
            "broken", "lost_solution",
            f"solutions went from {a} to {b}: a solution was lost (often from dividing by the variable)")
    if _contains(b, a) and len(b) > len(a):
        return Verdict("broken", "extra_solution", f"solutions went from {a} to {b}: an extra solution appeared")
    return Verdict("broken", "different_solutions", f"previous line is solved by {a}, this line by {b}")


def check_expression_step(prev: Statement, cur: Statement) -> Verdict:
    # Inside one line: a = b = c must all agree.
    for i in range(1, len(cur.parts)):
        if not _same(cur.parts[i - 1], cur.parts[i]):
            return Verdict("broken", "not_equal",
                           f"inside the line, '{cur.raw_parts[i-1]}' is not equal to '{cur.raw_parts[i]}'")
    if not _same(prev.value, cur.parts[0]):
        return Verdict("broken", "not_equal",
                       f"'{cur.raw_parts[0]}' is not equal to the previous value")
    return Verdict("valid", "equal")


def check_step(prev: Statement, cur: Statement | None, mode: str, var) -> Verdict:
    if cur is None:
        return Verdict("unknown", "unparseable", "could not parse the line")
    if mode == "equation":
        if cur.kind != "equation" or var is None:
            return Verdict("unknown", "shape", "not an equation")
        return check_equation_step(prev, cur, var)
    if cur.kind != "expression":
        return Verdict("unknown", "shape", "not an expression")
    return check_expression_step(prev, cur)


# ---------- final answer detection ----------

def is_solved_form(stmt: Statement, var) -> bool:
    if stmt.kind != "equation":
        return False
    for lhs, rhs in stmt.alts:
        if lhs == var and not rhs.has(var):
            continue
        if rhs == var and not lhs.has(var):
            continue
        return False
    return True


def _ops(raw: str) -> int:
    e = safe_parse(raw, evaluate=False)
    if e is None:
        return 10**6
    try:
        return int(sp.count_ops(e))
    except Exception:
        return 10**6


def is_final(stmt: Statement, mode: str, var, question: Statement, final_raw: str | None) -> bool:
    """Is this step a complete, correct final answer?"""
    if mode == "equation":
        if not is_solved_form(stmt, var):
            return False
        a = _finite_list(solution_set(question, var))
        b = _finite_list(solution_set(stmt, var))
        if a is None or b is None:
            return False
        return len(a) == len(b) and _contains(a, b) and _contains(b, a)
    # expression: same value and no more complicated than the reference final answer
    if not _same(stmt.value, question.value):
        return False
    last_raw = stmt.raw_parts[-1]
    if final_raw:
        if compact(last_raw) == compact(final_raw):
            return True
        return _ops(last_raw) <= _ops(final_raw)
    return bool(re.fullmatch(r"-?\(?\d+(\.\d+)?(/\d+)?\)?", compact(last_raw)))


def pick_variable(question: Statement):
    syms = sorted(question.free_symbols(), key=str)
    return syms[0] if len(syms) == 1 else None
