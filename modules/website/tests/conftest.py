"""Fixtures for the website tests: a Wagtail site with a home page, pictures, and people who may or may not change the brand."""
import pytest
from wagtail.images.models import Image
from wagtail.images.tests.utils import get_test_image_file
from wagtail.models import Collection, Locale, Page, Site

from modules.website import editors
from modules.website.models import BrandSettings, HomePage

from .media_files import fill_media


@pytest.fixture
def site(db):
    """The default Wagtail site, with a home page and the root picture collection (a database built without migrations has neither)."""
    Locale.objects.get_or_create(language_code="en")
    Collection.add_root(name="Root")
    root = Page.add_root(title="Root", slug="root")
    home = root.add_child(instance=HomePage(title="Home", slug="home"))
    return Site.objects.create(hostname="testserver", root_page=home, is_default_site=True)


@pytest.fixture
def picture(site):
    """Makes a picture in the Wagtail library: `picture("Title", width, height)`, 640 by 480 by default. (It needs the site fixture for the root collection.)"""
    def make(title="Picture", width=640, height=480):
        return Image.objects.create(title=title, file=get_test_image_file(filename=f"{title}.png", size=(width, height)))
    return make


@pytest.fixture
def brand_row(site):
    """The saved Brand and media row of the default site, with every slot empty."""
    return BrandSettings.objects.create(site=site)


@pytest.fixture
def filled(brand_row, picture):
    """A brand row with every picture slot filled, and the home page video, the home page gallery (3 photos) and every section banner too."""
    for slot in ("logo_header", "logo_footer", "logo_signin", "favicon", "logo_letterhead", "logo_email"):
        setattr(brand_row, slot, picture(slot))
    brand_row.social_preview = picture("social_preview", 1700, 1000)  # Wagtail never enlarges a picture, so these two are big enough to be cropped
    brand_row.hero_image = picture("hero_image", 1700, 1000)
    brand_row.hero_alt = "Students on the lawn"
    brand_row.save()
    fill_media(brand_row, picture)
    return brand_row


@pytest.fixture
def media_filled(brand_row, picture):
    """A brand row with only the video, gallery and banner slots filled (no logos, colours or fonts)."""
    return fill_media(brand_row, picture)


@pytest.fixture
def editor(make_user):
    person = make_user("webeditor@test.example", "website_editor")
    editors.sync_user(person.pk)
    return person



@pytest.fixture(autouse=True)
def fresh_caches():
    """Wagtail remembers renditions in the cache by picture number, and the numbers start again in every test: empty the caches around each test."""
    from django.core.cache import caches

    for cache in caches.all():
        cache.clear()
    yield
    for cache in caches.all():
        cache.clear()
