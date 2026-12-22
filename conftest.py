"""Shared test fixtures: a small academic structure, people with roles, and a hall.

    def test_something(structure, student, faculty, office):
        structure["group"]      # a TeachingGroup for structure["section"]
        student.user            # signed-in student (role "student")
        faculty.user            # faculty member teaching structure["group"]
        office                  # a User with the office_staff role
"""
import datetime

import pytest
from django.utils import timezone


@pytest.fixture
def roles(db):
    from core.models import Role

    keys = ["student", "office_bearer", "class_rep", "faculty", "programme_coordinator", "phd_coordinator",
            "faculty_advisor", "office_staff", "dean", "website_editor", "super_admin", "grievance_committee", "ethics_committee",
            "data_protection_officer"]
    for key in keys:
        Role.objects.get_or_create(key=key, defaults={"name": key.replace("_", " ").capitalize()})
    return keys


@pytest.fixture
def make_user(db, roles):
    from core.models import User
    from core.services import assign_role

    def _make(email, *role_keys, first_name="Test", scope=None, password="fcb-test-2026"):
        user = User.objects.create_user(email=email, password=password, first_name=first_name)
        for key in role_keys:
            if scope and key in scope:
                assign_role(user, key, scope[key][0], scope[key][1])
            else:
                assign_role(user, key)
        return user

    return _make


@pytest.fixture
def structure(db):
    from modules.academics.models import (AcademicYear, Batch, Course, CourseOffering, Programme, Section, StudentType,
                                          TeachingGroup, Term)

    for order, (key, name) in enumerate([("MBA", "MBA"), ("MCOM", "M.Com"), ("PHD", "PhD")]):
        StudentType.objects.get_or_create(key=key, defaults={"name": name, "order": order})
    today = timezone.localdate()
    year = AcademicYear.objects.create(label="2026-27", starts_on=today - datetime.timedelta(days=90),
                                       ends_on=today + datetime.timedelta(days=270), is_current=True)
    term = Term.objects.create(academic_year=year, kind="odd", label="Semester I and III", is_current=True,
                               starts_on=today - datetime.timedelta(days=60), ends_on=today + datetime.timedelta(days=60))
    programme = Programme.objects.create(code="mba-ba", short_name="MBA (BA)", name="MBA (Business Analytics)",
                                         student_type_id="MBA", colour="marigold", order=1)
    mcom = Programme.objects.create(code="mcom", short_name="M.Com", name="Master of Commerce", student_type_id="MCOM",
                                    colour="neem", order=4)
    batch = Batch.objects.create(programme=programme, label="2025-27", intake_year=2025, expected_end_year=2027)
    section = Section.objects.create(batch=batch, label="", capacity=60)
    mcom_batch = Batch.objects.create(programme=mcom, label="2026-28", intake_year=2026, expected_end_year=2028)
    mcom_section = Section.objects.create(batch=mcom_batch, label="A", capacity=60)
    course = Course.objects.create(code="MBABACC303", title="Artificial Intelligence and Machine Learning")
    offering = CourseOffering.objects.create(course=course, term=term, programme=programme)
    group = TeachingGroup.objects.create(offering=offering, label="MBA (BA) 2025-27")
    group.sections.add(section)
    return {"year": year, "term": term, "programme": programme, "batch": batch, "section": section,
            "mcom": mcom, "mcom_batch": mcom_batch, "mcom_section": mcom_section,
            "course": course, "offering": offering, "group": group}


@pytest.fixture
def student(structure, make_user):
    from modules.people.models import Student

    user = make_user("student@test.example", "student", first_name="Asha")
    return Student.objects.create(user=user, student_type_id="MBA", programme=structure["programme"], batch=structure["batch"],
                                  section=structure["section"], full_name="Asha Rao", email=user.email, status="active",
                                  classifier_confirmed=True)


@pytest.fixture
def faculty(structure, make_user):
    from modules.academics.models import TeachingAssignment
    from modules.people.models import Faculty

    user = make_user("faculty@test.example", "faculty", first_name="Meera")
    person = Faculty.objects.create(user=user, title="Dr.", full_name="Meera Test", designation="assistant_professor", is_public=False)
    TeachingAssignment.objects.create(group=structure["group"], faculty=person)
    return person


@pytest.fixture
def office(make_user):
    return make_user("office@test.example", "office_staff", first_name="Neha")


@pytest.fixture
def venue(db):
    from modules.spaces.models import Venue

    return Venue.objects.create(name="Hall 1", kind="lecture_hall", capacity=80, facilities=["projector", "ac"],
                                bookable_by=["faculty", "office_bearer", "office_staff"], min_notice_hours=0)


@pytest.fixture
def aware():
    """aware(day_offset, "HH:MM") -> timezone-aware datetime in Asia/Kolkata."""
    def _aware(days, hhmm):
        hour, minute = map(int, hhmm.split(":"))
        day = timezone.localdate() + datetime.timedelta(days=days)
        return timezone.make_aware(datetime.datetime.combine(day, datetime.time(hour, minute)))

    return _aware
