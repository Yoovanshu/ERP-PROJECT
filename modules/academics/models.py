"""The academic backbone every other module hangs on.

    StudentType (MBA, M.Com, PhD)  ->  Programme  ->  Batch (intake)  ->  Section (class group)
    Course (catalogue)  ->  CourseOffering (taught in a term)  ->  TeachingGroup (the actual class)

Attendance, marks and timetables attach to TeachingGroups, not sections, because
an elective group can mix students from several sections and programmes.
Junior and senior are never stored: they are worked out from the batch and the
current academic year.
"""
import datetime

from django.db import models
from django.utils import timezone

from core.models import UUIDModel

TONES = [
    ("sky", "Sky"),
    ("bougainvillea", "Bougainvillea"),
    ("marigold", "Marigold"),
    ("neem", "Neem"),
    ("lilac", "Lilac"),
]


class AcademicYear(UUIDModel):
    label = models.CharField(max_length=20, unique=True, help_text='For example "2026-27".')
    starts_on = models.DateField()
    ends_on = models.DateField()
    is_current = models.BooleanField(default=False)

    class Meta:
        ordering = ["-starts_on"]

    def __str__(self):
        return self.label

    @classmethod
    def current(cls):
        return cls.objects.filter(is_current=True).first() or cls.objects.first()


class Term(UUIDModel):
    """A semester. Odd terms run July to December, even terms January to May."""

    KINDS = [("odd", "Odd semester"), ("even", "Even semester")]
    academic_year = models.ForeignKey(AcademicYear, on_delete=models.CASCADE, related_name="terms")
    kind = models.CharField(max_length=4, choices=KINDS)
    label = models.CharField(max_length=60, help_text='For example "Semester I and III".')
    starts_on = models.DateField()
    ends_on = models.DateField()
    is_current = models.BooleanField(default=False)

    class Meta:
        ordering = ["-starts_on"]
        unique_together = [("academic_year", "kind")]

    def __str__(self):
        return f"{self.academic_year} {self.get_kind_display()}"

    @classmethod
    def current(cls):
        return cls.objects.filter(is_current=True).first() or cls.objects.first()

    def contains(self, day):
        return self.starts_on <= day <= self.ends_on


class StudentType(models.Model):
    """The classifier: which family of programme a student belongs to."""

    key = models.SlugField(primary_key=True, max_length=10, help_text="MBA, MCOM or PHD.")
    name = models.CharField(max_length=40)
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["order"]

    def __str__(self):
        return self.name


class Programme(UUIDModel):
    LEVELS = [("pg", "Postgraduate"), ("doctoral", "Doctoral"), ("ug", "Undergraduate (curriculum only)")]
    code = models.SlugField(unique=True, max_length=20, help_text='Short code used in URLs, e.g. "mba-ba".')
    short_name = models.CharField(max_length=40, help_text='e.g. "MBA (BA)".')
    name = models.CharField(max_length=120, help_text='e.g. "MBA (Business Analytics)".')
    student_type = models.ForeignKey(StudentType, on_delete=models.PROTECT, related_name="programmes")
    level = models.CharField(max_length=10, choices=LEVELS, default="pg")
    colour = models.CharField(max_length=20, choices=TONES, default="sky", help_text="Used on chips, timetable blocks and cards.")
    duration_terms = models.PositiveSmallIntegerField(default=4)
    started_year = models.PositiveSmallIntegerField(null=True, blank=True)
    summary = models.TextField(blank=True, help_text="Two or three sentences for the public programme page.")
    highlights = models.JSONField(default=list, blank=True, help_text="Short facts shown on the programme card.")
    admission_route = models.CharField(max_length=200, blank=True)
    admission_url = models.URLField(blank=True)
    syllabus_url = models.URLField(blank=True)
    contact_email = models.EmailField(blank=True, help_text="Corporate relations or programme office email.")
    order = models.PositiveSmallIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    has_timetable = models.BooleanField(default=True, help_text="Off for programmes the department only designs (B.Com).")

    class Meta:
        ordering = ["order", "short_name"]

    def __str__(self):
        return self.short_name

    def get_absolute_url(self):
        return f"/programmes/{self.code}/"

    @property
    def duration_years(self):
        return self.duration_terms // 2


