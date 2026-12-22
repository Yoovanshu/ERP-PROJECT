"""Values the public page frame needs: menu, footer programmes, site settings.

Everything is lazy, so portal pages (which do not show the public frame) never
pay for these queries.
"""
from django.utils.functional import SimpleLazyObject

PUBLIC_NAV = [
    ("Programmes", "/programmes/"),
    ("Faculty", "/people/"),
    ("Admissions", "/admissions/"),
    ("Research", "/research/"),
    ("Events", "/events/"),
    ("Notices", "/notices/"),
    ("Campus now", "/campus/"),
]


def _settings():
    from .models import SiteSettings

    return SiteSettings.load()


def _programmes():
    from modules.academics.models import Programme

    return list(Programme.objects.filter(is_active=True).order_by("order"))


def _brand(request):
    from .brand_services import Brand

    return Brand(user=getattr(request, "user", None), request=request)


def brand(request):
    """`brand`: the brand slots (logos, colours, fonts, home page pictures) for this request, only read from the database when a template asks."""
    return {"brand": SimpleLazyObject(lambda: _brand(request))}


def public(request):
    path = getattr(request, "path", "/")
    return {
        "site_settings": SimpleLazyObject(_settings),
        "footer_programmes": _programmes,
        "public_nav": [{"label": label, "url": url, "active": path.startswith(url)} for label, url in PUBLIC_NAV],
    }
