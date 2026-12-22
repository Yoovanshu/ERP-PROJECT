"""The guard for the personal data register.

Every module declares the personal data it holds (`personal_data()`), and lists on purpose what it does NOT declare
(`personal_data_exempt()`, with a reason for each). These tests walk every table of the project and fail when a table points at a person,
or has a column that looks personal, and is in neither list. So a new table cannot ship without somebody deciding what happens to its data
when a person is anonymised, how long it is kept and who sees it.
"""
import re

import pytest
from django.apps import apps

from core import personal_data
from core.modules import ANONYMISE_RULES, PERSONAL_CATEGORIES, PersonalData, registry
from core.personal_engine import rule_parts
from core.personal_validate import problems
from core.retention import SCHEDULE, rules

PEOPLE = {"core.user", "people.student", "people.faculty", "people.staff"}
LOOKS_PERSONAL = re.compile(r"(email|phone|name|address|dob|date_of_birth|aadhaar|photo|signature)", re.I)


def project_models():
    """Every table of the project's own apps (core, portals, ui and the modules), not Django's or Wagtail's."""
    for config in apps.get_app_configs():
        if config.name in ("core", "portals", "ui") or config.name.startswith("modules."):
            yield from config.get_models()


def uncovered(declarations, exempt):
    """The links to a person and the columns that look personal that no declaration and no exemption covers, as sentences."""
    declared = {}
    for item in declarations:
        info = declared.setdefault(item.model, {"fields": set(), "first": set()})
        info["fields"].update(item.fields)
        info["first"].add(item.person.split("__")[0])  # the link from this table towards the person
    found = []
    for model in project_models():
        label = model._meta.label
        if label in exempt:
            continue
        info = declared.get(label, {"fields": set(), "first": set()})
        for field in model._meta.get_fields():
            if field.auto_created and not field.concrete:
                continue  # the other end of a link
            if f"{label}.{field.name}" in exempt:
                continue
            if field.is_relation and field.related_model is not None and field.related_model._meta.label_lower in PEOPLE:
                if field.name not in info["first"] and field.name not in info["fields"]:
                    found.append(f"{label}.{field.name} points at a person")
            elif not field.is_relation and LOOKS_PERSONAL.search(field.name) and field.name not in info["fields"]:
                found.append(f"{label}.{field.name} looks like personal data")
    return found


def all_declarations():
    return [item for _, item in personal_data.declarations()]


# --- the walk over every table ---------------------------------------------------------------------------------------------

def test_every_table_that_points_at_a_person_or_looks_personal_is_declared_or_exempt():
    left = uncovered(all_declarations(), {key: reason for key, (_, reason) in personal_data.exemptions().items()})
    assert not left, ("Decide what happens to this data when a person is anonymised: declare it in the module's personal.py "
                      "(personal_data) or list it with a reason (personal_data_exempt): " + "; ".join(left))


def test_the_walk_has_teeth_it_finds_a_table_when_its_declaration_is_taken_away():
    exempt = {key: reason for key, (_, reason) in personal_data.exemptions().items()}
    without_fees = [item for item in all_declarations() if item.model != "fees.FeeRecord"]
    assert "fees.FeeRecord.student points at a person" in uncovered(without_fees, exempt)
    without_exemption = {key: reason for key, reason in exempt.items() if key != "assessments.Mark.entered_by"}
    assert "assessments.Mark.entered_by points at a person" in uncovered(all_declarations(), without_exemption)
    assert any("core.AuditEvent.actor" in line for line in uncovered(all_declarations(), {}))
    assert "people.Student.email looks like personal data" in uncovered([], {})


def test_the_walk_sees_the_tables_of_every_module():
    labels = {model._meta.label for model in project_models()}
    assert len(labels) > 70
    for module in registry.all():
        if module.key in ("core", "analytics", "portals"):  # core is the app itself; the other two have no tables
            continue
        assert any(label.lower().startswith(f"{module.key}.") for label in labels), module.key


def test_the_audit_log_is_exempt_and_never_declared():
    assert "core.AuditEvent" in personal_data.exemptions()
    reason = personal_data.exemptions()["core.AuditEvent"][1]
    assert "append only" in reason and "To confirm by the university's lawyer" in reason and "complying with law" in reason
    assert not [item for item in all_declarations() if item.model == "core.AuditEvent"]


