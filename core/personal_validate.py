"""Check a declaration of personal data against the real tables, and say what is wrong in plain words.

`problems(declaration)` returns a list of sentences; an empty list means the declaration is sound. The guard tests
(core/tests/test_personal_data_registry.py) run it over every declaration of every module, so a column that is renamed, a rule that cannot
work on its column or a retention key that does not exist fails the build instead of failing on the day a person is anonymised.
"""
from django.apps import apps
from django.db import models

from .modules import ANONYMISE_RULES, PERSONAL_CATEGORIES
from .personal_engine import points_at_files, rule_parts, scrub_text

USER = "core.User"
PERSON_FIELD_TYPES = (models.CharField, models.TextField, models.JSONField, models.BinaryField)


def resolve(model, path):
    """The last column of a lookup path such as "student__user", following the links. Raises LookupError when a step does not exist."""
    field = None
    for step in path.split("__"):
        if step == "pk":
            field = model._meta.pk
            continue
        try:
            field = model._meta.get_field(step)
        except Exception as error:  # noqa: BLE001 - FieldDoesNotExist, whatever the Django version calls it
            raise LookupError(f"{model._meta.label} has no column {step!r}") from error
        if field.is_relation and field.related_model is not None:
            model = field.related_model
    return field


def _rule_problem(field, name, rule):
    kind, argument = rule_parts(rule)
    where = f"{field.model._meta.label}.{name}"
    if kind not in ANONYMISE_RULES:
        return f"{where}: unknown rule {rule!r}"
    if kind == "keep":
        return "" if argument.strip() else f"{where}: 'keep' needs a reason (use keep('why'))"
    if isinstance(field, models.FileField):
        return "" if kind in ("blank", "null") else f"{where}: a file column can only be 'blank' or 'null'"
    if field.many_to_many:
        return "" if points_at_files(field) and kind == "keep" else f"{where}: a many-to-many link can only be kept (its files are sealed)"
    if points_at_files(field):
        return "" if kind in ("blank", "null") else f"{where}: a link to a private upload can only be 'keep', 'blank' or 'null'"
    if field.is_relation:
        return f"{where}: a link to another table can only be kept"
    if kind == "null":
        return "" if field.null else f"{where}: 'null' needs a column that may be empty"
    if kind == "hash":
        if not isinstance(field, models.CharField):
            return f"{where}: 'hash' works on text columns only"
        needed = 42 if isinstance(field, models.EmailField) else 23  # the length of the stand-in text (core/personal_engine.py: pseudonym)
        return "" if field.max_length >= needed else f"{where}: too short for 'hash' (needs {needed} characters)"
    if kind in ("scrub", "filename"):
        needed = len(scrub_text()) + 5 if kind == "scrub" else 12  # the sentence with a long day name, or "file." and an extension
        suitable = isinstance(field, (models.CharField, models.TextField)) or (kind == "scrub" and isinstance(field, models.JSONField))
        if not suitable or field.unique or (getattr(field, "max_length", None) or 10**9) < needed:
            return f"{where}: '{kind}' needs a text column (or a JSON column for 'scrub') that is not unique and holds {needed} characters"
        return ""
    if field.unique:
        return f"{where}: a unique column can only be 'hash' or 'keep', or every row would get the same value"
    if kind == "placeholder" and (not isinstance(field, (models.CharField, models.TextField)) or len(argument or "Removed") > (field.max_length or 10**9)):
        return f"{where}: 'placeholder' needs a text column long enough for the text"
    if kind == "blank" and not isinstance(field, PERSON_FIELD_TYPES) and not field.null:
        return f"{where}: 'blank' needs a text, list, object or empty-able column"
    return ""


def problems(declaration):
    """Everything wrong with one declaration, as a list of sentences (empty when it is sound)."""
    from .retention import rules

    found, label = [], declaration.model
    try:
        model = apps.get_model(label)
    except (LookupError, ValueError):
        return [f"{label}: no such table"]
    if declaration.category not in PERSONAL_CATEGORIES:
        found.append(f"{label}: category {declaration.category!r} is not one of {', '.join(PERSONAL_CATEGORIES)}")
    if declaration.retention not in rules():
        found.append(f"{label}: retention {declaration.retention!r} is not a rule in core/retention.py")
    if not declaration.purpose.strip() or not declaration.who_sees.strip():
        found.append(f"{label}: purpose and who_sees must be written")
    try:
        end = resolve(model, declaration.person)
        if not (end.is_relation and end.related_model._meta.label == USER) and not (model._meta.label == USER and declaration.person == "pk"):
            found.append(f"{label}: person {declaration.person!r} does not lead to core.User")
    except LookupError as error:
        found.append(f"{label}: person: {error}")
    try:
        resolve(model, declaration.clock)  # a table without `created_at` names its own clock column
    except LookupError as error:
        found.append(f"{label}: clock: {error}")
    for name in declaration.fields:
        try:
            field = model._meta.get_field(name)
        except Exception:  # noqa: BLE001
            found.append(f"{label}: no column {name!r}")
            continue
        if name not in declaration.anonymise:
            found.append(f"{label}.{name}: no anonymise rule")
            continue
        problem = _rule_problem(field, name, declaration.anonymise[name])
        if problem:
            found.append(problem)
    found += [f"{label}: a rule for {name!r}, which is not in fields" for name in declaration.anonymise if name not in declaration.fields]
    return found
