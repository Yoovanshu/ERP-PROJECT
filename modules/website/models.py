"""Public website pages edited in Wagtail (/cms/).

Pages that come from data (programmes, faculty, notices, timetables, the live
board, placements) are not Wagtail pages: they render straight from the modules
so they can never go stale. Editors control the words around them here.
"""
from django.db import models
from django.utils import timezone
from modelcluster.fields import ParentalKey
from wagtail import blocks
from wagtail.admin.panels import FieldPanel, InlinePanel, MultiFieldPanel
from wagtail.fields import RichTextField, StreamField
from wagtail.models import Orderable, Page
from wagtail.search import index
from wagtail.snippets.models import register_snippet

from .blocks import BodyBlock, LedgerLineBlock
from .brand_models import BrandSettings, PhotoStripItem  # noqa: F401  the Brand and media settings (Wagtail finds models in this file)
from .media_models import GalleryItem, VideoClip  # noqa: F401  the video and gallery slots (Wagtail finds models in this file)


class HomePage(Page):
    """The front page. Scroll story: hero, statement, programmes, ledger, portals, news."""

    hero_title = models.CharField(max_length=120, default="Sixty years in. Just getting started.")
    hero_lead = models.TextField(
        default="The Department of Commerce at the Delhi School of Economics. MBA, M.Com and doctoral research since 1967.",
    )
    statement = models.TextField(
        default="Established in 1967 on the Delhi School of Economics campus. Four postgraduate programmes, "
        "a doctoral school, and a peer-reviewed journal published since 2013.",
        help_text="The large sentence that fills in as visitors scroll.",
    )
    ledger = StreamField([("line", LedgerLineBlock())], blank=True,
                         help_text="The figures table. Keep it to five lines or fewer.")
    ledger_total = models.CharField(max_length=80, default="One department, since 1967")
    portal_title = models.CharField(max_length=120, default="The paperwork, handled.")
    portal_lead = models.TextField(default="Students, faculty and the office share one portal. Requests, halls, attendance and notices move in minutes, not weeks.")

    max_count = 1
    subpage_types = ["website.StandardPage", "website.AdmissionIndexPage", "website.EventIndexPage", "website.JournalIndexPage"]

    content_panels = Page.content_panels + [
        MultiFieldPanel([FieldPanel("hero_title"), FieldPanel("hero_lead")], heading="Opening"),
        FieldPanel("statement"),
        MultiFieldPanel([FieldPanel("ledger"), FieldPanel("ledger_total")], heading="Figures"),
        MultiFieldPanel([FieldPanel("portal_title"), FieldPanel("portal_lead")], heading="Portal section"),
    ]

    def get_context(self, request, *args, **kwargs):
        from . import selectors

        context = super().get_context(request, *args, **kwargs)
        context.update(selectors.home_context(request))
        return context

    def hero_lines(self):
        from .selectors import hero_lines

        return hero_lines(self.hero_title)

    def ledger_lines(self):
        return [block.value for block in self.ledger]


class StandardPage(Page):
    intro = models.TextField(blank=True)
    body = StreamField(BodyBlock(), blank=True)
    tone = models.CharField(max_length=20, default="sky", choices=[
        ("sky", "Sky"), ("bougainvillea", "Bougainvillea"), ("marigold", "Marigold"), ("neem", "Neem"), ("lilac", "Lilac")])
    show_in_footer = models.BooleanField(default=False)

    search_fields = Page.search_fields + [index.SearchField("intro"), index.SearchField("body")]
    content_panels = Page.content_panels + [FieldPanel("intro"), FieldPanel("body"), FieldPanel("tone")]
    promote_panels = Page.promote_panels + [FieldPanel("show_in_footer")]


class AdmissionIndexPage(Page):
    intro = models.TextField(blank=True)
    subpage_types = ["website.AdmissionCyclePage"]
    content_panels = Page.content_panels + [FieldPanel("intro")]

    def get_context(self, request, *args, **kwargs):
        context = super().get_context(request, *args, **kwargs)
        context["cycles"] = AdmissionCyclePage.objects.child_of(self).live().public().order_by("-first_published_at")
        return context


