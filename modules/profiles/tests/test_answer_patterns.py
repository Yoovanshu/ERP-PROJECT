"""The pattern (regular expression) the office may set on a text question, and the longest answer.

A pattern that repeats a repeat, such as `(a+)+$`, takes seconds and then minutes on a 30 or 40 character answer, and any student can type one. The designer
now refuses such a pattern when it is saved, an answer is cut off at a fixed length before any pattern is tried, and a stored pattern that does not compile
no longer ends in an error page.
"""
import time

import pytest
from django.utils import timezone

from modules.profiles import patterns, services
from modules.profiles.forms import FieldForm
from modules.profiles.models import FormField, FormResponse, FormSchema, FormSection


@pytest.fixture
def schema(db):
    schema = FormSchema.objects.create(name="MBA profile", lineage="mba-profile", status="draft")
    return schema


@pytest.fixture
def section(schema):
    return FormSection.objects.create(schema=schema, title="About you", order=1)


def designer(section, schema, pattern, **more):
    data = {"section": str(section.pk), "label": "Roll number", "key": "roll_number", "field_type": "text", "purpose": "Records", "pattern": pattern, **more}
    return FieldForm(data, schema=schema)


def text_field(kind="text", **rules):
    return FormField(key="k", label="K", field_type=kind, validation=rules)


# --- the designer ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("pattern", ["(a+)+$", r"(\w+\s?)*$", "(a*)*", "(?:a+){2,}", "((a+))+", r"^([0-9]+\.)+$"])
def test_the_designer_refuses_a_pattern_that_repeats_a_repeat(section, schema, pattern):
    editor = designer(section, schema, pattern)
    assert not editor.is_valid() and "repeats a repeat" in editor.errors["pattern"][0]


@pytest.mark.parametrize("pattern", ["[", "(unclosed", "*start", "a{2,1}"])
def test_the_designer_refuses_a_pattern_that_does_not_compile_and_says_so_in_plain_words(section, schema, pattern):
    editor = designer(section, schema, pattern)
    assert not editor.is_valid() and "not a valid pattern" in editor.errors["pattern"][0]


def test_the_designer_refuses_a_very_long_pattern(section, schema):
    editor = designer(section, schema, "a" * (patterns.PATTERN_MAX_LENGTH + 1))
    assert not editor.is_valid() and "shorter pattern" in editor.errors["pattern"][0]


@pytest.mark.parametrize("pattern", ["^[0-9]{4}$", "^[A-Z]{5}[0-9]{4}[A-Z]$", r"^(\d{1,3}\.){3}\d{1,3}$", "^[A-Za-z .'-]+$", "^(?=.*[a-z]).{8,}$", ""])
def test_the_designer_keeps_the_patterns_a_form_really_uses(section, schema, pattern):
    editor = designer(section, schema, pattern)
    assert editor.is_valid(), editor.errors
    assert editor.save(commit=False).validation.get("pattern", "") == pattern


# --- an answer ------------------------------------------------------------------------------------------------------

def test_an_answer_is_checked_against_the_pattern_as_before():
    field = text_field(pattern="^[0-9]{4}$", pattern_message="Four digits, please.")
    assert services.clean_value(field, {"value": "1234"}) == ("1234", None)
    assert services.clean_value(field, {"value": "12345"}) == (None, "Four digits, please.")
    assert services.clean_value(field, {"value": ""}) == ("", None)


def test_a_text_answer_has_a_longest_length_even_when_the_designer_set_none():
    too_long = "x" * (patterns.TEXT_LIMITS["text"] + 1)
    assert services.clean_value(text_field(), {"value": too_long}) == (None, f"Use at most {patterns.TEXT_LIMITS['text']} characters.")
    assert services.clean_value(text_field(), {"value": too_long[:-1]})[1] is None
    long_note = "x" * patterns.TEXT_LIMITS["textarea"]
    assert services.clean_value(text_field("textarea"), {"value": long_note})[1] is None
    assert services.clean_value(text_field("textarea"), {"value": long_note + "x"})[1] is not None


def test_the_designers_own_maximum_still_decides_when_it_is_set():
    assert services.clean_value(text_field(max_length=5), {"value": "abcdef"}) == (None, "Use at most 5 characters.")
    assert services.clean_value(text_field(max_length=5), {"value": "abcde"}) == ("abcde", None)


def test_an_answer_over_the_input_limit_is_not_tried_against_the_pattern():
    """The pattern here would take for ever on this answer if it were tried; it is not."""
    field = text_field("textarea", pattern="(a+)+$")  # saved before the designer checked patterns
    started = time.monotonic()
    value, error = services.clean_value(field, {"value": "a" * (patterns.PATTERN_INPUT_LIMIT + 1) + "!"})
    assert value is None and error and time.monotonic() - started < 1


def test_a_stored_pattern_that_does_not_compile_does_not_end_in_an_error_page():
    field = text_field(pattern="[unclosed")
    assert services.clean_value(field, {"value": "anything"}) == ("anything", None)


def test_an_email_over_254_characters_is_refused():
    field = FormField(key="mail", label="Mail", field_type="email")
    assert services.clean_value(field, {"value": "a" * 250 + "@x.in"})[1] == "Enter an email address like name@example.com."
    assert services.clean_value(field, {"value": "asha@example.com"}) == ("asha@example.com", None)


def test_a_change_request_obeys_the_same_pattern_and_length(structure, student):
    schema = FormSchema.objects.create(name="MBA profile", lineage="mba-profile", status="published", published_at=timezone.now())
    section = FormSection.objects.create(schema=schema, title="About you", order=1)
    field = FormField.objects.create(section=section, key="roll", label="Roll number", field_type="text", purpose="Records", order=1, validation={"pattern": "^[0-9]{4}$"})
    response = FormResponse.objects.create(student=student, schema=schema, status="verified", data={"roll": "1111"})
    with pytest.raises(ValueError):
        services.request_change(response, field, "x" * 5000, "Typo", student.user)
    with pytest.raises(ValueError):
        services.request_change(response, field, "12ab", "Typo", student.user)
    assert services.request_change(response, field, "2222", "Typo", student.user).new_value == "2222"
