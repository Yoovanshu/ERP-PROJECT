"""Helpers for the query-count tests: how many database queries a piece of code makes, so a test can say "the same however many rows"."""
from django.db import connection
from django.test.utils import CaptureQueriesContext


def count_queries(work):
    """Run `work()` and return (its result, the number of database queries it made)."""
    with CaptureQueriesContext(connection) as captured:
        result = work()
    return result, len(captured)


def same_for_any_size(build, measure, small=2, large=9):
    """Query counts of `measure()` after `build(small)` and again after `build(large)` more rows have been added: (few, many).

    `build(n)` adds n more things to the database; `measure()` is the code under test, run each time and discarded. A page or function that
    asks the database about each row separately makes `many` bigger than `few`; one that asks about all of them at once makes them equal."""
    build(small)
    _, few = count_queries(measure)
    build(large)
    _, many = count_queries(measure)
    return few, many
