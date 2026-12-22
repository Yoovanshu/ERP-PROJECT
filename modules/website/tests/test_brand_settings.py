"""The Brand and media settings: what is refused, who may change them, and the audit row for every change."""
import pytest
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile

from core.models import AuditEvent
from modules.website.models import BrandSettings, PhotoStripItem


def edit_url(site):
    return f"/cms/settings/website/brandsettings/{site.pk}/"


def brand_audit():
    """The audit rows this feature writes (Wagtail's own "wagtail.edit" bridge rows are a separate, earlier mechanism)."""
    return AuditEvent.objects.filter(object_type="website.BrandSettings", action__in=["create", "update"])


def form_data(**changes):
    """What the Wagtail form posts for an empty Brand and media page, with `changes` on top."""
    data = {"strip_enabled": "on", "strip_items-TOTAL_FORMS": "0", "strip_items-INITIAL_FORMS": "0",
            "strip_items-MIN_NUM_FORMS": "0", "strip_items-MAX_NUM_FORMS": "12",
            "gallery_items-TOTAL_FORMS": "0", "gallery_items-INITIAL_FORMS": "0",
            "gallery_items-MIN_NUM_FORMS": "0", "gallery_items-MAX_NUM_FORMS": "24"}
    data.update(changes)
    return data


# --- the data rules ------------------------------------------------------------------------------------------------

def test_a_pale_accent_is_refused_on_save_with_the_ratio_in_plain_words(brand_row):
    brand_row.accent_light = "#FFD54F"
    with pytest.raises(ValidationError) as caught:
        brand_row.full_clean()
    message = " ".join(caught.value.message_dict["accent_light"])
    assert "to 1" in message and "4.5 to 1" in message and "light theme" in message


def test_a_good_accent_is_accepted_and_written_in_capitals(brand_row):
    brand_row.accent_light, brand_row.accent_dark, brand_row.primary_light = "#b3105e", "ff7db8", "#d81b72"
    brand_row.full_clean()
    assert (brand_row.accent_light, brand_row.accent_dark, brand_row.primary_light) == ("#B3105E", "#FF7DB8", "#D81B72")


def test_something_that_is_not_a_colour_is_refused(brand_row):
    brand_row.primary_dark = "red; background: url(x)"
    with pytest.raises(ValidationError) as caught:
        brand_row.full_clean()
    assert "primary_dark" in caught.value.message_dict


def test_a_hero_picture_without_alt_text_is_refused_and_with_alt_text_accepted(brand_row, picture):
    brand_row.hero_image = picture("Hero")
    with pytest.raises(ValidationError) as caught:
        brand_row.full_clean()
    assert "Alt text is required" in " ".join(caught.value.message_dict["hero_alt"])
    brand_row.hero_alt = "Students on the lawn outside the department"
    brand_row.full_clean()


def test_every_strip_photo_needs_alt_text(brand_row, picture):
    item = PhotoStripItem(brand=brand_row, image=picture("One"), alt="")
    with pytest.raises(ValidationError) as caught:
        item.full_clean(exclude=["brand"])
    assert "alt" in caught.value.message_dict


def test_a_font_must_be_a_real_woff2_file(brand_row):
    brand_row.heading_font = SimpleUploadedFile("fake.woff2", b"this is not a font at all")
    with pytest.raises(ValidationError) as caught:
        brand_row.full_clean()
    assert "WOFF2" in " ".join(caught.value.message_dict["heading_font"])
    brand_row.heading_font = SimpleUploadedFile("real.woff2", b"wOF2" + b"\0" * 64)
    brand_row.full_clean()


def test_a_font_with_the_wrong_extension_is_refused(brand_row):
    brand_row.body_font = SimpleUploadedFile("font.ttf", b"wOF2" + b"\0" * 64)
    with pytest.raises(ValidationError):
        brand_row.full_clean()


def test_an_oversized_font_is_refused(brand_row):
    brand_row.body_font = SimpleUploadedFile("big.woff2", b"wOF2" + b"\0" * 1_600_000)
    with pytest.raises(ValidationError) as caught:
        brand_row.full_clean()
    assert "1.5 MB" in " ".join(caught.value.message_dict["body_font"])


# --- who may change it ---------------------------------------------------------------------------------------------

