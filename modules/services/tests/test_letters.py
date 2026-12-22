"""Letter wording is locked down: a template cannot print the account behind a student, cannot load another template or a tag
library, cannot carry script, and every seeded letter still renders exactly as it did before."""
import re

import pytest
from django.template import Context, Template, Variable, VariableDoesNotExist
from django.urls import reverse

from core import approvals
from modules.services import letters, services
from modules.services.forms import TemplateForm
from modules.services.models import DocumentTemplate, IssuedDocument
from modules.services.seed import TEMPLATES

from .samples import PROFILE


def body_of(html, context):
    return letters.render_body(html, context)


# --- plain values only ---------------------------------------------------------------------------------------------------

def test_a_letter_cannot_print_the_sign_in_account_behind_a_student(request_for, student):
    assert student.user.password and student.user.email  # there is something to leak
    context = services.document_context(student, request_for, "FCB/T/1", "tok")
    html = ("[{{ student.user.password }}][{{ student.user.email }}][{{ request.student.user.email }}][{{ request.student.user.password }}]"
            "[{{ student.user.two_step_secret }}][{{ request.service_type.approval_policy.key }}][{{ student.photo.owner.password }}]")
    assert body_of(html, context) == "[][][][][][][]"


def test_even_a_model_object_handed_to_the_renderer_is_blanked(request_for, student):
    html = "[{{ student.user.password }}][{{ student.full_name }}][{{ req.student.user.email }}][{{ rows }}]"
    assert body_of(html, {"student": student, "req": request_for, "rows": student.service_requests}) == "[][][][]"


def test_the_context_holds_only_plain_values(request_for, student):
    plain = (str, int, float, bool, type(None), dict, list)

    def check(value):
        assert isinstance(value, plain) or hasattr(value, "isoformat"), type(value)
        if isinstance(value, dict):
            for key, item in value.items():
                assert isinstance(key, str)
                check(item)
        if isinstance(value, list):
            for item in value:
                check(item)

    for value in services.document_context(student, request_for, "FCB/T/1", "tok").values():
        check(value)


def test_what_students_type_is_escaped():
    html = "<p>{{ details.organisation }}</p>"
    assert body_of(html, {"details": {"organisation": "<b>Acme</b> & <script>x</script>"}}) == "<p>&lt;b&gt;Acme&lt;/b&gt; &amp; &lt;script&gt;x&lt;/script&gt;</p>"


# --- refused wording ---------------------------------------------------------------------------------------------------------

REFUSED = [
    "{% load humanize %}", "{%load static%}", "{%- load static %}", "{%   LOAD static %}",
    "{% include 'services/pdf/letter.html' %}", "{%include 'x'%}", '{% extends "base.html" %}', "{% block x %}{% endblock %}",
    "{% debug %}", '{% ssi "/etc/passwd" %}', "{% csrf_token %}", "{% url 'core:login' %}",
    "{% autoescape off %}{{ details.x }}{% endautoescape %}", "{{ details.x|safe }}", "{{ details.x | safeseq }}", "{% if a %}{{ b|safe }}{% endif %}",
    "<script>alert(1)</script>", "<SCRIPT src=x></SCRIPT>", "< script>x</script>", "<iframe src=x></iframe>", "<frame src=x>", "<object data=x></object>",
    "<embed src=x>", "<link rel=stylesheet href=x>", "<meta http-equiv=refresh content=0>", "<base href=x>", "<style>p{}</style>", "<form action=x>",
    '<p onclick="x()">hi</p>', "<img src=x onerror=alert(1)>", '<p\nONMOUSEOVER = "x">hi</p>', "<p {% if 1 > 0 %}onclick=x{% endif %}>hi</p>",
    '<a href="javascript:alert(1)">x</a>', '<a href="java&#115;cript:alert(1)">x</a>', '<a href=" jav\tascript:x">x</a>',
    '<a href="data:text/html;base64,PHNjcmlwdD4=">x</a>', "{% frobnicate %}", "{{ x|nosuchfilter }}", "{% if x %}never closed",
]


