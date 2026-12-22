"""Template helpers used everywhere. Loaded automatically (see TEMPLATES "builtins").

    {% icon "calendar" %}                     an icon from ui/static/ui/icons.svg
    {% icon "check" size=16 class="muted" %}
    {{ person.full_name|initials }}           "VS"
    {{ obj|tone }}                            programme colour key: sky, bougainvillea, marigold, neem, lilac
    {{ 1234567|rupees }}                      "₹12,34,567" (Indian grouping)
    {{ 0.824|pct }} or {{ 82.4|pct }}         "82%"
    {{ some_date|fulldate }}                  "Tuesday, 29 September 2026"
    {% chip obj.status obj.get_status_display %}   coloured status pill
    {% field form.email %}                    a form field with label, help text and errors
    {% qs page=2 %}                           the current query string with one value changed
    {% render_widget widget ctx %}            a portal dashboard card
    {{ user|has_role:"faculty,office_staff" }}
    {% if file|can_open:request.user %}   a link to a private file, only for someone who can open it
"""
import datetime
from decimal import Decimal, InvalidOperation

from django import template
from django.core.exceptions import ValidationError
from django.templatetags.static import static
from django.template.loader import render_to_string
from django.utils.html import format_html
from django.utils.safestring import mark_safe

register = template.Library()

TONES = ("sky", "bougainvillea", "marigold", "neem", "lilac")

# Status value -> chip colour. Modules reuse these words so chips look the same everywhere.
STATUS_TONES = {
    "neutral": {
        "draft", "cancelled", "expired", "superseded", "closed", "collected", "retired", "planned",
        "released", "withdrawn_by_student", "not_started", "inactive", "alumni", "graduated",
    },
    "info": {
        "submitted", "in_review", "pending", "open", "in_progress", "scheduled", "running", "new",
        "applicant", "upcoming", "issuing", "queued",
    },
    "warn": {
        "held", "needs_correction", "overdue", "late", "extra", "rescheduled", "ready_to_collect",
        "returned", "due", "on_leave", "partial", "unverified", "shortage",
    },
    "good": {
        "approved", "confirmed", "issued", "verified", "published", "resolved", "active", "present",
        "paid", "conducted", "completed", "allocated", "done", "valid", "passed",
    },
    "bad": {"rejected", "absent", "revoked", "withdrawn", "failed", "clash", "lost", "invalid"},
    "lilac": {"on_duty", "medical", "waived", "exempt"},
}
_STATUS_LOOKUP = {value: tone for tone, values in STATUS_TONES.items() for value in values}


@register.simple_tag
def icon(name, size=20, **kwargs):
    """Inline SVG that points at one symbol of the shared sprite."""
    classes = "icon " + kwargs.get("class", "")
    label = kwargs.get("label")
    # The second string is fixed text with no input in it, so marking it safe is correct.
    aria = format_html('role="img" aria-label="{}"', label) if label else mark_safe('aria-hidden="true"')  # nosec B308
    return format_html(
        '<svg class="{}" width="{}" height="{}" {} focusable="false"><use href="{}#{}"></use></svg>',
        classes.strip(), size, size, aria, static("ui/icons.svg"), name,
    )


@register.filter
def initials(value):
    """Two letters for an avatar: first and last word, skipping titles like Prof. or Dr."""
    words = [w for w in str(value or "").replace(".", " ").split() if w.lower() not in {"prof", "dr", "mr", "mrs", "ms", "shri"}]
    if not words:
        return "?"
    if len(words) == 1:
        return words[0][:2].upper()
    return (words[0][0] + words[-1][0]).upper()


@register.filter
def tone(obj):
    """Colour key of the programme an object belongs to (falls back to sky)."""
    if obj is None:
        return "sky"
    if isinstance(obj, str):
        return obj if obj in TONES else "sky"
    for path in ("colour", "programme.colour", "batch.programme.colour", "section.batch.programme.colour",
                 "student.programme.colour", "offering.course.programme_colour"):
        target = obj
        try:
            for part in path.split("."):
                target = getattr(target, part)
        except AttributeError:
            continue
        if callable(target):
            target = target()
        if target in TONES:
            return target
    return "sky"


