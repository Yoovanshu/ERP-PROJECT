"""The module contract: every feature is an object with the same shape.

Each feature folder under modules/ defines one subclass of FCBModule in its
module.py and registers it with @register. The portals ask the registry what
menu items and dashboard cards to show, so adding a module never means editing
the portal code.

    @register
    class BookingsModule(FCBModule):
        key = "bookings"
        title = "Hall bookings"
        def nav_items(self):
            return [NavItem("Book a hall", "bookings:student_home", "door", "student")]
"""
import logging
from dataclasses import dataclass, field
from typing import Callable, Optional

from django.core.cache import cache
from django.urls import NoReverseMatch, reverse

FLAGS_KEY = "fcb:module-flags"  # the cache key of the module switches (`ModuleRegistry._flags`)


@dataclass(frozen=True)
class NavItem:
    """One entry in a portal's sidebar."""

    label: str
    url_name: str
    icon: str
    portal: str  # "student" | "faculty" | "office"
    order: int = 100
    section: str = ""  # heading the item sits under in the sidebar
    roles: tuple = ()  # extra roles required (any of); empty means everyone in the portal
    visible: Optional[Callable] = None  # fn(user) -> bool, for conditions like "is a PhD scholar"
    badge: Optional[Callable] = None  # fn(user) -> int or None, e.g. number of requests waiting

    def url(self):
        try:
            return reverse(self.url_name)
        except NoReverseMatch:
            return "#"


@dataclass(frozen=True)
class Widget:
    """A card on a portal home page. `context(request)` returns a dict, or None to hide the card."""

    template: str
    portal: str
    order: int = 100
    context: Optional[Callable] = None
    roles: tuple = ()
    span: int = 1  # how many of the three dashboard columns the card spans
    tone: str = ""  # optional tinted background: sky, bougainvillea, marigold, neem, lilac


@dataclass(frozen=True)
class SearchResult:
    """One hit in site search or the portal quick-find (Cmd/Ctrl + K)."""

    title: str
    url: str
    kind: str  # shown as a small label, e.g. "Faculty", "Course", "Notice"
    snippet: str = ""
    tone: str = ""  # optional colour key (sky, bougainvillea, marigold, neem, lilac)


@dataclass(frozen=True)
class Kpi:
    """One number on the Reports dashboard. `alert` puts it in "Needs attention" when the value is not zero."""

    group: str  # heading it sits under, e.g. "Service desk"
    label: str
    value: object
    hint: str = ""
    tone: str = "sky"
    url: str = ""
    order: int = 100
    alert: bool = False


@dataclass(frozen=True)
class Report:
    """A table anyone allowed can view, and download as Excel (a table that names people: office staff only). `rows(request)` returns lists matching `header`."""

    key: str  # unique across modules, used in the URL
    title: str
    description: str
    header: tuple
    rows: Callable
    group: str = ""
    roles: tuple = ()  # extra roles needed (any of); empty means every office user
    named: bool = True  # the table names people: only office staff download it as Excel (the Dean reads it on screen). False for counts and figures only.


# What a declaration of personal data may say. core/tests/test_personal_data_registry.py checks it.
PERSONAL_CATEGORIES = ("identity", "contact", "academic", "attendance", "financial", "sensitive", "grievance", "research", "account",
                       "communication", "media", "location")
ANONYMISE_RULES = ("blank", "null", "placeholder", "hash", "scrub", "filename", "keep")
# Why free text written by staff about a case is not rewritten: a name inside it cannot be found reliably, so a person reviews it.
STAFF_TEXT = "written by staff about a case; reviewed by the data protection officer during an erasure request"


def placeholder(text="Removed"):
    """The anonymise rule "replace with this text", for example `placeholder("Former student")`."""
    return f"placeholder:{text}"


def keep(reason):
    """The anonymise rule "leave as it is", with the reason in plain words, for example `keep("Kept for the audit trail")`."""
    return f"keep:{reason}"


