"""What lands in the audit log from the maintainer admin and the website editor, the before and after helper, and the Audit log page."""
import datetime
import decimal
import uuid

import pytest
from django.contrib import admin
from django.contrib.auth.models import Group
from django.urls import path, reverse
from django.utils import timezone

from core import audit
from core.admin_audit import AuditedAdminMixin
from core.models import ApprovalPolicy, ApprovalStep, AuditEvent, Role, User


@pytest.fixture
def maintainer(db):
    return User.objects.create_superuser(email="maintainer@test.example", password="fcb-test-2026", first_name="Mina")


@pytest.fixture
def admin_client(client, maintainer):
    client.force_login(maintainer)
    return client


def admin_events():
    return list(AuditEvent.objects.filter(action="admin_change").order_by("id"))


# --- audit.diff -------------------------------------------------------------------------------------------------------------

def test_diff_lists_only_the_keys_that_changed():
    result = audit.diff({"a": 1, "b": 2, "same": "x"}, {"a": 1, "b": 3, "same": "x"})
    assert result == {"before": {"b": 2}, "after": {"b": 3}}


def test_diff_leaves_a_missing_key_out_of_that_side():
    assert audit.diff({}, {"new": 1}) == {"before": {}, "after": {"new": 1}}
    assert audit.diff({"gone": 1}, {}) == {"before": {"gone": 1}, "after": {}}
    assert audit.diff(None, None) == {"before": {}, "after": {}}


def test_diff_makes_every_value_json_safe(roles):
    when = datetime.datetime(2026, 10, 18, 9, 30, tzinfo=datetime.timezone.utc)
    token = uuid.uuid4()
    role = Role.objects.get(key="dean")
    result = audit.diff({}, {"on": datetime.date(2026, 10, 18), "at": when, "fee": decimal.Decimal("1200.50"), "id": token,
                             "role": role, "tags": {"b", "a"}, "nested": {"d": datetime.date(2026, 1, 2)}, "t": (1, 2)})
    assert result["after"] == {"on": "2026-10-18", "at": "2026-10-18T09:30:00+00:00", "fee": "1200.50", "id": str(token), "role": "dean",
                               "tags": ["a", "b"], "nested": {"d": "2026-01-02"}, "t": [1, 2]}
    import json

    json.dumps(result)  # nothing left that JSON cannot hold


def test_diff_never_writes_a_restricted_looking_value_in_clear_text():
    result = audit.diff({"password": "old-secret", "aadhaar_last4": "1234", "category": "SC", "phone": "1"},
                        {"password": "new-secret", "aadhaar_last4": "5678", "category": "OBC", "phone": "2"})
    assert result["before"] == {"password": "[hidden]", "aadhaar_last4": "[hidden]", "category": "[hidden]", "phone": "1"}
    assert result["after"]["phone"] == "2" and "new-secret" not in str(result) and "5678" not in str(result) and "OBC" not in str(result)


def test_diff_hides_the_keys_the_caller_names():
    assert audit.diff({"salary": 1}, {"salary": 2}, hide=("salary",)) == {"before": {"salary": "[hidden]"}, "after": {"salary": "[hidden]"}}


# --- the maintainer admin ---------------------------------------------------------------------------------------------------

def test_adding_in_the_django_admin_writes_an_admin_change_event(admin_client, maintainer):
    response = admin_client.post("/django-admin/core/role/add/", {"key": "auditor", "name": "Auditor", "description": "Reads logs"})
    assert response.status_code == 302
    event = admin_events()[-1]
    assert event.actor == maintainer and event.object_type == "core.Role" and event.object_id == "auditor"
    assert event.summary == "Added role 'Auditor' in the maintainer admin"
    assert event.changes["before"] == {} and event.changes["after"]["name"] == "Auditor"


def test_changing_in_the_django_admin_records_before_and_after(admin_client, roles):
    response = admin_client.post("/django-admin/core/role/dean/change/", {"key": "dean", "name": "The Dean", "description": ""})
    assert response.status_code == 302
    event = admin_events()[-1]
    assert event.summary == "Changed role 'The Dean' in the maintainer admin"
    assert event.changes == {"before": {"name": "Dean"}, "after": {"name": "The Dean"}}


def test_deleting_in_the_django_admin_is_recorded_before_it_happens(admin_client, roles):
    Role.objects.create(key="temp-role", name="Temporary")
    response = admin_client.post("/django-admin/core/role/temp-role/delete/", {"post": "yes"})
    assert response.status_code == 302 and not Role.objects.filter(key="temp-role").exists()
    event = admin_events()[-1]
    assert event.summary == "Deleted role 'Temporary' in the maintainer admin" and event.changes["before"]["name"] == "Temporary"


