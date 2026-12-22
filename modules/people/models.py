"""Students, faculty and staff: one record each, one source of truth.

Core identity (name, programme, batch, enrolment number) lives in columns here.
Everything the office collects on top of that lives in the Profile Builder
(modules/profiles), so new questions never need a code change.
"""
import re

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.urls import reverse
from django.utils.text import slugify

from core.models import StoredFile, UUIDModel

SANITISED_NAME = re.compile(r"^[0-9a-f]{32}\.(jpg|png|webp)$")  # the name `core.files.sanitised` gives: already re-saved, not again


class Student(UUIDModel):
    STATUSES = [
        ("applicant", "Applicant"),
        ("active", "Active"),
        ("on_leave", "On leave"),
        ("withdrawn", "Withdrawn"),
        ("graduated", "Graduated"),
    ]
    GENDERS = [("female", "Female"), ("male", "Male"), ("other", "Other"), ("undisclosed", "Prefer not to say")]
    user = models.OneToOneField(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="student")
    student_type = models.ForeignKey("academics.StudentType", on_delete=models.PROTECT, related_name="students")
    programme = models.ForeignKey("academics.Programme", on_delete=models.PROTECT, related_name="students")
    batch = models.ForeignKey("academics.Batch", on_delete=models.PROTECT, related_name="students")
    section = models.ForeignKey("academics.Section", null=True, blank=True, on_delete=models.SET_NULL, related_name="students")
    full_name = models.CharField(max_length=160)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=20, blank=True)
    du_enrolment_no = models.CharField("DU enrolment number", max_length=40, blank=True)
    exam_roll_no = models.CharField("Examination roll number", max_length=40, blank=True)
    date_of_birth = models.DateField(null=True, blank=True)
    gender = models.CharField(max_length=12, choices=GENDERS, blank=True)
    photo = models.ForeignKey(StoredFile, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    status = models.CharField(max_length=12, choices=STATUSES, default="active")
    joined_on = models.DateField(null=True, blank=True)
    classifier_confirmed = models.BooleanField(default=False, help_text="The student has confirmed type, programme and batch.")
    locked_by_office = models.BooleanField(default=True, help_text="Imported by the office, so programme and batch cannot be changed by the student.")

    class Meta:
        ordering = ["full_name"]
        indexes = [models.Index(fields=["programme", "batch", "section"])]

    def __str__(self):
        return self.full_name

    @property
    def colour(self):
        return self.programme.colour

    @property
    def class_label(self):
        """e.g. "MBA (BA) Senior" or "M.Com Junior B". Built from the student's own programme and batch, which every list already loads, whenever the
        section belongs to that batch (it always does): `section.short_label` would ask the database for the section's batch and programme again, once
        for every student in a list."""
        if self.section_id and self.section.batch_id != self.batch_id:
            return self.section.short_label
        label = f"{self.programme.short_name} {self.batch.stage()}"
        return f"{label} {self.section.label}".strip() if self.section_id else label

    @property
    def is_phd(self):
        return self.student_type_id == "PHD"

    @property
    def is_minor(self):
        """True when the date of birth on the record says the student is under 18."""
        from .rules import is_under_18

        return is_under_18(self.date_of_birth)

    def get_office_url(self):
        return reverse("people:student_detail", args=[self.pk])


class StudentStatusHistory(UUIDModel):
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="status_history")
    from_status = models.CharField(max_length=12)
    to_status = models.CharField(max_length=12)
    reason = models.CharField(max_length=255, blank=True)
    changed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-created_at"]
        verbose_name_plural = "student status history"