def test_every_exemption_names_a_real_table_or_column_and_gives_a_reason():
    labels = {model._meta.label: model for model in project_models()}
    for key, (module_key, reason) in personal_data.exemptions().items():
        parts = key.split(".")  # "app.Model" or "app.Model.column"
        label, column = ".".join(parts[:2]), (parts[2] if len(parts) == 3 else "")
        assert len(parts) in (2, 3) and label in labels, f"{module_key}: {key} names no table"
        if column:
            assert column in {field.name for field in labels[label]._meta.get_fields()}, f"{module_key}: {key} names no column"
        assert len(reason.split()) >= 5, f"{module_key}: {key} needs a reason in plain words"
        assert chr(0x2014) not in reason


# --- the declarations themselves -------------------------------------------------------------------------------------------

def test_every_declaration_is_sound_its_tables_fields_person_lookup_rules_and_retention_key_exist():
    bad = [line for item in all_declarations() for line in problems(item)]
    assert not bad, "; ".join(bad)


def test_every_declared_field_exists_on_its_model():
    for item in all_declarations():
        model = apps.get_model(item.model)
        names = {field.name for field in model._meta.get_fields()}
        assert set(item.fields) <= names, f"{item.model}: {sorted(set(item.fields) - names)}"


def test_every_retention_key_is_in_the_schedule_and_the_schedule_is_complete():
    keys = {item.retention for item in all_declarations()}
    assert keys <= set(SCHEDULE), f"Unknown retention keys: {sorted(keys - set(SCHEDULE))}"
    for key, rule in SCHEDULE.items():
        assert rule.key == key and rule.description and rule.legal_note and rule.confirm, key
        assert rule.kind in ("permanent", "years", "days_after_off", "outside"), key
    assert set(rules()) == set(SCHEDULE)


def test_every_rule_is_one_of_the_five_and_a_keep_gives_its_reason():
    for item in all_declarations():
        assert item.category in PERSONAL_CATEGORIES, item
        for name, rule in item.anonymise.items():
            kind, argument = rule_parts(rule)
            assert kind in ANONYMISE_RULES, f"{item.model}.{name}: {rule}"
            if kind == "keep":
                assert len(argument.split()) >= 4, f"{item.model}.{name}: say why it is kept"


def test_a_declaration_that_is_wrong_is_reported_in_plain_words():
    wrong = PersonalData("people.Student", ["nope", "full_name", "email"], "gossip", "x", "y", "forever", "user", {"full_name": "keep", "email": "null"})
    text = " | ".join(problems(wrong))
    assert "category 'gossip'" in text and "retention 'forever'" in text
    assert "no column 'nope'" in text and "'keep' needs a reason" in text and "'null' needs a column that may be empty" in text
    assert "no such table" in " ".join(problems(PersonalData("people.Nobody", [], "identity", "x", "y", "fees", "user")))
    assert "does not lead to core.User" in " ".join(problems(PersonalData("people.Student", ["full_name"], "identity", "x", "y", "fees", "programme", {"full_name": "blank"})))
    unique = PersonalData("people.Faculty", ["slug"], "identity", "x", "y", "fees", "user", {"slug": "blank"})
    assert "unique column" in " ".join(problems(unique))


def test_every_module_with_a_personal_py_hands_it_to_the_registry():
    import importlib

    for module in registry.all():
        if module.key == "core":
            continue
        try:
            personal = importlib.import_module(f"modules.{module.key}.personal")
        except ModuleNotFoundError:
            assert not module.personal_data() and not module.personal_data_exempt(), module.key
            continue
        assert module.personal_data() == personal.DECLARATIONS, module.key
        assert module.personal_data_exempt() == personal.EXEMPT, module.key


def test_the_modules_that_hold_people_declare_something():
    declared = {module.key for module, _ in personal_data.declarations()}
    assert {"core", "people", "profiles", "attendance", "assessments", "fees", "services", "grievance", "phd", "bookings", "electives", "notices",
            "academics"} <= declared
    assert declared.isdisjoint({"placements", "spaces", "timetable", "website", "analytics"})  # they hold no person's data of their own


def test_a_module_without_personal_data_needs_no_code():
    from core.modules import FCBModule

    plain = FCBModule()
    assert plain.personal_data() == [] and plain.personal_data_exempt() == {}
    assert plain.export_personal_data(None) == {} and plain.anonymise_personal_data(None, "x", None) == {}


@pytest.mark.parametrize("module", registry.all(), ids=lambda module: module.key)
def test_who_sees_and_purpose_are_plain_sentences(module):
    for item in module.personal_data():
        assert len(item.purpose.split()) >= 3 and len(item.who_sees.split()) >= 2, f"{item.model} {item.fields}"
        assert chr(0x2014) not in item.purpose + item.who_sees + item.note
