"""Site search across Wagtail pages and every module's public records."""
from django.shortcuts import render

from core.modules import registry


def search(request):
    query = request.GET.get("q", "").strip()
    groups = []
    if len(query) >= 2:
        buckets = {}
        for module in registry.enabled():
            try:
                hits = module.public_search(query)
            except Exception:  # noqa: BLE001 - one module's search failing must not break the page
                continue
            for hit in hits:
                buckets.setdefault(hit.kind, []).append(hit)
        order = ["Programme", "Faculty", "Page", "Notice", "Course", "Event"]
        groups = sorted(buckets.items(), key=lambda kv: order.index(kv[0]) if kv[0] in order else 99)
    return render(request, "website/search.html", {"q": query, "groups": groups, "total": sum(len(v) for _, v in groups)})
