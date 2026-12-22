"""A student's class label is built from what a list already holds: it asks the database nothing more (it used to ask twice for every student)."""
from core.tests.queries import count_queries
from modules.people.models import Student


def test_the_class_label_reads_the_programme_and_batch_the_list_loaded_and_costs_no_query(structure, student):
    loaded = Student.objects.select_related("programme", "batch__programme", "section").get(pk=student.pk)
    label, queries = count_queries(lambda: loaded.class_label)
    assert queries == 0 and label == loaded.section.short_label == "MBA (BA) Senior"


def test_the_label_is_the_same_as_the_section_gives_for_a_class_with_a_letter_and_for_a_student_with_no_section(structure, student, make_user):
    user = make_user("m@test.example", "student")
    mcom = Student.objects.create(user=user, student_type_id="MCOM", programme=structure["mcom"], batch=structure["mcom_batch"], section=structure["mcom_section"],
                                  full_name="Mira Das", status="active", classifier_confirmed=True)
    assert mcom.class_label == mcom.section.short_label == "M.Com Junior A"
    mcom.section = None
    assert mcom.class_label == "M.Com Junior"


def test_a_section_of_another_batch_still_gives_the_sections_own_label(structure, student):
    student.section = structure["mcom_section"]  # inconsistent data: the label follows the section, as it always did
    assert student.class_label == structure["mcom_section"].short_label