class Faculty(UUIDModel):
    TITLES = [("Prof.", "Prof."), ("Dr.", "Dr."), ("Mr.", "Mr."), ("Ms.", "Ms."), ("Mrs.", "Mrs.")]
    DESIGNATIONS = [
        ("senior_professor", "Senior Professor"),
        ("professor", "Professor"),
        ("associate_professor", "Associate Professor"),
        ("assistant_professor", "Assistant Professor"),
        ("guest", "Guest Faculty"),
        ("emeritus", "Professor Emeritus"),
    ]
    user = models.OneToOneField(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="faculty")
    title = models.CharField(max_length=6, choices=TITLES, default="Dr.")
    full_name = models.CharField(max_length=120)
    slug = models.SlugField(unique=True, max_length=140)
    designation = models.CharField(max_length=25, choices=DESIGNATIONS, default="assistant_professor")
    role_note = models.CharField(max_length=120, blank=True, help_text='e.g. "Dean and Head" or "Programme Coordinator, MBA (BA)".')
    areas = models.JSONField(default=list, blank=True, help_text="Teaching and research areas.")
    email = models.EmailField(blank=True)
    on_leave_note = models.CharField(max_length=120, blank=True, help_text='e.g. "On sabbatical leave".')
    orcid = models.CharField(max_length=40, blank=True)
    bio = models.TextField(blank=True)
    publications = models.JSONField(default=list, blank=True, help_text='List of {"title", "venue", "year", "url"}.')
    photo = models.ImageField(upload_to="faculty/", blank=True, help_text="Public photo, square, at least 400 px.")
    sort_order = models.PositiveSmallIntegerField(default=100)
    is_dean = models.BooleanField(default=False)
    is_public = models.BooleanField(default=True, help_text="Shown in the public faculty directory.")
    is_demo = models.BooleanField(default=False, help_text="Fictional demo person (never public).")

    class Meta:
        ordering = ["sort_order", "full_name"]
        verbose_name_plural = "faculty"

    def __str__(self):
        return self.display_name

    def _new_photo(self):
        """The photo that was just chosen and is not saved yet (an upload waiting in a form), or None."""
        photo = self.photo
        return photo.file if photo and not photo._committed and hasattr(photo.file, "seek") else None

    def clean(self):
        """Refuse a new photo that is the wrong kind, too heavy or has too many pixels (`settings.PHOTO_MAX_MB`, `IMAGE_MAX_PIXELS`), in every form that
        edits a teacher, the website editor's included. The sentence says what the limit is. A photo already saved is not checked again."""
        super().clean()
        upload = self._new_photo()
        if upload is not None:
            from core.files import photo_max_mb, upload_problem

            problem = upload_problem(upload, kinds=("photo",), max_mb=photo_max_mb())
            if problem:
                raise ValidationError({"photo": problem})

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.full_name)[:140]
        upload = self._new_photo()
        if upload is not None and not SANITISED_NAME.match(getattr(upload, "name", "") or ""):  # a photo from a form: re-saved without GPS or camera details, under a random name
            from core.files import sanitised, sniff

            if sniff(upload).kind in ("jpeg", "png", "webp"):
                try:
                    self.photo = sanitised(upload)
                except ValueError:
                    pass  # `clean` has judged it; a file that cannot be re-saved is stored as it came
        super().save(*args, **kwargs)

    @property
    def display_name(self):
        return f"{self.title} {self.full_name}"

    @property
    def public_publications(self):
        """The publications for the public page. A link that is not an http or https address is left out (the title stays), so a stored `javascript:` link,
        however it got there, never reaches a link on the page."""
        from .rules import web_link

        return [{**item, "url": web_link(item.get("url"))} for item in self.publications or [] if isinstance(item, dict)]

    @property
    def colour(self):
        """A stable colour per person for avatars."""
        tones = ["sky", "bougainvillea", "marigold", "neem", "lilac"]
        return tones[sum(map(ord, self.slug or self.full_name)) % len(tones)]

    def get_absolute_url(self):
        return f"/people/{self.slug}/"


class Staff(UUIDModel):
    EMPLOYMENT = [("regular", "Regular"), ("outsourced", "Outsourced"), ("part_time", "Part-time")]
    user = models.OneToOneField(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="staff")
    title = models.CharField(max_length=6, blank=True)
    full_name = models.CharField(max_length=120)
    designation = models.CharField(max_length=80)
    employment = models.CharField(max_length=12, choices=EMPLOYMENT, default="regular")
    email = models.EmailField(blank=True)
    sort_order = models.PositiveSmallIntegerField(default=100)
    is_public = models.BooleanField(default=True)

    class Meta:
        ordering = ["sort_order", "full_name"]
        verbose_name_plural = "staff"

    def __str__(self):
        return f"{self.title} {self.full_name}".strip()


class ImportRun(UUIDModel):
    """One confirmed import of admitted students or of faculty. It remembers who was in the file, so the office can open the import later,
    see who has been sent a sign-in link, who has set a password and who has not, and ask for links for the people still waiting.

    The people are kept by account (`users`), whatever happens to the student or faculty records afterwards. Nothing here is deleted."""

    KINDS = [("students", "Admitted students"), ("faculty", "Faculty")]
    kind = models.CharField(max_length=10, choices=KINDS)
    by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_count = models.PositiveIntegerField(default=0)
    updated_count = models.PositiveIntegerField(default=0)
    skipped_count = models.PositiveIntegerField(default=0, help_text="Rows that were fine at the preview but could not be saved when confirmed.")
    users = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name="+")

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.get_kind_display()} import of {self.created_at:%d %b %Y}"
