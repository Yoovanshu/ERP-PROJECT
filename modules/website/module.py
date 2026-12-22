"""Plugs the public website in: page seeding and site search over Wagtail pages."""
from core.modules import FCBModule, SearchResult, register


@register
class WebsiteModule(FCBModule):
    key = "website"
    title = "Public website"
    description = "Wagtail pages, the home page scroll story, search and site settings."
    depends_on = ("core", "academics", "people")

    def personal_data(self):
        from .personal import DECLARATIONS

        return DECLARATIONS

    def personal_data_exempt(self):
        from .personal import EXEMPT

        return EXEMPT

    def public_search(self, query):
        from wagtail.models import Page

        hits = []
        for page in Page.objects.live().public().search(query)[:8]:
            specific = page.specific
            if specific.__class__.__name__ == "HomePage":
                continue
            text = getattr(specific, "intro", "") or getattr(specific, "summary", "") or ""
            hits.append(SearchResult(page.title, page.url or "/", "Page", str(text)[:160], getattr(specific, "tone", "sky")))
        return hits

    def events_emitted(self):
        return []

    def scheduled_jobs(self):
        from .jobs import sync_editor_group

        return [sync_editor_group]

    def seed_reference(self):
        from .seed import seed_pages

        return seed_pages()
