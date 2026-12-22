"""The student import carries an optional date_of_birth column (the one source of a date of birth is the student record), and the office page shows it."""
import datetime
import io

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from modules.people import rules, services
from modules.people.models import Student

HEADER = "name,email,programme,batch,section,enrolment_no,exam_roll_no,phone,date_of_birth\n"


def row(email, dob, name="Imported Student"):
    return {"name": name, "email": email, "programme": "mba-ba", "batch": "2025-27", "section": "", "enrolment_no": "E1", "exam_roll_no": "R1", "phone": "",
            "date_of_birth": dob}


def test_the_template_and_the_import_columns_include_the_date_of_birth(db):
    assert services.IMPORT_COLUMNS[-1] == "date_of_birth" and services.template_csv().splitlines()[0].endswith(",date_of_birth")
    assert services.template_csv().splitlines()[1].endswith(",2001-05-14")


@pytest.mark.parametrize("text", ["2001-05-14", "14/05/2001", "14-05-2001", "2001-05-14 00:00:00", " 2001-05-14 "])
def test_a_date_of_birth_is_read_in_the_usual_ways(structure, text):
    [checked] = services.check_rows([row("a@students.example", text)])
    assert checked["errors"] == [] and checked["date_of_birth"] == datetime.date(2001, 5, 14)


@pytest.mark.parametrize("text", ["tomorrow", "31/02/2001", "2001-13-01", "05/14/2001", "1850-01-01"])
def test_an_unreadable_or_impossible_date_of_birth_refuses_the_row(structure, text):
    [checked] = services.check_rows([row("a@students.example", text)])
    assert checked["errors"] and "Date of birth" in checked["errors"][0] and checked["date_of_birth"] is None


def test_a_date_in_the_future_refuses_the_row(structure):
    future = (timezone.localdate() + datetime.timedelta(days=2)).isoformat()
    [checked] = services.check_rows([row("a@students.example", future)])
    assert any("future" in error for error in checked["errors"])


def test_no_date_is_fine_and_an_empty_cell_never_wipes_a_date_already_on_the_record(structure, office):
    [first] = services.check_rows([row("a@students.example", "2001-05-14")])
    services.commit_import([first], by=office)
    student = Student.objects.get(email="a@students.example")
    assert student.date_of_birth == datetime.date(2001, 5, 14)
    [again] = services.check_rows([row("a@students.example", "")])
    assert again["errors"] == []
    services.commit_import([again], by=office)
    student.refresh_from_db()
    assert student.date_of_birth == datetime.date(2001, 5, 14)
    [other] = services.check_rows([{k: v for k, v in row("b@students.example", "").items() if k != "date_of_birth"}])  # a file without the column
    assert other["errors"] == []


def test_a_minor_is_flagged_from_the_imported_date(structure, office):
    young = (timezone.localdate() - datetime.timedelta(days=16 * 365 + 40)).isoformat()
    [checked] = services.check_rows([row("kid@students.example", young)])
    services.commit_import([checked], by=office)
    assert Student.objects.get(email="kid@students.example").is_minor is True


def test_the_page_imports_the_column_end_to_end_and_the_record_shows_the_date(client, structure, office):
    client.force_login(office)
    text = HEADER + "Asha Imported,asha.imported@students.example,mba-ba,2025-27,,E9,R9,,2001-05-14\n"
    upload = SimpleUploadedFile("list.csv", text.encode("utf-8"), content_type="text/csv")
    page = client.post(reverse("people:import"), {"file": upload})
    assert page.status_code == 200 and "Asha Imported" in page.content.decode()  # the preview lists the row and refuses nothing
    checked = services.check_rows(services.read_rows(SimpleUploadedFile("list.csv", text.encode("utf-8"), content_type="text/csv")))
    services.commit_import(checked, by=office)
    student = Student.objects.get(email="asha.imported@students.example")
    html = client.get(reverse("people:student_detail", args=[student.pk])).content.decode()
    assert "Date of birth" in html and "14 May 2001" in html


def test_the_rules_parse_and_check_birth_dates_and_the_18th_birthday(db):
    assert rules.parse_birth_date("14/05/2001") == datetime.date(2001, 5, 14)
    with pytest.raises(ValueError):
        rules.parse_birth_date("later")
    today = datetime.date(2026, 10, 18)
    assert rules.is_under_18(datetime.date(2008, 10, 19), today) and not rules.is_under_18(datetime.date(2008, 10, 18), today)
    assert rules.is_under_18(datetime.date(2008, 3, 1), datetime.date(2026, 2, 28)) and not rules.is_under_18(datetime.date(2008, 2, 28), datetime.date(2026, 2, 28))
    assert rules.turns_18_on(datetime.date(2008, 2, 29)) == datetime.date(2026, 3, 1) and rules.turns_18_on(None) is None
    assert rules.plausible_birth_date(datetime.date(2001, 1, 1), today) and not rules.plausible_birth_date(datetime.date(2026, 10, 19), today)
    assert not rules.plausible_birth_date(datetime.date(1926, 10, 17), today) and rules.plausible_birth_date(datetime.date(1926, 10, 18), today)