@pytest.mark.parametrize("html", REFUSED)
def test_forbidden_wording_is_refused_when_checked_saved_and_rendered(html, db):
    assert letters.template_problems(html), html
    with pytest.raises(letters.LetterProblem):
        body_of(html, {})
    form = TemplateForm({"name": "T", "page_size": "A4", "html": html, "css": ""})
    assert not form.is_valid() and "html" in form.errors
    with pytest.raises(letters.LetterProblem):
        services.render_document(DocumentTemplate(key="t", name="T", html=html), {"serial_no": "S"})


ALLOWED = [
    "<p>Dear {{ student.full_name }},</p>", "{% if student.is_phd %}scholar{% else %}student{% endif %}", "{% for k, v in details.items %}{{ k }}{% endfor %}",
    "{{ today }} {% now 'Y' %} {{ their|capfirst }}", '<p style="color: red; text-align: justify">x</p>', '<img src="{{ photo }}" alt="">',
    '<a href="https://commerce.du.ac.in">site</a>', "<p>Signed on behalf of the Dean. Terms: a=b, c = d. Condition = fine.</p>",
    "{% if student.batch.intake_year < 2025 %}old{% endif %}", "<p>JavaScript courses are offered.</p>", "<table><tr><td>x</td></tr></table>",
    "<svg viewBox='0 0 4 4'><circle cx='2' cy='2' r='1'/></svg>",
]


@pytest.mark.parametrize("html", ALLOWED)
def test_ordinary_wording_is_accepted(html):
    assert letters.template_problems(html) == [], html


@pytest.mark.parametrize("seed_html", [row[3] for row in TEMPLATES])
def test_the_seeded_letters_pass_the_checks(seed_html):
    assert letters.template_problems(seed_html) == []


def test_a_tag_put_together_at_render_time_is_caught_in_the_finished_page():
    html = "<scr{{ details.x }}ipt>alert(1)</scr{{ details.x }}ipt>"
    assert letters.template_problems(html) == []  # nothing forbidden is written out in the wording itself
    with pytest.raises(letters.LetterProblem, match="not allowed"):
        body_of(html, {"details": {"x": ""}})


def test_a_letter_that_nests_too_deeply_or_fails_while_filling_in_is_refused_with_a_reason_not_a_crash():
    assert letters.template_problems("<p {% if a %}x" * 2000) == ["The letter nests tags too deeply to be read."]
    assert "too long" in letters.template_problems("x" * (letters.MAX_HTML + 1))[0]
    with pytest.raises(letters.LetterProblem, match="could not be filled in"):
        body_of("{% for i in n %}x{% endfor %}", {"n": 5})


def test_the_closed_engine_has_no_include_extends_or_libraries():
    engine = letters.LETTER_ENGINE
    assert engine.loaders == [] and engine.template_libraries == {}
    names = {name for library in engine.template_builtins for name in library.tags}
    assert {"if", "for", "with", "now"} <= names and not {"include", "extends", "block", "load_static", "static", "icon", "chip"} & names
    from django.template import TemplateSyntaxError

    for html in ("{% include 'x' %}", "{% extends 'x' %}", "{% load static %}", "{{ 3|fulldate }}", "{% icon 'x' %}"):
        with pytest.raises(TemplateSyntaxError):
            engine.from_string(html)


def test_extra_styling_is_checked():
    for css in ("</style><script>alert(1)</script>", "@import url(x.css);", "p { background: url(http://169.254.169.254/x.png) }",
                "p { background: url('file:///etc/passwd') }", "p { width: expression(alert(1)) }", "p { x: javascript:y }"):
        assert letters.css_problems(css), css
    assert letters.css_problems('p { color: red } li::before { content: "\\2022" } b { background: url(data:image/png;base64,AAAA) }') == []
    assert letters.css_problems("") == []
    assert letters.css_problems("p{}" * 5000)  # too long


