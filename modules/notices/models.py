"""Notices: public ones become proper web pages; targeted ones land in portal inboxes.

Audience is a small rule stored as JSON, so "M.Com seniors" or "Analytics
Committee" needs no special code:

    {}                                   everyone signed in (when not public)
    {"programmes": ["<id>"]}             students of these programmes
    {"batches": [...], "sections": [...], "groups": [...], "bodies": [...]}
    {"roles": ["faculty"]}               everyone holding a role
    {"users": [<user id>]}               named people
"""
from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.text import slugify
from wagtail.fields import RichTextField

from core.models import UUIDModel


class Notice(UUIDModel):
    CATEGORIES = [
        ("admission", "Admission"),
        ("examination", "Examination"),
        ("timetable", "Timetable"),
        ("fees", "Fees"),
        ("electives", "Electives"),
        ("phd", "PhD"),
        ("events", "Events"),
        ("internship", "Internships and placements"),
        ("academic_calendar", "Academic calendar"),
        ("guidelines", "Guideline meetings"),
        ("general", "General"),
    ]
    TONES = {
        "admission": "bougainvillea", "examination": "sky", "timetable": "marigold", "fees": "neem",
        "electives": "lilac", "phd": "lilac", "events": "bougainvillea", "internship": "neem",
        "academic_calendar": "marigold", "guidelines": "sky", "general": "sky",
    }
    title = models.CharField(max_length=200)
    slug = models.SlugField(unique=True, max_length=220)
    summary = models.CharField(max_length=300, blank=True, help_text="One or two sentences shown in lists.")
    body = RichTextField(blank=True)
    category = models.CharField(max_length=20, choices=CATEGORIES, default="general")
    is_public = models.BooleanField(default=True, help_text="Show on the public website.")
    audience = models.JSONField(default=dict, blank=True)
    pinned = models.BooleanField(default=False)
    requires_ack = models.BooleanField(default=False, help_text='Readers must press "I have read this".')
    link_url = models.URLField(blank=True, help_text="Optional link out, e.g. to a DU portal.")
    link_label = models.CharField(max_length=80, blank=True)
    attachments = models.ManyToManyField("wagtaildocs.Document", blank=True, related_name="+")
    publish_at = models.DateTimeField(default=timezone.now)
    expire_at = models.DateTimeField(null=True, blank=True)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    delivered_at = models.DateTimeField(null=True, blank=True, help_text="When portal inboxes and notifications were filled.")

    class Meta:
        ordering = ["-pinned", "-publish_at"]
        indexes = [models.Index(fields=["is_public", "publish_at"])]

    def __str__(self):
        return self.title

    def save(self, *args, **kwargs):
        if not self.slug:
            base = slugify(self.title)[:200] or "notice"
            slug, n = base, 2
            while Notice.objects.filter(slug=slug).exclude(pk=self.pk).exists():
                slug = f"{base}-{n}"
                n += 1
            self.slug = slug
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        return f"/notices/{self.slug}/"

    @property
    def tone(self):
        return self.TONES.get(self.category, "sky")

    @property
    def is_live(self):
        now = timezone.now()
        return self.publish_at <= now and (self.expire_at is None or self.expire_at > now)


class NoticeReceipt(UUIDModel):
    notice = models.ForeignKey(Notice, on_delete=models.CASCADE, related_name="receipts")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notice_receipts")
    read_at = models.DateTimeField(null=True, blank=True)
    acknowledged_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        unique_together = [("notice", "user")]