def test_a_website_editor_opens_and_saves_the_page(client, site, editor):
    client.force_login(editor)
    page = client.get(edit_url(site))
    assert page.status_code == 200 and b"Hero picture" in page.content and b"Photo strip" in page.content
    saved = client.post(edit_url(site), form_data(accent_light="#B3105E", primary_light="#D81B72"))
    assert saved.status_code == 302
    assert BrandSettings.objects.get(site=site).accent_light == "#B3105E"


def test_the_page_refuses_a_failing_colour_and_keeps_what_was_saved(client, site, editor):
    client.force_login(editor)
    refused = client.post(edit_url(site), form_data(accent_light="#FFD54F"))
    assert refused.status_code == 200 and b"4.5 to 1" in refused.content
    assert not BrandSettings.objects.filter(site=site, accent_light="#FFD54F").exists()


def test_the_page_refuses_a_hero_picture_with_no_alt_text(client, site, editor, picture):
    client.force_login(editor)
    refused = client.post(edit_url(site), form_data(hero_image=picture("Hero").pk))
    assert refused.status_code == 200 and b"Alt text is required" in refused.content
    assert not BrandSettings.objects.filter(site=site).exclude(hero_image=None).exists()


def test_a_strip_photo_without_alt_text_is_refused_on_the_page(client, site, editor, picture):
    client.force_login(editor)
    data = form_data(**{"strip_items-TOTAL_FORMS": "1", "strip_items-0-image": picture("One").pk, "strip_items-0-alt": "",
                        "strip_items-0-ORDER": "1", "strip_items-0-DELETE": ""})
    refused = client.post(edit_url(site), data)
    assert refused.status_code == 200
    assert not PhotoStripItem.objects.exists()


@pytest.mark.parametrize("held", [("office_staff",), ("faculty",), ("student",), ("dean",)])
def test_other_roles_cannot_open_or_change_the_page(client, site, make_user, held):
    person = make_user("other@test.example", *held)
    client.force_login(person)
    assert client.get(edit_url(site)).status_code in (302, 403)
    assert client.post(edit_url(site), form_data(accent_light="#B3105E")).status_code in (302, 403)
    assert not BrandSettings.objects.filter(accent_light="#B3105E").exists()


def test_a_visitor_who_is_not_signed_in_cannot_open_the_page(client, site):
    assert client.get(edit_url(site)).status_code in (302, 403, 404)


def test_a_super_admin_may_change_the_brand(client, site, make_user):
    from modules.website import editors

    person = make_user("admin@test.example", "super_admin")
    editors.sync_user(person.pk)
    client.force_login(person)
    assert client.post(edit_url(site), form_data(accent_light="#B3105E")).status_code == 302


def test_the_editor_group_holds_the_brand_permission_and_cannot_delete_it(editor):
    from modules.website import editors

    names = {p.codename for p in editors.ensure_group().permissions.all()}
    assert {"change_brandsettings", "view_brandsettings"} <= names
    assert "delete_brandsettings" not in names


# --- the audit row -------------------------------------------------------------------------------------------------

def test_the_first_visit_writes_a_create_row_and_each_change_an_update_row_naming_the_slots(client, site, editor):
    client.force_login(editor)
    client.post(edit_url(site), form_data(accent_light="#B3105E"))
    rows = brand_audit().order_by("id")
    assert [row.action for row in rows] == ["create", "update"] and rows[0].actor == editor and rows[0].summary == "Brand and media settings created"
    assert rows[1].changes["after"] == {"accent_light": "#B3105E"} and rows[1].summary.endswith(": accent_light")
    client.post(edit_url(site), form_data(accent_light="#B3105E", primary_light="#D81B72"))
    latest = brand_audit().order_by("id").last()
    assert latest.action == "update" and latest.actor == editor
    assert latest.changes["before"]["primary_light"] == "" and latest.changes["after"]["primary_light"] == "#D81B72"
    assert "primary_light" in latest.summary and "accent_light" not in latest.summary


def test_saving_with_no_change_writes_no_audit_row(client, site, editor):
    client.force_login(editor)
    client.post(edit_url(site), form_data(accent_light="#B3105E"))
    client.post(edit_url(site), form_data(accent_light="#B3105E"))
    assert brand_audit().count() == 2  # one create and one update, nothing for the second save


def test_a_change_to_the_strip_is_audited_too(brand_row, picture):
    PhotoStripItem.objects.create(brand=brand_row, image=picture("One"), alt="A lecture", sort_order=0)
    brand_row.strip_enabled = False
    brand_row.save()
    row = brand_audit().latest("id")
    assert row.changes["after"]["strip_enabled"] is False