class Specialisation(UUIDModel):
    programme = models.ForeignKey(Programme, null=True, blank=True, on_delete=models.CASCADE, related_name="specialisations")
    code = models.CharField(max_length=4, blank=True, help_text='Letter used in course codes, e.g. "F" for Finance.')
    name = models.CharField(max_length=80)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Batch(UUIDModel):
    """Students admitted to a programme in the same year, e.g. MBA (BA) 2025-27."""

    STATUSES = [("active", "Active"), ("alumni", "Alumni")]
    programme = models.ForeignKey(Programme, on_delete=models.PROTECT, related_name="batches")
    label = models.CharField(max_length=20, help_text='e.g. "2025-27".')
    intake_year = models.PositiveSmallIntegerField()
    expected_end_year = models.PositiveSmallIntegerField()
    status = models.CharField(max_length=10, choices=STATUSES, default="active")

    class Meta:
        ordering = ["programme__order", "-intake_year"]
        unique_together = [("programme", "label")]
        verbose_name_plural = "batches"

    def __str__(self):
        return f"{self.programme.short_name} {self.label}"

    def year_of_study(self, on=None):
        """1 for junior, 2 for senior (counted from July of the intake year)."""
        on = on or timezone.localdate()
        years = on.year - self.intake_year + (1 if on.month >= 7 else 0)
        return max(1, years)

    def stage(self, on=None):
        if self.status == "alumni":
            return "Alumni"
        if self.programme.level == "doctoral":
            return "Scholars"
        return "Junior" if self.year_of_study(on) <= 1 else "Senior"

    def current_semester(self, on=None):
        on = on or timezone.localdate()
        year = self.year_of_study(on)
        return (year - 1) * 2 + (1 if on.month >= 7 else 2)


class Section(UUIDModel):
    """A class group inside a batch. MBA batches have one; M.Com has A, B and C."""

    batch = models.ForeignKey(Batch, on_delete=models.CASCADE, related_name="sections")
    label = models.CharField(max_length=10, blank=True, help_text='"A", "B", "C", or blank when a batch is one class.')
    capacity = models.PositiveSmallIntegerField(default=60)

    class Meta:
        ordering = ["batch__programme__order", "-batch__intake_year", "label"]
        unique_together = [("batch", "label")]

    def __str__(self):
        return f"{self.batch} {self.label}".strip() if self.label else str(self.batch)

    @property
    def programme(self):
        return self.batch.programme

    @property
    def short_label(self):
        """e.g. "MBA (BA) Senior" or "M.Com Junior B"."""
        return f"{self.batch.programme.short_name} {self.batch.stage()} {self.label}".strip()


class Course(UUIDModel):
    TYPES = [
        ("core", "Core"),
        ("programme_elective", "Programme elective"),
        ("open_elective", "Open elective"),
        ("dse", "Discipline specific elective"),
        ("ge", "Generic elective"),
        ("sbc", "Skill based course"),
        ("research", "Research track"),
        ("project", "Project or dissertation"),
    ]
    code = models.CharField(max_length=20, unique=True)
    title = models.CharField(max_length=200)
    credits = models.DecimalField(max_digits=4, decimal_places=1, default=4)
    course_type = models.CharField(max_length=20, choices=TYPES, default="core")
    specialisation = models.ForeignKey(Specialisation, null=True, blank=True, on_delete=models.SET_NULL, related_name="courses")
    syllabus_url = models.URLField(blank=True)

    class Meta:
        ordering = ["code"]

    def __str__(self):
        return f"{self.code} {self.title}"

    @property
    def is_elective(self):
        return self.course_type != "core"


class ProgrammeCourse(UUIDModel):
    """Where a course sits in a programme's structure (semester and basket)."""

    programme = models.ForeignKey(Programme, on_delete=models.CASCADE, related_name="structure")
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name="placements")
    term_number = models.PositiveSmallIntegerField(null=True, blank=True, help_text="Semester 1 to 4; blank for elective pools.")
    is_mandatory = models.BooleanField(default=True)
    basket = models.CharField(max_length=40, blank=True, help_text='Elective pool name, e.g. "Open elective".')
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["programme", "term_number", "order", "course__code"]
        unique_together = [("programme", "course", "term_number")]

    def __str__(self):
        return f"{self.programme.short_name} S{self.term_number or '-'} {self.course.code}"