def test_the_bulk_delete_action_writes_one_event_per_object(admin_client, roles):
    for key in ("one", "two"):
        Role.objects.create(key=key, name=key.title())
    response = admin_client.post("/django-admin/core/role/", {"action": "delete_selected", "_selected_action": ["one", "two"], "post": "yes"})
    assert response.status_code == 302
    assert [e.object_id for e in admin_events()] == ["one", "two"]


def test_editing_an_account_in_the_django_admin_is_recorded_with_its_values(admin_client, student):
    response = admin_client.post(reverse("admin:core_user_change", args=[student.user.pk]),
                                 {"first_name": "Asha", "last_name": "Rao", "phone": "9999900000", "is_active": "on",
                                  "role_assignments-TOTAL_FORMS": 0, "role_assignments-INITIAL_FORMS": 0,
                                  "role_assignments-MIN_NUM_FORMS": 0, "role_assignments-MAX_NUM_FORMS": 1000})
    assert response.status_code == 302
    event = admin_events()[-1]
    assert event.object_type == "core.User" and event.object_id == str(student.user.pk)
    assert event.changes["before"] == {"last_name": "", "phone": ""}
    assert event.changes["after"] == {"last_name": "Rao", "phone": "9999900000"}
    assert "password" not in str(event.changes).lower()


# The real approval chain screens are read-only now, so the audit of a step added through an inline is proved on a probe admin
# site that has the mixin and an editable inline, as any ModelAdmin with inlines would.
class ProbeStepInline(admin.TabularInline):
    model = ApprovalStep
    extra = 0


class ProbePolicyAdmin(AuditedAdminMixin, admin.ModelAdmin):
    list_display = ["name", "key"]
    inlines = [ProbeStepInline]


probe_site = admin.AdminSite(name="probe")
probe_site.register(ApprovalPolicy, ProbePolicyAdmin)
urlpatterns = [path("probe/", probe_site.urls)]


@pytest.mark.urls(__name__)
def test_a_step_added_through_an_inline_of_an_audited_admin_is_recorded_with_its_parent(admin_client, roles):
    policy = ApprovalPolicy.objects.create(key="leave-test", name="Leave test")
    response = admin_client.post(reverse("probe:core_approvalpolicy_change", args=[policy.pk]), {
        "key": "leave-test", "name": "Leave test renamed", "description": "",
        "steps-TOTAL_FORMS": 1, "steps-INITIAL_FORMS": 0, "steps-MIN_NUM_FORMS": 0, "steps-MAX_NUM_FORMS": 1000,
        "steps-0-order": 1, "steps-0-label": "Office", "steps-0-role": "office_staff", "steps-0-scope": "any"})
    assert response.status_code == 302
    event = admin_events()[-1]
    assert event.changes["after"] == {"name": "Leave test renamed"}
    (inline,) = event.changes["inlines"]
    assert inline["inline"] == "core.ApprovalStep" and inline["removed"] is False
    assert inline["after"]["label"] == "Office" and inline["after"]["role"] == "office_staff"


def test_the_approval_chains_in_the_django_admin_can_be_looked_at_but_not_changed(admin_client, roles):
    """A chain changes only on the Dean's page, where the change is audited and the super admins are told."""
    policy = ApprovalPolicy.objects.create(key="leave-test", name="Leave test")
    step = ApprovalStep.objects.create(policy=policy, order=1, label="Office", role_id="office_staff", scope="any")
    reverse("admin:index")
    shown = admin_client.get(reverse("admin:core_approvalpolicy_change", args=[policy.pk]))
    assert shown.status_code == 200 and b"Leave test" in shown.content and b"Office" in shown.content
    assert b"_save" not in shown.content and b"Save and continue" not in shown.content  # no save button, no add-another row, no delete link
    assert b'name="steps-0-label"' not in shown.content and b'name="name"' not in shown.content  # shown as text, no input to type in
    assert admin_client.get(reverse("admin:core_approvalpolicy_changelist")).status_code == 200
    posted = admin_client.post(reverse("admin:core_approvalpolicy_change", args=[policy.pk]), {
        "key": "leave-test", "name": "Renamed by the maintainer", "description": "",
        "steps-TOTAL_FORMS": 2, "steps-INITIAL_FORMS": 1, "steps-MIN_NUM_FORMS": 0, "steps-MAX_NUM_FORMS": 1000,
        "steps-0-id": str(step.pk), "steps-0-policy": str(policy.pk), "steps-0-order": 1, "steps-0-label": "Swapped", "steps-0-role": "dean", "steps-0-scope": "any",
        "steps-1-order": 2, "steps-1-label": "Added", "steps-1-role": "dean", "steps-1-scope": "any"})
    assert posted.status_code == 403
    policy.refresh_from_db()
    step.refresh_from_db()
    assert policy.name == "Leave test" and step.label == "Office" and step.role_id == "office_staff" and policy.steps.count() == 1
    assert admin_client.get(reverse("admin:core_approvalpolicy_add")).status_code == 403
    assert admin_client.post(reverse("admin:core_approvalpolicy_delete", args=[policy.pk]), {"post": "yes"}).status_code == 403
    assert ApprovalPolicy.objects.filter(pk=policy.pk).exists() and not admin_events()


