"""Show a stored answer in a readable way, whatever its type."""
from django import template
from django.urls import reverse
from django.utils.html import format_html, format_html_join

from core.templatetags.core_tags import can_open

register = template.Library()


@register.simple_tag(takes_context=True)
def show_answer(context, field, answers):
    """One stored answer as readable text. A file answer links to the file only when the person looking can open it; otherwise the page
    says the file is kept by the office (a link that ends in "forbidden" is never shown)."""
    value = answers.get(field.key) if answers else None
    if value in (None, "", [], {}):
        return format_html('<span class="faint">Not answered</span>')
    kind = field.field_type
    if kind in ("file", "photo", "signature"):
        if not can_open(value, getattr(context.get("request"), "user", None)):
            return format_html('<span class="faint">{}</span>', "File kept by the office")
        return format_html('<a href="{}">{}</a>', reverse("core:stored_file", args=[value]), "Open the file")
    if kind == "address" and isinstance(value, dict):
        return ", ".join(v for v in value.values() if v)
    if kind == "table" and isinstance(value, list):
        rows = format_html_join("", "<li>{}</li>", ((" / ".join(str(v) for v in row.values() if v),) for row in value))
        return format_html('<ul class="answer-list">{}</ul>', rows)
    if kind == "date":
        import datetime

        try:
            day = datetime.date.fromisoformat(str(value))
            return f"{day.day} {day:%B %Y}"
        except ValueError:
            return str(value)
    if isinstance(value, list):
        return ", ".join(str(v) for v in value)
    return str(value)


@register.filter
def answer_of(answers, key):
    return (answers or {}).get(key, "")
