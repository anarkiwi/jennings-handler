import pytest

from jennings_handler.expr import Expr, ExprError

NAMES = ("a", "x", "line")


def ev(text, **values):
    return Expr(text, NAMES, ("cpu",))(
        {"a": 0, "x": 0, "line": 0} | values, {"cpu": lambda v: v + 1}
    )


def test_arithmetic_and_bit_operators():
    assert ev("$10 + 0x10 * 2 - 0b11") == 0x10 + 0x20 - 3
    assert ev("(a << 4 | x >> 1) ^ 1", a=1, x=4) == (16 | 2) ^ 1
    assert ev("a & 7 % 4 + -x + ~0 + +1", a=0xF, x=1) == (0xF & 3) - 1 - 1 + 1
    assert ev("17 // 5 + 17 / 5") == 6


def test_comparisons_chain_and_logic_short_circuits():
    assert ev("1 < a <= 3", a=3) and not ev("1 < a <= 3", a=4)
    assert ev("a == 1 && x != 2", a=1, x=3) and not ev("a == 1 and x == 2", a=1, x=3)
    assert ev("a > 0 || cpu(x) == 3", x=2) and not ev("!(a >= 0)")
    assert ev("a == 0 or 1 // a") == 1
    assert ev("a and 1 // a") == 0


def test_calls_read_through_the_given_functions():
    assert ev("cpu($d020) == $d021") and ev("cpu(cpu(1))") == 3


def test_reads_are_the_names_not_the_calls():
    assert Expr("cpu(x) + a * 2 > a", NAMES, ("cpu",)).reads == {"x", "a"}
    assert Expr("cpu(1)", NAMES, ("cpu",)).reads == set()


@pytest.mark.parametrize(
    "text, match",
    [
        ("a.b", "Attribute"),
        ("a[1]", "Subscript"),
        ("'x'", "only integers"),
        ("1.5", "only integers"),
        ("b + 1", "unknown name"),
        ("ram(1)", "unknown function"),
        ("cpu(1, 2)", "unknown function"),
        ("cpu(x=1)", "unknown function"),
        ("(lambda: 1)()", "unknown function"),
        ("a if x else 1", "IfExp"),
        ("1 in a", "Compare"),
        ("a +", "bad expression"),
        ("a ** 2", "BinOp"),
    ],
)
def test_refused(text, match):
    with pytest.raises(ExprError, match=match):
        Expr(text, NAMES, ("cpu",))


def test_division_by_zero_is_an_expression_error():
    e = Expr("1 % a", NAMES)
    assert repr(e) == "Expr('1 % a')"
    with pytest.raises(ExprError, match="modulo"):
        e({"a": 0})