def test_a_group_registered_by_django_itself_is_audited_too(admin_client):
    reverse("admin:index")  # builds the admin's URLs, which is when every registered class gets the audit mixin
    response = admin_client.post("/django-admin/auth/group/add/", {"name": "Editors of nothing", "permissions": []})
    assert response.status_code == 302 and Group.objects.filter(name="Editors of nothing").exists()
    assert admin_events()[-1].summary == "Added group 'Editors of nothing' in the maintainer admin"


def test_every_registered_admin_class_is_audited():
    reverse("admin:index")
    plain = [model._meta.label for model, model_admin in admin.site._registry.items() if not isinstance(model_admin, AuditedAdminMixin)]
    assert plain == []
    assert len(admin.site._registry) >= 8  # the project's own classes and the ones Django and taggit register


# --- the website editor -------------------------------------------------------------------------------------------------------

def test_a_website_editor_action_is_written_to_the_audit_log(roles, make_user):
    from wagtail import log_actions

    editor = make_user("editor@test.example", "website_editor")
    role = Role.objects.get(key="dean")
    log_actions.log(role, "wagtail.edit", user=editor)
    event = AuditEvent.objects.get(action="cms_change")
    assert event.actor == editor and event.changes == {"wagtail_action": "wagtail.edit"}
    assert event.summary == "Website editor: wagtail.edit on role 'Dean'"


def test_editors_comments_are_not_audited(roles, make_user):
    from wagtail import log_actions

    log_actions.log(Role.objects.get(key="dean"), "wagtail.comments.create", user=make_user("c@test.example"))
    assert not AuditEvent.objects.filter(action="cms_change").exists()


# --- the Audit log page -------------------------------------------------------------------------------------------------------

@pytest.fixture
def office_client(client, office):
    client.force_login(office)
    session = client.session
    session["two_step_ok"] = True
    session.save()
    return client


def test_the_audit_page_says_the_chain_was_never_checked_until_the_job_has_run(office_client):
    page = office_client.get(reverse("core:settings_audit")).content.decode()
    assert "The chain has not been checked yet" in page


def test_the_audit_page_shows_the_full_date_of_the_last_intact_check(office_client):
    audit.anchor_job()
    page = office_client.get(reverse("core:settings_audit")).content.decode()
    today = timezone.localdate()
    assert f"Chain intact as of {today:%A}, {today.day} {today:%B %Y}." in page
    assert "tone-neem" in page


def test_the_audit_page_warns_when_the_daily_check_stopped_running(office_client):
    audit.anchor_job()
    old = (timezone.now() - datetime.timedelta(days=3)).isoformat()
    from django.core.cache import cache

    from core import audit_verify

    cache.set(audit_verify.STATUS_KEY, dict(audit_verify.last_status(), at=old), 60)
    assert "but the daily check has not run since" in office_client.get(reverse("core:settings_audit")).content.decode()


def test_the_audit_page_says_so_when_the_chain_is_broken(office_client):
    first = audit.log("create", summary="first")
    audit.log("create", summary="second")
    from django.db import connection

    with connection.cursor() as cursor:
        cursor.execute("UPDATE core_auditevent SET summary = 'tampered' WHERE id = %s", [first.id])
    audit.anchor_job()
    page = office_client.get(reverse("core:settings_audit")).content.decode()
    assert "Chain check failed" in page and "tone-alert" in page


def test_the_page_names_the_new_actions_and_shows_them(office_client, student):
    for action in ("view_file", "demo_login", "admin_change", "cms_change", "role_granted", "role_ended"):
        audit.log(action, summary=f"Sample {action}", actor=student.user)
    page = office_client.get(reverse("core:settings_audit"), {"action": "view_file"}).content.decode()
    assert "Opened a private file" in page and "Sample view_file" in page and "Sample demo_login" not in page
    everything = office_client.get(reverse("core:settings_audit")).content.decode()
    for label in ("Demo sign-in", "Changed in the maintainer admin", "Changed in the website editor", "Role given", "Role ended"):
        assert label in everything
    assert "chip--warn" in everything and "chip--good" in everything and "chip--lilac" in everything