@dataclass(frozen=True)
class PersonalData:
    """One declaration: a table (or a group of its columns) that holds personal data, and what happens to it.

    `model` is "app_label.ModelName". `fields` are the columns that hold the personal data. `category` is one of PERSONAL_CATEGORIES;
    `purpose` and `who_sees` are plain words (who_sees agrees with docs/security/permission-matrix.md); `retention` is a key of the
    schedule in core/retention.py. `person` is the lookup from the table to core.User ("user", "student__user", "owner"; "pk" for the
    user table itself). `anonymise` gives each field its rule: "blank", "null", "hash" (a stable pseudonym), "scrub" (free text, or every
    value of a JSON column, becomes "Text removed when personal data was anonymised on <full date>"), "filename" (a file name becomes
    "file.<ext>"), `placeholder("text")` or `keep("reason")`. `clock` is the date column the retention period counts from (a path from the table; "created_at" unless
    stated). `where` narrows which of the linked rows are the person's own, for the download, the anonymising and the retention review (a dict of
    filters on the declared table, or a `Q` object; e.g. the messages written by the person who raised the case). `export_where`
    narrows only what the person receives in their download (for example, no internal notes). `note` is shown in the data inventory, for a
    "To confirm:" line.
    """

    model: str
    fields: tuple
    category: str
    purpose: str
    who_sees: str
    retention: str
    person: str
    anonymise: dict = field(default_factory=dict)
    clock: str = "created_at"
    export_where: dict = field(default_factory=dict)
    note: str = ""
    where: object = None  # a dict of filters, or a Q object

    def __post_init__(self):
        object.__setattr__(self, "fields", tuple(self.fields))


class FCBModule:
    """Base class for a feature module. Override only what the module needs."""

    key = ""
    title = ""
    description = ""
    depends_on: tuple = ()

    def nav_items(self):
        """Sidebar entries (list of NavItem)."""
        return []

    def widgets(self):
        """Dashboard cards (list of Widget)."""
        return []

    def events_emitted(self):
        """Names of events this module publishes (documentation and checks)."""
        return []

    def public_search(self, query):
        """Hits for the public site search (list of SearchResult)."""
        return []

    def portal_search(self, query, request):
        """Hits for the signed-in quick-find, already filtered to what this person may see."""
        return []

    def subject_facts(self, student, group):
        """Facts this module adds to a student's subject card, e.g.
        [{"label": "Attendance", "value": "82%", "tone": "neem", "url": "..."}]."""
        return []

    def subject_facts_for(self, student, groups):
        """The facts for all of a student's subjects at once: {group id: facts}. The My subjects page asks this, not `subject_facts` for each group in turn.
        The default does ask `subject_facts` group by group; a module whose facts need a query for every group overrides this to answer with a few
        queries for all of them, so the page costs the same for 4 subjects or 16."""
        return {group.pk: self.subject_facts(student, group) for group in groups}

    def seed_reference(self):
        """Load real reference data that is safe in production (programmes, courses, faculty)."""
        return None

    def seed_demo(self, ctx):
        """Load demo data. `ctx` is a dict shared between modules, filled in dependency order."""
        return None

    def scheduled_jobs(self):
        """Callables run by `python manage.py run_jobs` (every few minutes in production)."""
        return []

    def background_tasks(self):
        """Callables run by the worker (`manage.py run_worker`) every few seconds, to do work that was queued by a request (a PDF to render).
        Each takes no arguments, handles a small batch under a database lock so two workers never do the same item, and returns how many items it
        handled (the worker sleeps only when every task returned zero). A task must be safe to run when there is nothing to do."""
        return []

    def kpis(self, request):
        """Numbers for the Reports dashboard (list of Kpi), already limited to what this person may see."""
        return []

    def reports(self):
        """Downloadable tables (list of Report)."""
        return []

    def programme_facts(self, programme):
        """Columns for the Dean's programme overview: [{"label": "Attendance", "value": 86, "display": "86%", "tone": "neem"}]."""
        return []

    # --- personal data (DPDP Act 2023): declare it here, and core/personal_data.py does the export and the anonymising ---
    def personal_data(self):
        """The personal data this module holds (list of PersonalData). A module with none returns nothing and needs no more code."""
        return []

    def personal_data_exempt(self):
        """Links to a person that are deliberately NOT declared: {"app.Model": reason, "app.Model.field": reason}. A test fails for any
        link to a person, or any column that looks personal, that is neither declared nor listed here with a reason."""
        return {}

    def export_personal_data(self, user):
        """Everything this module holds about `user`, as a JSON-safe dict {"app.Model": [row, ...]}. Their own records only.
        The default reads the declarations; override it (and call super) where the generic way is wrong, for example encrypted answers."""
        from . import personal_engine

        return personal_engine.export_declared(self.personal_data(), user)

    def anonymise_personal_data(self, user, reason, by):
        """Replace the declared personal fields of `user`'s rows by their rules. Keeps every row. Safe to run twice.
        Returns {"app.Model": number of rows changed}. The default reads the declarations; override it (and call super) where needed."""
        from . import personal_engine

        return personal_engine.anonymise_declared(self.personal_data(), user)


