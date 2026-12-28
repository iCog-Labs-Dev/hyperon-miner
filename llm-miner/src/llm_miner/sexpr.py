"""Deterministic MeTTa S-expression parser, formatter, and canonicalizer."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from itertools import permutations
import re
from typing import Any, List, Optional, Tuple, Union

Atom = Union[str, List["Atom"]]

_INT_RE = re.compile(r"^[+-]?\d+$")
_FLOAT_RE = re.compile(r"^[+-]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?$")


@dataclass(frozen=True)
class ParsedExpression:
    """Top-level parsed MeTTa expression with source span."""

    expr: Atom
    raw_text: str
    start_line: int
    start_col: int
    end_line: int
    end_col: int


@dataclass(frozen=True)
class SyntaxErrorDiagnostic:
    """Diagnostic for a malformed MeTTa token or expression."""

    message: str
    line: int
    col: int
    snippet: str


@dataclass(frozen=True)
class ParseResult:
    """Full parse result including valid top-level forms and diagnostics."""

    expressions: List[ParsedExpression]
    errors: List[SyntaxErrorDiagnostic]


@dataclass(frozen=True)
class _Token:
    kind: str  # LPAREN, RPAREN, STRING, ATOM
    value: str
    line: int
    col: int
    end_line: int
    end_col: int
    offset: int
    end_offset: int


def is_var(atom: Any) -> bool:
    """Return True if atom is a MeTTa variable symbol starting with '$'."""
    return isinstance(atom, str) and len(atom) > 1 and atom.startswith("$")


def is_quoted_string(atom: Any) -> bool:
    """Return True if atom is a quoted MeTTa string literal."""
    return isinstance(atom, str) and len(atom) >= 2 and atom.startswith('"') and atom.endswith('"')


def format_sexpr(expr: Atom) -> str:
    """Serialize an Atom tree back to canonical MeTTa S-expression syntax."""
    if isinstance(expr, str):
        return expr
    return "(" + " ".join(format_sexpr(item) for item in expr) + ")"


def parse_single_sexpr(text: str) -> Atom:
    """Parse exactly one MeTTa S-expression from text."""
    result = parse_metta_document(text)
    if result.errors:
        err = result.errors[0]
        raise ValueError(f"Syntax error at {err.line}:{err.col}: {err.message}")
    if len(result.expressions) != 1:
        raise ValueError(f"Expected 1 expression, found {len(result.expressions)}")
    return result.expressions[0].expr


def _tokenize(text: str) -> Tuple[List[_Token], List[SyntaxErrorDiagnostic]]:
    tokens: List[_Token] = []
    errors: List[SyntaxErrorDiagnostic] = []
    i = 0
    n = len(text)
    line = 1
    col = 1

    while i < n:
        ch = text[i]
        if ch == "\n":
            i += 1
            line += 1
            col = 1
            continue
        if ch in " \t\r":
            i += 1
            col += 1
            continue
        if ch == ";":
            while i < n and text[i] != "\n":
                i += 1
                col += 1
            continue
        if ch == "(":
            tokens.append(_Token("LPAREN", "(", line, col, line, col, i, i + 1))
            i += 1
            col += 1
            continue
        if ch == ")":
            tokens.append(_Token("RPAREN", ")", line, col, line, col, i, i + 1))
            i += 1
            col += 1
            continue
        if ch == '"':
            start_i, start_line, start_col = i, line, col
            i += 1
            col += 1
            closed = False
            while i < n:
                cur = text[i]
                if cur == "\\" and i + 1 < n:
                    i += 2
                    col += 2
                    continue
                if cur == '"':
                    i += 1
                    col += 1
                    closed = True
                    break
                if cur == "\n":
                    line += 1
                    col = 1
                    i += 1
                else:
                    i += 1
                    col += 1
            if not closed:
                errors.append(
                    SyntaxErrorDiagnostic(
                        message="Unterminated string literal",
                        line=start_line,
                        col=start_col,
                        snippet=text[start_i : min(n, start_i + 40)].strip(),
                    )
                )
                break
            tokens.append(
                _Token("STRING", text[start_i:i], start_line, start_col, line, col - 1, start_i, i)
            )
            continue

        start_i, start_line, start_col = i, line, col
        while i < n and text[i] not in " \t\r\n();\"":
            i += 1
            col += 1
        tokens.append(
            _Token("ATOM", text[start_i:i], start_line, start_col, line, col - 1, start_i, i)
        )
    return tokens, errors


def parse_metta_document(text: str) -> ParseResult:
    """Deterministically parse all top-level MeTTa expressions and collect syntax errors."""
    tokens, errors = _tokenize(text)
    expressions: List[ParsedExpression] = []
    idx = 0
    total = len(tokens)

    def parse_expr(depth: int) -> Tuple[Optional[Atom], Optional[_Token]]:
        nonlocal idx
        tok = tokens[idx]
        if tok.kind == "RPAREN":
            errors.append(
                SyntaxErrorDiagnostic(
                    message="Unexpected closing parenthesis ')'",
                    line=tok.line,
                    col=tok.col,
                    snippet=")",
                )
            )
            idx += 1
            return None, tok
        if tok.kind in ("ATOM", "STRING"):
            idx += 1
            return tok.value, tok

        # tok.kind == LPAREN
        open_tok = tok
        idx += 1
        items: List[Atom] = []
        while idx < total:
            cur = tokens[idx]
            if cur.kind == "RPAREN":
                idx += 1
                return items, cur
            child, _ = parse_expr(depth + 1)
            if child is not None:
                items.append(child)
        errors.append(
            SyntaxErrorDiagnostic(
                message="Unclosed opening parenthesis '('",
                line=open_tok.line,
                col=open_tok.col,
                snippet=text[open_tok.offset : min(len(text), open_tok.offset + 50)].strip(),
            )
        )
        return None, None

    while idx < total:
        start_tok = tokens[idx]
        expr, end_tok = parse_expr(0)
        if expr is not None and end_tok is not None:
            raw_slice = text[start_tok.offset : end_tok.end_offset]
            expressions.append(
                ParsedExpression(
                    expr=expr,
                    raw_text=raw_slice,
                    start_line=start_tok.line,
                    start_col=start_tok.col,
                    end_line=end_tok.end_line,
                    end_col=end_tok.end_col,
                )
            )
    return ParseResult(expressions=expressions, errors=errors)


def alpha_normalize(expr: Atom, mapping: Optional[dict[str, str]] = None) -> Tuple[Atom, dict[str, str]]:
    """Rename variables deterministically in left-to-right traversal order ($x0, $x1, ...)."""
    var_map: dict[str, str] = {} if mapping is None else dict(mapping)

    def walk(node: Atom) -> Atom:
        if isinstance(node, list):
            return [walk(item) for item in node]
        if is_var(node):
            if node not in var_map:
                var_map[node] = f"$x{len(var_map)}"
            return var_map[node]
        return node

    return walk(expr), var_map


def canonicalize_pattern(expr: Atom) -> Tuple[Atom, str, str]:
    """Return (alpha_normalized_expr, canonical_sexpr_str, pattern_id).

    Normalizes generated PeTTa variable names without merging distinct variable-sharing
    topologies. For conjunctions `(, c1 c2 ...)` with <= 5 clauses, selects the
    lexicographically smallest alpha-normalized ordering across clause permutations so
    equivalent conjunctions receive a single stable pattern_id.
    """
    alpha_expr, _ = alpha_normalize(expr)
    if isinstance(expr, list) and len(expr) > 1 and expr[0] == ",":
        clauses = expr[1:]
        if len(clauses) <= 5:
            best_str: Optional[str] = None
            for perm in permutations(clauses):
                candidate = [",", *perm]
                norm_cand, _ = alpha_normalize(candidate)
                cand_str = format_sexpr(norm_cand)
                if best_str is None or cand_str < best_str:
                    best_str = cand_str
            canonical_str = best_str or format_sexpr(alpha_expr)
        else:
            # Sort clauses by individually alpha-normalized strings, then alpha-normalize full form.
            sorted_clauses = sorted(clauses, key=lambda c: format_sexpr(alpha_normalize(c)[0]))
            norm_cand, _ = alpha_normalize([",", *sorted_clauses])
            canonical_str = format_sexpr(norm_cand)
    else:
        canonical_str = format_sexpr(alpha_expr)

    pattern_id = "pat_" + hashlib.sha256(canonical_str.encode("utf-8")).hexdigest()[:12]
    return alpha_expr, canonical_str, pattern_id


def parse_number(token: str) -> Optional[Union[int, float]]:
    """Parse an integer or float token exactly when valid."""
    if _INT_RE.match(token):
        return int(token)
    if _FLOAT_RE.match(token):
        return float(token)
    return None


def unify(pattern: Atom, fact: Atom, bindings: Optional[dict[str, Atom]] = None) -> Optional[dict[str, Atom]]:
    """Unify a MeTTa pattern (with $variables) against a ground fact."""
    env = {} if bindings is None else dict(bindings)
    if is_var(pattern):
        if pattern in env:
            return env if env[pattern] == fact else None
        env[pattern] = fact
        return env
    if isinstance(pattern, list) and isinstance(fact, list):
        if len(pattern) != len(fact):
            return None
        for p_item, f_item in zip(pattern, fact):
            env = unify(p_item, f_item, env)
            if env is None:
                return None
        return env
    return env if pattern == fact else None


def petta_match_assignments(pattern: Atom, facts: List[Atom]) -> List[dict[str, Atom]]:
    """Reproduce PeTTa's `(match $db pattern pattern)` Cartesian join semantics.

    Matches each conjunction clause sequentially against all facts in the database,
    allowing repeated fact matches if variables permit, matching `counter` in PeTTa.
    """
    clauses = pattern[1:] if (isinstance(pattern, list) and pattern and pattern[0] == ",") else [pattern]
    assignments: List[dict[str, Atom]] = [{}]
    for clause in clauses:
        next_assignments: List[dict[str, Atom]] = []
        for env in assignments:
            for fact in facts:
                merged = unify(clause, fact, env)
                if merged is not None:
                    next_assignments.append(merged)
        assignments = next_assignments
    return assignments
