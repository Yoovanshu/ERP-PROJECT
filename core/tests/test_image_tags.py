"""Every picture in a page template says its size and loads kindly: `width` and `height` (so the page does not jump while the picture arrives),
`loading` (lazy, or eager on purpose for the first picture of a page) and `decoding="async"`. PDF templates (`pdf/`) are left alone: a print file is
drawn by a different engine and needs the picture at print quality.

The test reads every template of the project and fails with the list of `<img>` tags that are missing something. A few tags are allowed to skip
`loading` and `decoding`, each for a reason written below; they still need `width` and `height`. If you add a picture, give it the attributes;
add it to the list only when lazy loading would be wrong or meaningless, and say why."""
import re
from pathlib import Path

from django.conf import settings

BASE = Path(settings.BASE_DIR)
ROOTS = ("core", "modules", "portals", "ui", "config")

# template (from the project folder) -> why its pictures need no `loading` and `decoding`; they still need `width` and `height`
SIZE_ONLY = {
    "modules/attendance/templates/attendance/partials/code_block.html": "A QR code made in the page as a data address: there is nothing to wait for, so lazy loading means nothing.",
    "modules/services/templates/services/partials/idcard_back.html": "The QR code on the back of the ID card, a data address in the page: nothing to wait for.",
    "ui/templates/ui/components/brand_logo.html": "The logo in the header and footer is the first picture on every page: lazy loading would delay it.",
}


def templates():
    for root in ROOTS:
        for path in sorted((BASE / root).rglob("*")):
            parts = path.relative_to(BASE).parts
            if path.suffix in (".html", ".txt") and "templates" in parts and "pdf" not in parts[:-1]:
                yield path


def img_tags(text):
    """(line number, tag text) of every `<img ...>` in a template. A `>` inside `{{ }}` or `{% %}` does not end the tag."""
    found = []
    for start in re.finditer(r"<img\b", text):
        index, depth = start.end(), 0
        while index < len(text):
            if text.startswith(("{{", "{%"), index):
                depth += 1
                index += 2
                continue
            if text.startswith(("}}", "%}"), index) and depth:
                depth -= 1
                index += 2
                continue
            if text[index] == ">" and not depth:
                break
            index += 1
        found.append((text.count("\n", 0, start.start()) + 1, text[start.start():index + 1]))
    return found


def has(tag, name):
    return re.search(rf"\s{name}=", tag) is not None


def problems():
    found = []
    for path in templates():
        relative = path.relative_to(BASE).as_posix()
        for line, tag in img_tags(path.read_text(encoding="utf-8")):
            missing = [name for name in ("width", "height") if not has(tag, name)]
            if relative not in SIZE_ONLY:
                missing += [name for name in ("loading", "decoding") if not has(tag, name)]
            if missing:
                found.append(f"{relative}:{line} is missing {', '.join(missing)}: {tag[:110]}")
    return found


def test_every_picture_in_a_page_template_has_width_height_loading_and_async_decoding():
    assert problems() == []


def test_the_scan_really_finds_the_pictures_and_catches_a_missing_attribute():
    assert len([tag for path in templates() for tag in img_tags(path.read_text(encoding="utf-8"))]) >= 12
    tags = img_tags('<p>\n<img src="{% if a > b %}x{% endif %}" width="1" alt="">')
    assert tags == [(2, '<img src="{% if a > b %}x{% endif %}" width="1" alt="">')] and not has(tags[0][1], "height")
    assert has('<img src="x" loading="lazy">', "loading") and not has('<img src="x" data-loading="lazy">', "loading")


def test_pdf_templates_are_not_scanned():
    scanned = {path.relative_to(BASE).as_posix() for path in templates()}
    assert "modules/services/templates/services/pdf/letter.html" not in scanned and "modules/services/templates/services/pdf/id_cards.html" not in scanned
    assert "modules/people/templates/people/partials/person_card.html" in scanned


def test_every_allowed_template_still_exists_has_a_picture_and_gives_a_reason():
    for relative, reason in SIZE_ONLY.items():
        path = BASE / relative
        assert path.exists() and img_tags(path.read_text(encoding="utf-8")), f"{relative} no longer has a picture: take it off the list"
        assert len(reason) > 20
