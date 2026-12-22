"""The Image block of a page body: WebP in three sizes (a srcset), its size so the page keeps room, lazy loading and async decoding, the alt text and the
caption it always had, and a quiet page (visitors) or a note (editors) when the picture file is gone."""
import re

import pytest
from django.core.exceptions import ValidationError

from modules.website import media_services
from modules.website.blocks import ImageBlock

from .media_files import image_block, make_page


def figure_of(client, page):
    html = client.get(page.url, secure=False).content.decode()
    found = re.search(r'<figure class="block figure">.*?</figure>', html, re.S)
    return html, (found.group(0) if found else "")


def attributes(tag):
    return dict(re.findall(r'([a-z-]+)="([^"]*)"', tag))


def test_a_large_picture_is_served_as_webp_in_three_sizes_with_its_size_lazy_and_async(client, site, picture):
    page = make_page(site, [image_block(picture("Wide", 2000, 1000), "Students on the lawn", "The lawn in October")])
    _, figure = figure_of(client, page)
    tag = attributes(re.search(r"<img [^>]*>", figure).group(0))
    candidates = [part.strip().rsplit(" ", 1) for part in tag["srcset"].split(",")]
    assert [width for _, width in candidates] == ["480w", "960w", "1400w"]
    assert all(address.endswith(".webp") for address, _ in candidates) and tag["src"] == candidates[-1][0]
    assert (tag["width"], tag["height"]) == ("1400", "700")
    assert tag["alt"] == "Students on the lawn" and tag["loading"] == "lazy" and tag["decoding"] == "async"
    assert tag["sizes"] == "(min-width: 900px) 800px, calc(100vw - 32px)"
    assert '<figcaption class="small muted">The lawn in October</figcaption>' in figure


def test_a_small_picture_is_not_enlarged_and_lists_each_size_once(client, site, picture):
    page = make_page(site, [image_block(picture("Small", 300, 200), "A small photo")])
    _, figure = figure_of(client, page)
    tag = attributes(re.search(r"<img [^>]*>", figure).group(0))
    assert tag["srcset"].count(",") == 0 and tag["srcset"].endswith(" 300w") and (tag["width"], tag["height"]) == ("300", "200")
    assert "figcaption" not in figure


def test_a_medium_picture_gets_only_the_sizes_it_can_fill(client, site, picture):
    page = make_page(site, [image_block(picture("Medium", 1000, 500), "A medium photo")])
    _, figure = figure_of(client, page)
    assert re.findall(r" (\d+)w", attributes(re.search(r"<img [^>]*>", figure).group(0))["srcset"]) == ["480", "960", "1000"]


def test_the_view_is_none_for_no_picture_and_for_a_picture_whose_file_is_gone(site, picture):
    assert media_services.body_image_view(None, "Nothing") is None
    gone = picture("Gone", 800, 600)
    gone.file.storage.delete(gone.file.name)
    assert media_services.body_image_view(gone, "Gone") is None


def test_a_picture_whose_file_is_gone_shows_visitors_nothing_and_editors_a_note(client, site, picture, make_user):
    only = picture("Only", 1800, 1200)
    page = make_page(site, [image_block(only, "The only picture")])
    only.file.storage.delete(only.file.name)
    html, figure = figure_of(client, page)
    assert figure == "" and "slot-placeholder" not in html and "The only picture" not in html
    client.force_login(make_user("e@test.example", "website_editor"))
    html, _ = figure_of(client, page)
    assert "Picture: the file cannot be shown" in html


def test_alt_text_is_still_required(picture):
    block = ImageBlock()
    value = block.to_python({"image": picture("Alt", 800, 600).pk, "alt": "", "caption": ""})
    with pytest.raises(ValidationError):
        block.clean(value)
    block.clean(block.to_python({"image": picture("Alt2", 800, 600).pk, "alt": "A real description", "caption": ""}))
