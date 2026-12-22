"""The text rules of a profile question: how long an answer may be, and the pattern (regular expression) the office may set on it.

A pattern is written by the office in the form designer and tried against what a student types, so two things are guarded:
the pattern is checked when the designer saves it (it must compile, stay short and not repeat a repeat, which is how a short answer can keep a web worker
busy for minutes), and an answer is cut off at a fixed length before any pattern is tried against it.
"""
import logging
import re

log = logging.getLogger(__name__)

TEXT_LIMITS = {"text": 1000, "textarea": 10000}  # the longest answer of each kind when the designer set no maximum length
PATTERN_INPUT_LIMIT = 1000  # an answer longer than this is not tried against a pattern: it does not match
PATTERN_MAX_LENGTH = 200  # the longest pattern the designer may save


def _repeats_a_repeat(pattern):
    """True when an unbounded repeat (`+`, `*`, `{2,}`) sits inside another unbounded repeat, as in `(a+)+` or `(\\w+\\s?)*`.
    Read from Python's own parse of the pattern; if that cannot be read on this Python, nothing is flagged."""
    try:
        from re import _constants, _parser
    except ImportError:  # pragma: no cover - a Python without the private parser
        return False
    repeats = {_constants.MAX_REPEAT, _constants.MIN_REPEAT}
    if hasattr(_constants, "POSSESSIVE_REPEAT"):
        repeats.add(_constants.POSSESSIVE_REPEAT)

    def walk(items, inside):
        for op, arg in items:
            if op in repeats:
                _low, high, body = arg
                is_unbounded = high == _constants.MAXREPEAT
                if is_unbounded and inside:
                    return True
                if walk(body, inside or is_unbounded):
                    return True
            elif op == _constants.SUBPATTERN:
                if walk(arg[-1], inside):
                    return True
            elif op == _constants.BRANCH:
                if any(walk(branch, inside) for branch in arg[1]):
                    return True
            elif op in (_constants.ASSERT, _constants.ASSERT_NOT):
                if walk(arg[1], inside):
                    return True
            elif hasattr(_constants, "ATOMIC_GROUP") and op == _constants.ATOMIC_GROUP:
                if walk(arg, inside):
                    return True
        return False

    try:
        return walk(_parser.parse(pattern), False)
    except (re.error, RecursionError, TypeError, ValueError, AttributeError):
        return False


def pattern_problem(pattern):
    """A plain sentence saying why the designer may not save this pattern, or "" when it is fine."""
    if len(pattern) > PATTERN_MAX_LENGTH:
        return f"Use a shorter pattern (at most {PATTERN_MAX_LENGTH} characters)."
    try:
        re.compile(pattern)
    except re.error as problem:
        return f"This is not a valid pattern: {problem}."
    if _repeats_a_repeat(pattern):
        return "This pattern repeats a repeat, such as (a+)+. It can freeze the site on a long answer. Say how many times each part may occur, for example {1,3}."
    return ""


def matches(pattern, value):
    """True when the whole `value` matches `pattern`. An answer over PATTERN_INPUT_LIMIT characters does not match, without the pattern being tried.
    A stored pattern that no longer compiles (it was saved before the designer checked it) is skipped, so a student is never blocked by it."""
    if len(value) > PATTERN_INPUT_LIMIT:
        return False
    try:
        compiled = re.compile(pattern)
    except re.error:
        log.warning("A profile question has a pattern that does not compile; the answer is accepted without it.")
        return True
    return compiled.fullmatch(value) is not None