def test_a_bad_stored_template_leaves_the_request_approved_and_the_office_sees_why(request_for, student, office, client, pdf_engine):
    DocumentTemplate.objects.filter(key="bonafide").update(html="{% load humanize %}<p>x</p>")  # saved before the checks existed
    assert approvals.decide(office, request_for, "approve") == "approved"
    request_for.refresh_from_db()
    assert request_for.status == "approved" and not IssuedDocument.objects.filter(request=request_for).exists()
    client.force_login(office)
    session = client.session
    session["two_step_ok"] = True
    session.save()
    page = client.post(reverse("services:office_request", args=[request_for.pk]), {"action": "issue"}, follow=True)
    assert page.status_code == 200 and "This letter template cannot be used" in page.content.decode()


# --- every demo letter keeps every merge field -----------------------------------------------------------------------------

def old_style_context(student, req):
    """What document_context returned before letters got plain values: the same names, with the model objects in them."""
    context = services.document_context(student, req, "FCB/T/1", "tok")
    context.update(student=student, programme=student.programme, batch=student.batch, section=student.section, request=req)
    context["profile"] = services.profile_values(student)  # the plain dictionary of answers, as before
    return context


def resolve(name, context):
    try:
        return Variable(name).resolve(Context(context))
    except VariableDoesNotExist:
        return ""


def squash(text):
    return re.sub(r"\s+", " ", text).strip()


@pytest.mark.parametrize("key", [row[0] for row in TEMPLATES])
def test_every_demo_letter_renders_exactly_as_before_for_every_kind_of_student(key, request_for, student, structure, make_user, monkeypatch):
    from modules.academics.models import Batch, Programme, Section
    from modules.people.models import Student

    phd = Programme.objects.create(code="phd", short_name="PhD", name="PhD in Commerce", student_type_id="PHD", level="doctoral", order=5)
    batch = Batch.objects.create(programme=phd, label="2024", intake_year=2024, expected_end_year=2029)
    scholar = Student.objects.create(user=make_user("scholar@test.example", "student"), student_type_id="PHD", programme=phd, batch=batch,
                                     section=Section.objects.create(batch=batch, label=""), full_name="Kiran Das", status="active")
    template = DocumentTemplate.objects.get(key=key)
    details = {"organisation": "Kestrel Data Labs", "starts_on": "4 January 2027", "ends_on": "12 February 2027", "study_title": "Cash & habits",
               "ethics_ref": "ETH-2026-0007"}
    for who, profile in ((student, PROFILE), (student, {}), (student, {"gender": "Male", "fathers_name": "Ravi"}), (scholar, PROFILE)):
        monkeypatch.setattr(services, "profile_values", lambda s, profile=profile: dict(profile))
        context = old_style_context(who, request_for if who is student else None)
        context.update(purpose="Passport application", details=details)
        legacy = squash(Template(template.html).render(Context(context, autoescape=True)))
        new_context = services.document_context(who, request_for if who is student else None, "FCB/T/1", "tok")
        new_context.update(purpose="Passport application", details=details)
        assert squash(letters.render_body(template.html, new_context)) == legacy


def test_every_listed_merge_field_gives_the_same_words_as_before(request_for, student):
    old = old_style_context(student, request_for)
    new = services.document_context(student, request_for, "FCB/T/1", "tok")
    filled = 0
    for name, _meaning in services.MERGE_FIELDS:
        if "<key>" in name:
            name = "details.note"
        before, after = resolve(name, old), resolve(name, new)
        assert str(after) == str(before), name
        filled += bool(str(after))
    assert filled == len(services.MERGE_FIELDS)  # the demo student has a value for every one of them
    for name in ("profile.fathers_name", "profile.mothers_name", "dob", "relation", "their", "them", "semester", "year_of_study"):
        assert resolve(name, new), name
    assert str(resolve("student", new)) == "Asha Rao" and str(resolve("programme", new)) == str(student.programme)
    assert str(resolve("batch", new)) == str(student.batch) and resolve("request.ref_no", new) == request_for.ref_no