class CourseOffering(UUIDModel):
    """A course taught in a particular term."""

    STATUSES = [("planned", "Planned"), ("running", "Running"), ("completed", "Completed")]
    course = models.ForeignKey(Course, on_delete=models.PROTECT, related_name="offerings")
    term = models.ForeignKey(Term, on_delete=models.PROTECT, related_name="offerings")
    programme = models.ForeignKey(Programme, null=True, blank=True, on_delete=models.SET_NULL, related_name="offerings",
                                  help_text="Home programme (colour and coordinator). Blank for shared electives.")
    status = models.CharField(max_length=10, choices=STATUSES, default="running")

    class Meta:
        ordering = ["course__code"]
        unique_together = [("course", "term", "programme")]

    def __str__(self):
        return f"{self.course.code} ({self.term})"


class TeachingGroup(UUIDModel):
    """The real class: who sits in the room. Timetables, attendance and marks attach here."""

    KINDS = [("lecture", "Lecture"), ("tutorial", "Tutorial"), ("lab", "Lab")]
    offering = models.ForeignKey(CourseOffering, on_delete=models.CASCADE, related_name="groups")
    kind = models.CharField(max_length=10, choices=KINDS, default="lecture")
    label = models.CharField(max_length=60, blank=True, help_text='e.g. "M.Com Senior A" or "Elective group 1".')
    sections = models.ManyToManyField(Section, blank=True, related_name="teaching_groups",
                                      help_text="For core courses: every student in these sections is a member.")
    capacity = models.PositiveSmallIntegerField(default=60)

    class Meta:
        ordering = ["offering__course__code", "label"]

    def __str__(self):
        return f"{self.offering.course.code} {self.label or self.get_kind_display()}".strip()

    @property
    def course(self):
        return self.offering.course

    @property
    def colour(self):
        if self.offering.programme_id:
            return self.offering.programme.colour
        section = self.sections.select_related("batch__programme").first()
        return section.batch.programme.colour if section else "sky"

    def student_ids(self):
        """Everyone in the room: section members for core groups plus explicit members."""
        from modules.people.models import Student

        ids = set(self.memberships.values_list("student_id", flat=True))
        section_ids = list(self.sections.values_list("id", flat=True))
        if section_ids:
            ids |= set(Student.objects.filter(section_id__in=section_ids, status="active").values_list("id", flat=True))
        return ids

    def students(self):
        from modules.people.models import Student

        return Student.objects.filter(id__in=self.student_ids()).order_by("full_name")

    def faculty_names(self):
        """The teachers of the group now, as one line of names (people taken off the group are not listed).

        A list that loaded the groups with `current_assignments_prefetch()` already holds exactly the current teachers, so they are read from
        there instead of asking the database again for every group."""
        if "assignments" in getattr(self, "_prefetched_objects_cache", {}):
            rows = self.assignments.all()
        else:
            rows = self.assignments.current().select_related("faculty")
        return ", ".join(a.faculty.display_name for a in rows)


def current_assignment_q(prefix="", today=None):
    """The one definition of "teaches the group now": the assignment has no end date, or ends after today.

    A Q object for filters. `prefix` is the path to the assignment, for example "assignments__" from a group or "group__assignments__"
    from a class. Put it in the SAME `.filter(...)` call as the other conditions on that assignment, so they all apply to one row.
    A teacher taken off a group today loses their rights today (the end date is "today", which is not after today).
    """
    today = today or timezone.localdate()
    return models.Q(**{f"{prefix}ended_on__isnull": True}) | models.Q(**{f"{prefix}ended_on__gt": today})