class Registry:
    def __init__(self):
        self._modules = {}

    def register(self, module):
        if not module.key:
            raise ValueError(f"{module.__class__.__name__} needs a key")
        self._modules[module.key] = module

    def all(self):
        return [self._modules[k] for k in sorted(self._modules)]

    def get(self, key):
        return self._modules.get(key)

    def _flags(self):
        """{module key: switched on?} for the modules that have a switch. Read from the cache (30 seconds), then the database.

        Kept on the current request as well: a page asks "is this module on?" for every module several times (the sidebar, the home page, the
        subject facts), and with Redis as the cache every question was a round trip. Measured in a load test: 40 cache reads for one
        student home page, about a fifth of the time the page spent in Python. Outside a request (the jobs, the worker) the cache is asked each time."""
        from .middleware import get_current_request

        request = get_current_request()
        kept = getattr(request, "_fcb_module_flags", None) if request is not None else None
        if kept is not None:
            return kept
        flags = cache.get(FLAGS_KEY)
        if flags is None:
            from .models import ModuleFlag

            try:
                flags = {f.key: f.enabled for f in ModuleFlag.objects.all()}
            except Exception:  # table missing during first migrate
                flags = {}
            cache.set(FLAGS_KEY, flags, 30)
        if request is not None:
            request._fcb_module_flags = flags
        return flags

    def forget_flags(self):
        """Drop the cached switches (and the copy kept on the current request), after a module was switched on or off, so the next question reads the database."""
        from .middleware import get_current_request

        cache.delete(FLAGS_KEY)
        request = get_current_request()
        if request is not None and hasattr(request, "_fcb_module_flags"):
            del request._fcb_module_flags

    def is_enabled(self, key):
        return self._flags().get(key, True)

    def enabled(self):
        flags = self._flags()  # once, not once for every module
        return [m for m in self.all() if flags.get(m.key, True)]

    def in_dependency_order(self):
        """Modules sorted so each comes after the modules it depends on."""
        ordered, seen = [], set()

        def visit(module, trail=()):
            if module.key in seen:
                return
            if module.key in trail:
                raise ValueError(f"Circular module dependency: {' -> '.join(trail + (module.key,))}")
            for dep in module.depends_on:
                if dep in self._modules:
                    visit(self._modules[dep], trail + (module.key,))
            seen.add(module.key)
            ordered.append(module)

        core = self._modules.get("core")
        if core:
            visit(core)
        for module in self.all():
            visit(module)
        return ordered

    def nav_for(self, user, portal):
        """Sidebar items for this person in this portal, grouped by section, in order."""
        items = []
        for module in self.enabled():
            for item in module.nav_items():
                if item.portal != portal:
                    continue
                if item.roles and not user.has_role(*item.roles):
                    continue
                if item.visible and not item.visible(user):
                    continue
                items.append(item)
        items.sort(key=lambda i: (i.order, i.label))
        sections = []
        for item in items:
            if not sections or sections[-1][0] != item.section:
                sections.append((item.section, []))
            sections[-1][1].append(item)
        return sections

    def widgets_for(self, request, portal):
        cards = []
        for module in self.enabled():
            for widget in module.widgets():
                if widget.portal != portal:
                    continue
                if widget.roles and not request.user.has_role(*widget.roles):
                    continue
                context = widget.context(request) if widget.context else {}
                if context is None:
                    continue
                cards.append((widget, context))
        cards.sort(key=lambda pair: pair[0].order)
        return cards


    # --- reports (the analytics module reads these; a failing module never breaks the page) ---
    def _safe(self, module, method, *args):
        try:
            return list(getattr(module, method)(*args) or [])
        except Exception:  # noqa: BLE001
            logging.getLogger("fcb.modules").exception("%s.%s failed", module.key, method)
            return []

    def kpis_for(self, request):
        rows = [k for m in self.enabled() for k in self._safe(m, "kpis", request)]
        return sorted(rows, key=lambda k: (k.order, k.group, k.label))

    def reports_for(self, user):
        rows = [r for m in self.enabled() for r in self._safe(m, "reports")]
        return [r for r in rows if not r.roles or user.has_role(*r.roles)]

    def programme_facts(self, programme):
        return [f for m in self.enabled() for f in self._safe(m, "programme_facts", programme)]


registry = Registry()


def register(cls):
    """Class decorator used in each module's module.py."""
    registry.register(cls())
    return cls