class AdmissionCyclePage(Page):
    """One admission round as a timeline, e.g. "MBA (IB/HRD/BA) 2026-28"."""

    STATUSES = [("upcoming", "Opening soon"), ("open", "Registration open"), ("in_progress", "Selection in progress"), ("closed", "Closed")]
    programmes_label = models.CharField(max_length=120, help_text='e.g. "MBA (IB), MBA (HRD), MBA (BA)".')
    status = models.CharField(max_length=12, choices=STATUSES, default="in_progress")
    intro = models.TextField(blank=True)
    apply_url = models.URLField(blank=True)
    tone = models.CharField(max_length=20, default="bougainvillea")

    parent_page_types = ["website.AdmissionIndexPage"]
    content_panels = Page.content_panels + [
        FieldPanel("programmes_label"), FieldPanel("status"), FieldPanel("intro"), FieldPanel("apply_url"), FieldPanel("tone"),
        InlinePanel("steps", label="Timeline steps"),
    ]

    def ordered_steps(self):
        return self.steps.all().order_by("sort_order")

    def current_step(self):
        today = timezone.localdate()
        past = [s for s in self.ordered_steps() if s.date and s.date <= today]
        return past[-1] if past else None


class AdmissionStep(Orderable):
    KINDS = [
        ("announcement", "Announcement"), ("brochure", "Brochure"), ("registration", "Registration"),
        ("shortlist", "Shortlist"), ("interview", "GD and interview"), ("merit_list", "Merit list"),
        ("counselling", "Counselling and lists"), ("final", "Final round"), ("result", "Result"),
    ]
    page = ParentalKey(AdmissionCyclePage, on_delete=models.CASCADE, related_name="steps")
    kind = models.CharField(max_length=15, choices=KINDS, default="announcement")
    title = models.CharField(max_length=200)
    date = models.DateField(null=True, blank=True)
    link_url = models.URLField(blank=True)
    document = models.ForeignKey("wagtaildocs.Document", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    is_revision = models.BooleanField(default=False, help_text="A revised or additional list.")
    note = models.CharField(max_length=200, blank=True)

    panels = [FieldPanel("kind"), FieldPanel("title"), FieldPanel("date"), FieldPanel("link_url"), FieldPanel("document"),
              FieldPanel("is_revision"), FieldPanel("note")]


class EventIndexPage(Page):
    intro = models.TextField(blank=True)
    subpage_types = ["website.EventPage"]
    content_panels = Page.content_panels + [FieldPanel("intro")]

    def get_context(self, request, *args, **kwargs):
        context = super().get_context(request, *args, **kwargs)
        events = EventPage.objects.child_of(self).live().public()  # a private page is not listed (it would show its title and venue)
        today = timezone.localdate()
        context["upcoming"] = events.filter(ends_on__gte=today).order_by("starts_on")
        context["past"] = events.filter(ends_on__lt=today).order_by("-starts_on")[:24]
        return context


class EventPage(Page):
    KINDS = [("conference", "Conference"), ("seminar", "Seminar"), ("workshop", "Workshop"), ("symposium", "Symposium"),
             ("orientation", "Orientation"), ("lecture", "Lecture"), ("festival", "Festival"), ("other", "Event")]
    kind = models.CharField(max_length=15, choices=KINDS, default="seminar")
    starts_on = models.DateField()
    ends_on = models.DateField()
    venue = models.CharField(max_length=160, blank=True)
    theme = models.CharField(max_length=200, blank=True)
    summary = models.TextField(blank=True)
    body = StreamField(BodyBlock(), blank=True)
    registration_url = models.URLField(blank=True)
    deadline = models.DateField(null=True, blank=True, help_text="Call for papers or registration deadline.")
    deadline_label = models.CharField(max_length=80, blank=True, default="Call for papers closes")
    featured = models.BooleanField(default=False)
    tone = models.CharField(max_length=20, default="bougainvillea")

    parent_page_types = ["website.EventIndexPage"]
    search_fields = Page.search_fields + [index.SearchField("summary"), index.SearchField("theme")]
    content_panels = Page.content_panels + [
        FieldPanel("kind"), FieldPanel("theme"),
        MultiFieldPanel([FieldPanel("starts_on"), FieldPanel("ends_on"), FieldPanel("venue")], heading="When and where"),
        FieldPanel("summary"), FieldPanel("body"),
        MultiFieldPanel([FieldPanel("registration_url"), FieldPanel("deadline"), FieldPanel("deadline_label")], heading="Registration"),
        FieldPanel("featured"), FieldPanel("tone"),
    ]

    @property
    def days_to_go(self):
        delta = (self.starts_on - timezone.localdate()).days
        return delta if delta >= 0 else None


class JournalIndexPage(Page):
    """Journal of Commerce and Business Studies (JCBS)."""

    issn = models.CharField(max_length=20, default="2322-0767")
    intro = models.TextField(blank=True)
    body = StreamField(BodyBlock(), blank=True)
    submission_email = models.EmailField(blank=True, default="journal@commerce.example")

    content_panels = Page.content_panels + [FieldPanel("issn"), FieldPanel("intro"), FieldPanel("body"), FieldPanel("submission_email")]

    def get_context(self, request, *args, **kwargs):
        context = super().get_context(request, *args, **kwargs)
        context["issues"] = JournalIssue.objects.all()
        return context


@register_snippet
class JournalIssue(models.Model):
    volume = models.PositiveSmallIntegerField()
    issue = models.PositiveSmallIntegerField()
    period = models.CharField(max_length=60, help_text='e.g. "January to June 2026".')
    year = models.PositiveSmallIntegerField()
    url = models.URLField(blank=True)
    document = models.ForeignKey("wagtaildocs.Document", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    is_latest = models.BooleanField(default=False)

    panels = [FieldPanel("volume"), FieldPanel("issue"), FieldPanel("period"), FieldPanel("year"), FieldPanel("url"),
              FieldPanel("document"), FieldPanel("is_latest")]

    class Meta:
        ordering = ["-volume", "-issue"]
        unique_together = [("volume", "issue")]

    def __str__(self):
        return f"Volume {self.volume}, Issue {self.issue} ({self.period})"


@register_snippet
class MagazineIssue(models.Model):
    """Drishti, the student magazine."""

    title = models.CharField(max_length=120)
    year = models.PositiveSmallIntegerField()
    cover = models.ForeignKey("wagtailimages.Image", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    document = models.ForeignKey("wagtaildocs.Document", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    url = models.URLField(blank=True)

    panels = [FieldPanel("title"), FieldPanel("year"), FieldPanel("cover"), FieldPanel("document"), FieldPanel("url")]

    class Meta:
        ordering = ["-year"]

    def __str__(self):
        return f"{self.title} ({self.year})"


@register_snippet
class SiteSettings(models.Model):
    """Contact details and links shown in the footer. Keep exactly one row."""

    address = models.TextField(default="Faculty of Commerce and Business, Department of Commerce, Delhi School of Economics, University of Delhi, Delhi 110007")
    office_email = models.EmailField(default="office@commerce.example")
    website_email = models.EmailField(default="website@commerce.example")
    grievance_email = models.EmailField(default="grievance@commerce.example")
    phd_email = models.EmailField(default="phd@commerce.example")
    instagram_url = models.URLField(blank=True, default="https://www.instagram.com/fcb.du")
    linkedin_url = models.URLField(blank=True)
    map_url = models.URLField(blank=True, default="https://www.google.com/maps?q=28.684567,77.209242")
    ribbon_text = models.CharField(max_length=160, blank=True, default="Diamond Jubilee year. The 12th International Commerce Conference opens on 22 January 2027.")
    ribbon_link_label = models.CharField(max_length=60, blank=True, default="Call for papers")
    ribbon_link_url = models.CharField(max_length=300, blank=True, default="/events/")

    panels = [FieldPanel(name) for name in ["address", "office_email", "website_email", "grievance_email", "phd_email",
                                           "instagram_url", "linkedin_url", "map_url", "ribbon_text", "ribbon_link_label", "ribbon_link_url"]]

    class Meta:
        verbose_name = "site settings"
        verbose_name_plural = "site settings"

    def __str__(self):
        return "Site settings"

    @classmethod
    def load(cls):
        obj = cls.objects.first()
        return obj or cls()
