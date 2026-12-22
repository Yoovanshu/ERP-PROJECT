"""The completion table of the profile builder costs the same number of queries for 2 sections or 12 (it used to ask twice for every section)."""
from core.tests.queries import same_for_any_size
from modules.academics.models import Batch, Section
from modules.people.models import Student
from modules.profiles import selectors
from modules.profiles.models import FormResponse, FormSchema


def test_completion_by_section_makes_the_same_queries_for_few_and_many_sections(structure, make_user):
    schema = FormSchema.objects.create(name="Profile", lineage="p", status="published")
    made = []

    def more_sections(count):
        for _ in range(count):
            number = len(made) + 1
            section = Section.objects.create(batch=structure["batch"], label=f"S{number}", capacity=60)
            user = make_user(f"s{number}@test.example", "student")
            student = Student.objects.create(user=user, student_type_id="MBA", programme=structure["programme"], batch=structure["batch"], section=section,
                                             full_name=f"Student {number}", status="active", classifier_confirmed=True)
            FormResponse.objects.create(student=student, schema=schema, status="verified" if number % 2 else "draft")
            made.append(section)

    few, many = same_for_any_size(more_sections, selectors.completion_by_section, small=2, large=10)
    assert few == many and many <= 4
    rows = {row["section"].label: row for row in selectors.completion_by_section()}
    assert rows["S1"]["verified"] == 1 and rows["S2"]["draft"] == 1 and rows["S1"]["total"] == 1 and rows["S1"]["not_started"] == 0
    assert Batch.objects.count() >= 1


def test_a_section_with_no_students_is_left_out_and_a_student_with_no_form_counts_as_not_started(structure, make_user, student):
    Section.objects.create(batch=structure["batch"], label="Empty", capacity=60)
    rows = {row["section"].label: row for row in selectors.completion_by_section()}
    assert "Empty" not in rows
    mine = rows[structure["section"].label]
    assert (mine["total"], mine["not_started"], mine["verified"]) == (1, 1, 0)
