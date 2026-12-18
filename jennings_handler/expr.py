"""Debugger conditions: integer expressions parsed by Python's ``ast`` and evaluated by walking
a fixed set of node kinds, never ``eval``\\ ed. Numbers are decimal, ``0x``/``$`` hex or
``0b`` binary; ``&&``, ``||`` and ``!`` are ``and``, ``or`` and ``not``."""

from __future__ import annotations

import ast
import operator
import re

__all__ = ["Expr", "ExprError"]

_BINARY = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.FloorDiv: operator.floordiv,
    ast.Div: operator.floordiv,
    ast.Mod: operator.mod,
    ast.BitAnd: operator.and_,
    ast.BitOr: operator.or_,
    ast.BitXor: operator.xor,
    ast.LShift: operator.lshift,
    ast.RShift: operator.rshift,
}
_COMPARE = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
}
_UNARY = {
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
    ast.Invert: operator.invert,
    ast.Not: operator.not_,
}
_SPELLINGS = (
    (re.compile(r"\$([0-9a-fA-F]+)"), r"0x\1"),
    (re.compile(r"&&"), " and "),
    (re.compile(r"\|\|"), " or "),
    (re.compile(r"!(?!=)"), " not "),
)


class ExprError(ValueError):
    """An expression that does not parse, uses a refused construct or an unknown name."""


class Expr:
    """``Expr(text, names, functions)``: refuses names not in ``names`` and calls other than
    one argument to one of ``functions``. ``expr(values, calls)`` evaluates it with ``values``
    ``{name: int}`` and ``calls`` ``{name: callable(int) -> int}``; ``reads`` holds the names
    it reads."""

    def __init__(self, text, names=(), functions=()):
        self.text = text
        src = text
        for pattern, repl in _SPELLINGS:
            src = pattern.sub(repl, src)
        try:
            self.tree = ast.parse(src.strip(), mode="eval").body
        except SyntaxError as e:
            raise ExprError("bad expression %r: %s" % (text, e.msg)) from e
        self.names, self.functions = frozenset(names), frozenset(functions)
        self._check(self.tree)
        named = (n.id for n in ast.walk(self.tree) if isinstance(n, ast.Name))
        self.reads = self.names.intersection(named)

    def __repr__(self):
        return "Expr(%r)" % self.text

    def _check(self, node):
        # pylint: disable=too-many-branches
        if isinstance(node, ast.Constant):
            if not isinstance(node.value, int):
                raise ExprError("only integers in %r" % self.text)
        elif isinstance(node, ast.Name):
            if node.id not in self.names:
                raise ExprError("unknown name %r in %r" % (node.id, self.text))
        elif isinstance(node, ast.Call):
            name = node.func.id if isinstance(node.func, ast.Name) else None
            if name not in self.functions or len(node.args) != 1 or node.keywords:
                raise ExprError("unknown function in %r" % self.text)
            self._check(node.args[0])
        elif isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
            self._check(node.left)
            self._check(node.right)
        elif isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
            self._check(node.operand)
        elif isinstance(node, ast.BoolOp):
            for v in node.values:
                self._check(v)
        elif isinstance(node, ast.Compare) and all(type(o) in _COMPARE for o in node.ops):
            for v in (node.left, *node.comparators):
                self._check(v)
        else:
            raise ExprError("%s is not allowed in %r" % (type(node).__name__, self.text))

    def __call__(self, values, calls=None):
        return int(self._eval(self.tree, values, calls or {}))

    def _eval(self, node, values, calls):
        # pylint: disable=too-many-return-statements
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name):
            return values[node.id]
        if isinstance(node, ast.Call):
            return calls[node.func.id](self._eval(node.args[0], values, calls))
        if isinstance(node, ast.BinOp):
            left, right = self._eval(node.left, values, calls), self._eval(
                node.right, values, calls
            )
            try:
                return _BINARY[type(node.op)](left, right)
            except (ZeroDivisionError, ValueError) as e:
                raise ExprError("%s in %r" % (e, self.text)) from e
        if isinstance(node, ast.UnaryOp):
            return _UNARY[type(node.op)](self._eval(node.operand, values, calls))
        if isinstance(node, ast.BoolOp):
            want = isinstance(node.op, ast.Or)
            for v in node.values:
                if bool(self._eval(v, values, calls)) == want:
                    return want
            return not want
        left = self._eval(node.left, values, calls)
        for op, comp in zip(node.ops, node.comparators):
            right = self._eval(comp, values, calls)
            if not _COMPARE[type(op)](left, right):
                return False
            left = right
        return True