def _indian_grouping(integer_part):
    s = str(integer_part)
    if len(s) <= 3:
        return s
    head, tail = s[:-3], s[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return ",".join(groups) + "," + tail


@register.filter
def rupees(value, decimals=0):
    """₹ with Indian digit grouping: 1234567 -> ₹12,34,567."""
    if value in (None, ""):
        return ""
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return value
    negative = number < 0
    number = abs(number)
    decimals = int(decimals)
    quantised = round(number, decimals)
    integer_part = int(quantised)
    text = _indian_grouping(integer_part)
    if decimals:
        fraction = f"{quantised:.{decimals}f}".split(".")[1]
        text = f"{text}.{fraction}"
    return f"{'-' if negative else ''}₹{text}"


@register.filter
def indian(value):
    """Indian digit grouping without the currency sign: 15000 -> 15,000."""
    try:
        return _indian_grouping(int(value))
    except (TypeError, ValueError):
        return value


@register.filter
def pct(value, decimals=0):
    """0.824 or 82.4 -> "82%"."""
    if value in (None, ""):
        return "–"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return value
    if number <= 1 and not isinstance(value, int):
        number *= 100
    return f"{number:.{int(decimals)}f}%"


@register.filter
def fulldate(value):
    """Tuesday, 29 September 2026."""
    if not value:
        return ""
    if isinstance(value, datetime.datetime):
        from django.utils import timezone

        value = timezone.localtime(value) if timezone.is_aware(value) else value
    return f"{value:%A}, {value.day} {value:%B %Y}"


@register.filter
def shortdate(value):
    """29 Sep 2026."""
    if not value:
        return ""
    if isinstance(value, datetime.datetime):
        from django.utils import timezone

        value = timezone.localtime(value) if timezone.is_aware(value) else value
    return f"{value.day} {value:%b %Y}"


@register.filter
def clock(value):
    """09:30 (24-hour, local time)."""
    if not value:
        return ""
    if isinstance(value, datetime.datetime):
        from django.utils import timezone

        value = timezone.localtime(value) if timezone.is_aware(value) else value
    return f"{value:%H:%M}"


@register.filter
def has_role(user, keys):
    """{% if user|has_role:"faculty,office_staff" %}"""
    if not getattr(user, "is_authenticated", False):
        return False
    return user.has_role(*[k.strip() for k in str(keys).split(",") if k.strip()])


@register.filter
def can_open(stored_file, user):
    """{% if file|can_open:request.user %} ... {% else %}File kept by the office{% endif %}

    True when `user` may open this private file (`StoredFile.can_view`: the owner, or a module's file rule). `stored_file` is the file
    or its id; an empty value, an id that is not a file, or someone who is not signed in gives False. Use it wherever a page links to
    `core:stored_file`, so nobody is shown a link that answers "forbidden". It reads, never writes: opening the file still goes through
    the page that checks and audits it. The answer is kept on the user object for the rest of the request (a long list asks each rule once).
    """
    if not stored_file or not getattr(user, "is_authenticated", False):
        return False
    from core.models import StoredFile

    if not isinstance(stored_file, StoredFile):
        try:
            stored_file = StoredFile.objects.filter(pk=stored_file).first()
        except (ValueError, TypeError, ValidationError):
            return False
        if stored_file is None:
            return False
    seen = getattr(user, "_can_open_files", None)
    if seen is None:
        seen = {}
        user._can_open_files = seen
    if stored_file.pk not in seen:
        seen[stored_file.pk] = stored_file.can_view(user)
    return seen[stored_file.pk]


@register.filter
def get_item(mapping, key):
    """{{ mydict|get_item:key }} for dict lookups with a variable key."""
    try:
        return mapping.get(key)
    except AttributeError:
        return None


@register.filter
def startswith(value, prefix):
    return str(value or "").startswith(str(prefix or ""))


@register.filter
def split(value, sep=","):
    return [part.strip() for part in str(value or "").split(sep) if part.strip()]


@register.simple_tag
def chip(value, label=None, tone=None):
    """A status pill. The colour comes from STATUS_TONES unless `tone` is given."""
    key = str(value or "")
    chosen = tone or _STATUS_LOOKUP.get(key, "neutral")
    text = label or key.replace("_", " ").capitalize()
    return format_html('<span class="chip chip--{}" data-status="{}">{}</span>', chosen, key, text)


@register.simple_tag(takes_context=True)
def field(context, bound_field, **options):
    """Render one form field with our markup. Options: hint, layout ("inline"), label (override).

    The field template needs nothing from the request, so it is rendered WITHOUT one. Given a request, Django would run every context processor
    for every field, and a form of twenty fields on an office page would build the sidebar, with all its counters, twenty times over.

    The hint and the error messages are tied to the control with `aria-describedby` (their ids are `<id>_helptext` and `<id>_error`, the names Django
    uses itself), so a screen reader reads them with the field. A group of radio buttons or tick boxes carries them on the group instead."""
    if bound_field is None:
        return ""
    widget_type = bound_field.widget_type
    grouped = widget_type in ("radioselect", "checkboxselectmultiple")
    hint = options.get("hint") or bound_field.help_text
    described = []
    if bound_field.auto_id and not bound_field.is_hidden:
        if hint:
            described.append(f"{bound_field.auto_id}_helptext")
        if bound_field.errors:
            described.append(f"{bound_field.auto_id}_error")
    own = bound_field.field.widget.attrs.get("aria-describedby")
    all_ids = " ".join(([own] if own else []) + described)
    widget_html = None
    if described and not grouped:  # with no hint and no error there is nothing to point at, and Django's own output is right as it is
        widget_html = bound_field.as_widget(attrs={"aria-describedby": all_ids})
    return render_to_string(
        "ui/components/field.html",
        {"field": bound_field, "options": options, "widget_type": widget_type, "widget_html": widget_html, "grouped": grouped, "described": all_ids, "hint": hint},
    )


@register.simple_tag(takes_context=True)
def qs(context, **changes):
    """Current query string with some values replaced (None removes a key)."""
    request = context.get("request")
    params = request.GET.copy() if request else {}
    for key, value in changes.items():
        if value is None or value == "":
            params.pop(key, None)
        else:
            params[key] = value
    encoded = params.urlencode() if hasattr(params, "urlencode") else ""
    return f"?{encoded}" if encoded else "?"


@register.simple_tag(takes_context=True)
def render_widget(context, widget, widget_context):
    """Render a portal dashboard card declared by a module."""
    ctx = dict(widget_context or {})
    ctx.setdefault("request", context.get("request"))
    ctx.setdefault("user", context.get("user"))
    ctx["widget"] = widget
    return render_to_string(widget.template, ctx, request=context.get("request"))  # already marked safe: the template escaped its own values


@register.filter
def widthpct(value, total):
    """Percentage width for bars: {{ part|widthpct:whole }} -> "42.0"."""
    try:
        total = float(total)
        return f"{max(0.0, min(100.0, float(value) * 100.0 / total)) if total else 0:.1f}"
    except (TypeError, ValueError):
        return "0"