class TeachingAssignmentQuerySet(models.QuerySet):
    def current(self, today=None):
        """Assignments that count now (see `current_assignment_q`). Rights and teacher lists read only these."""
        return self.filter(current_assignment_q(today=today))

    def ended(self, today=None):
        """Assignments that no longer count: the teacher was taken off the group. Kept for history, never deleted."""
        return self.exclude(current_assignment_q(today=today))


def current_assignments_prefetch():
    """A `Prefetch` for `group.assignments` that loads only the current assignments, each with its teacher. Use it in place of
    `prefetch_related("assignments__faculty")`, so a page never lists a teacher who was taken off the group."""
    return models.Prefetch("assignments", queryset=TeachingAssignment.objects.current().select_related("faculty"))


class TeachingAssignment(UUIDModel):
    """Who teaches a group, in which role. A teacher taken off a group is not deleted: `ended_on` is set to that day and the row stays
    as history. If the same teacher is put back later, the same row is opened again (`ended_on` is cleared; the audit log of the group
    keeps each stint with its dates). Always ask `TeachingAssignment.objects.current()` who teaches now."""

    ROLES = [("instructor", "Instructor"), ("co_instructor", "Co-instructor"), ("tutor", "Tutor")]
    group = models.ForeignKey(TeachingGroup, on_delete=models.CASCADE, related_name="assignments")
    faculty = models.ForeignKey("people.Faculty", on_delete=models.PROTECT, related_name="assignments")
    role = models.CharField(max_length=15, choices=ROLES, default="instructor")
    ended_on = models.DateField(null=True, blank=True, help_text="The day the teacher was taken off the group. Empty while they teach it.")

    objects = TeachingAssignmentQuerySet.as_manager()

    class Meta:
        unique_together = [("group", "faculty")]

    def __str__(self):
        return f"{self.faculty} teaches {self.group}"


class Enrollment(UUIDModel):
    SOURCES = [("section_auto", "From section"), ("elective", "Elective allocation"), ("manual", "Added by office")]
    STATUSES = [("active", "Active"), ("dropped", "Dropped")]
    student = models.ForeignKey("people.Student", on_delete=models.CASCADE, related_name="enrollments")
    offering = models.ForeignKey(CourseOffering, on_delete=models.CASCADE, related_name="enrollments")
    source = models.CharField(max_length=15, choices=SOURCES, default="section_auto")
    status = models.CharField(max_length=10, choices=STATUSES, default="active")

    class Meta:
        unique_together = [("student", "offering")]

    def __str__(self):
        return f"{self.student} in {self.offering}"


class GroupMembership(UUIDModel):
    """Explicit membership (electives, tutorials). Core groups get members from their sections."""

    group = models.ForeignKey(TeachingGroup, on_delete=models.CASCADE, related_name="memberships")
    student = models.ForeignKey("people.Student", on_delete=models.CASCADE, related_name="group_memberships")

    class Meta:
        unique_together = [("group", "student")]

    def __str__(self):
        return f"{self.student} in {self.group}"


class CalendarEvent(UUIDModel):
    """Holidays, exam windows, orientation and deadlines. Holidays stop classes being generated."""

    KINDS = [
        ("holiday", "Holiday"),
        ("exam_window", "Examinations"),
        ("orientation", "Orientation"),
        ("event", "Event"),
        ("deadline", "Deadline"),
        ("break", "Break"),
    ]
    term = models.ForeignKey(Term, null=True, blank=True, on_delete=models.SET_NULL, related_name="calendar")
    kind = models.CharField(max_length=15, choices=KINDS)
    title = models.CharField(max_length=160)
    starts_on = models.DateField()
    ends_on = models.DateField()
    programmes = models.ManyToManyField(Programme, blank=True, help_text="Leave empty for everyone.")
    is_public = models.BooleanField(default=True)

    class Meta:
        ordering = ["starts_on"]

    def __str__(self):
        return f"{self.title} ({self.starts_on})"

    @classmethod
    def holidays_between(cls, start, end):
        days = set()
        for event in cls.objects.filter(kind__in=["holiday", "break"], starts_on__lte=end, ends_on__gte=start):
            day = max(event.starts_on, start)
            while day <= min(event.ends_on, end):
                days.add(day)
                day += datetime.timedelta(days=1)
        return days
