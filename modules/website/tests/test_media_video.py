"""The video slots: an uploaded file or a YouTube or Vimeo link, in the "Home page video" slot and in the video block of any page.

Every video renders to something safe whatever is wrong with it: an empty slot, a deleted file, an unreadable file, a bad link. Embedded videos are click
to load: the page source holds no player and makes no request to YouTube or Vimeo.
"""
import re

import pytest
from django.core.exceptions import ValidationError
from django.core.files.storage import FileSystemStorage

from core.models import AuditEvent
from modules.website import media_checks
from modules.website.media_models import VideoClip
from modules.website.media_services import video_view

from .media_files import MP4, VTT, WEBM, make_clip, make_page, upload, video_block

YOUTUBE = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
VIMEO = "https://vimeo.com/76979871/abcdef1234"
ADD = "/cms/snippets/website/videoclip/add/"


def get(client, path="/"):
    return client.get(path, secure=False)


def home(client):
    return get(client).content.decode()


def section(page):
    """The video section of the home page, or "" when there is none."""
    found = re.search(r'<section class="section media-section" aria-labelledby="video-title">.*?</section>', page, re.S)
    return found.group(0) if found else ""


def video_audit():
    return AuditEvent.objects.filter(object_type="website.VideoClip", action__in=["create", "update"])


# --- what is refused when a video is saved ------------------------------------------------------------------------------

def test_a_video_needs_a_title_and_one_source(db):
    with pytest.raises(ValidationError) as caught:
        VideoClip().full_clean()
    assert "title" in caught.value.message_dict
    with pytest.raises(ValidationError) as caught:
        VideoClip(title="Nothing").full_clean()
    assert "Add a video file, or paste a YouTube or Vimeo link." in caught.value.message_dict["file"]


def test_a_file_and_a_link_together_are_refused(picture):
    clip = VideoClip(title="Both", file=upload("a.mp4", MP4), link=YOUTUBE, poster=picture("p"))
    with pytest.raises(ValidationError) as caught:
        clip.full_clean()
    assert "either a file or a link" in " ".join(caught.value.message_dict["link"])


@pytest.mark.parametrize("link", ["https://example.com/watch?v=dQw4w9WgXcQ", "https://www.youtube.com.evil.example/watch?v=dQw4w9WgXcQ",
                                  "https://vimeo.com.evil.example/76979871", "javascript:alert(1)", "https://www.youtube.com/watch?v=tooshort"])
def test_a_link_to_any_other_host_is_refused_with_a_plain_message(picture, link):
    with pytest.raises(ValidationError) as caught:
        VideoClip(title="Bad link", link=link, poster=picture("p")).full_clean()
    assert media_checks.EMBED_PROBLEM in caught.value.message_dict["link"]


def test_an_embedded_video_needs_a_poster_picture(db):
    with pytest.raises(ValidationError) as caught:
        VideoClip(title="No poster", link=YOUTUBE).full_clean()
    assert "Choose a poster picture" in " ".join(caught.value.message_dict["poster"])


def test_captions_belong_to_uploaded_files_only(picture):
    clip = VideoClip(title="Captions on a link", link=YOUTUBE, poster=picture("p"), captions=upload("c.vtt", VTT))
    with pytest.raises(ValidationError) as caught:
        clip.full_clean()
    assert "uploaded video only" in " ".join(caught.value.message_dict["captions"])


def test_a_good_link_is_saved_in_its_plain_form_and_a_file_needs_no_poster(picture):
    clip = VideoClip(title="Short link", link="https://youtu.be/dQw4w9WgXcQ?t=5", poster=picture("p"))
    clip.full_clean()
    assert clip.link == YOUTUBE
    VideoClip(title="File only", file=upload("a.mp4", MP4)).full_clean()  # a poster is recommended, not required, for a file


def test_a_wrong_type_with_the_right_extension_and_an_oversized_file_are_refused_on_the_model(settings):
    with pytest.raises(ValidationError) as caught:
        VideoClip(title="Fake", file=upload("fake.mp4", b"%PDF-1.4 not a video" + b"0" * 200)).full_clean()
    assert "not a real MP4" in " ".join(caught.value.message_dict["file"])
    settings.VIDEO_MAX_MB = 1
    with pytest.raises(ValidationError) as caught:
        VideoClip(title="Big", file=upload("big.mp4", MP4 + b"\0" * 1_500_000)).full_clean()
    assert "limit is 1 MB" in " ".join(caught.value.message_dict["file"])


# --- the home page slot: empty ---------------------------------------------------------------------------------------

def test_visitors_see_nothing_when_the_video_slot_is_empty(client, site, brand_row):
    page = home(client)
    assert section(page) == "" and "video-block" not in page and "Video: a video goes here" not in page


@pytest.mark.parametrize("who", ["website_editor", "super_admin"])
def test_editors_see_a_placeholder_that_says_what_belongs_there_and_how_to_fill_it(client, site, brand_row, make_user, who):
    client.force_login(make_user(f"{who}@test.example", who))
    note = section(home(client))
    assert "Video: a video goes here" in note and "MP4 or WebM" in note and "YouTube or Vimeo" in note and "1280 by 720 pixels" in note
    assert "#tab-video_and_gallery" in note and "tab Video and gallery" in note


@pytest.mark.parametrize("who", ["office_staff", "faculty", "student", "dean"])
def test_other_signed_in_people_see_nothing_in_the_empty_slot(client, site, brand_row, make_user, who):
    client.force_login(make_user(f"{who}@test.example", who))
    assert section(home(client)) == ""


# --- the home page slot: an uploaded file ----------------------------------------------------------------------------------

def test_an_uploaded_video_is_a_player_with_controls_a_poster_captions_and_no_autoplay(client, site, filled):
    block = section(home(client))
    assert 'class="video-frame__player" controls preload="none" playsinline' in block
    assert re.search(r'poster="/media/images/poster[^"]*\.webp"', block) and re.search(r'<source src="/media/website/videos/welcome[^"]*\.mp4" type="video/mp4">', block)
    assert re.search(r'<track kind="captions" src="/media/website/captions/welcome[^"]*\.vtt" srclang="en" label="English" default>', block)
    assert 'aria-label="Welcome to the department"' in block and "<figcaption" in block and "Download the video" in block
    assert "Watch the film" in block  # the heading the office chose
    player = re.search(r"<video[^>]*>", block).group(0)
    for word in ("autoplay", "loop", "muted"):
        assert not re.search(rf"\b{word}\b", player, re.I)
    assert "autoplay" not in block.lower()


def test_the_section_has_a_default_heading_and_sits_between_the_statement_and_the_portal(client, site, filled):
    filled.home_video_heading = ""
    filled.save()
    page = home(client)
    assert "The department on video" in section(page)
    assert page.index('aria-label="About the department"') < page.index('aria-labelledby="video-title"') < page.index('aria-labelledby="portal-title"')


def test_a_webm_file_is_sent_as_webm(client, site, brand_row, picture):
    brand_row.home_video = make_clip(picture, name="film.webm", data=WEBM, captions=False)
    brand_row.save()
    assert 'type="video/webm"' in section(home(client)) and "<track" not in section(home(client))


def test_only_editors_are_told_that_an_uploaded_video_has_no_captions(client, site, brand_row, picture, make_user):
    brand_row.home_video = make_clip(picture, captions=False)
    brand_row.save()
    assert "no captions" not in home(client)  # a visitor
    client.force_login(make_user("e@test.example", "website_editor"))
    note = home(client)
    assert 'class="media-note small" role="note"' in note and "this video has no captions" in note and ".vtt" in note


def test_an_editor_is_not_warned_when_there_are_captions(client, site, filled, make_user):
    client.force_login(make_user("e@test.example", "website_editor"))
    assert "no captions" not in home(client)


# --- the home page slot: a YouTube or Vimeo link ---------------------------------------------------------------------------

def test_an_embedded_video_is_a_poster_and_a_play_button_and_loads_nothing_from_the_video_company(client, site, brand_row, picture):
    brand_row.home_video = make_clip(picture, link=YOUTUBE, title="Open day")
    brand_row.save()
    page = home(client)
    block = section(page)
    assert 'data-video-embed data-provider="youtube" data-video-id="dQw4w9WgXcQ" data-video-title="Open day"' in block
    assert re.search(r'<img class="video-frame__poster" src="/media/images/poster[^"]*\.webp"[^>]* width="\d+" height="\d+" alt="" loading="lazy" decoding="async">', block)
    assert 'href="https://www.youtube.com/watch?v=dQw4w9WgXcQ" target="_blank" rel="noopener noreferrer" data-video-play aria-label="Play the video: Open day"' in block
    assert "Pressing play loads the video from YouTube" in block and "Nothing is loaded from YouTube before you press play" in block
    # nothing that could make the browser contact them: no frame, no player address, no script from them
    assert "<iframe" not in page.lower()
    assert "youtube-nocookie" not in page and "player.vimeo.com" not in page and "googlevideo" not in page
    assert not re.search(r'(src|srcset|data-src)="https?://[^"]*(youtube|vimeo)', page)
    assert not re.search(r'<script[^>]+src="https?://', page)
    assert "autoplay" not in page.lower()


def test_a_vimeo_video_keeps_its_privacy_hash_in_the_page_and_says_vimeo(client, site, brand_row, picture):
    brand_row.home_video = make_clip(picture, link=VIMEO, title="Seminar")
    brand_row.save()
    block = section(home(client))
    assert 'data-provider="vimeo" data-video-id="76979871" data-video-hash="abcdef1234"' in block
    assert "loads the video from Vimeo" in block and "<iframe" not in block


def test_a_missing_poster_file_falls_back_to_the_shipped_poster(client, site, brand_row, picture):
    clip = make_clip(picture, link=YOUTUBE)
    clip.poster.file.storage.delete(clip.poster.file.name)
    brand_row.home_video = clip
    brand_row.save()
    response = get(client)
    assert response.status_code == 200 and "website/img/video-poster.svg" in section(response.content.decode())


def test_a_deleted_poster_picture_falls_back_to_the_shipped_poster_too(client, site, brand_row, picture):
    clip = make_clip(picture, link=YOUTUBE)
    clip.poster.delete()  # the clip keeps its row and loses only the picture
    brand_row.home_video = clip
    brand_row.save()
    assert "website/img/video-poster.svg" in section(home(client))


# --- no video can be broken ------------------------------------------------------------------------------------------------

def test_a_deleted_video_file_counts_as_an_empty_slot(client, site, brand_row, picture, make_user):
    clip = make_clip(picture)
    brand_row.home_video = clip
    brand_row.save()
    assert "<video" in home(client)
    clip.file.storage.delete(clip.file.name)
    assert video_view(VideoClip.objects.get(pk=clip.pk)) is None
    response = get(client)
    assert response.status_code == 200 and section(response.content.decode()) == ""  # a visitor sees nothing
    client.force_login(make_user("e@test.example", "website_editor"))
    assert "Video: a video goes here" in section(home(client))  # an editor sees the placeholder, which also says to add the file again


def test_an_unreadable_file_counts_as_empty_and_does_not_raise(client, site, brand_row, picture, monkeypatch):
    brand_row.home_video = make_clip(picture)
    brand_row.save()

    def refuse(self, name):
        raise OSError("the disk is not there")

    monkeypatch.setattr(FileSystemStorage, "exists", refuse)
    response = get(client)
    assert response.status_code == 200 and "<video" not in response.content.decode()


def test_a_bad_link_that_got_into_the_table_anyway_shows_nothing_and_raises_nothing(client, site, brand_row, picture):
    clip = make_clip(picture, link=YOUTUBE)
    VideoClip.objects.filter(pk=clip.pk).update(link="https://evil.example/watch?v=dQw4w9WgXcQ")  # past the form, straight into the table
    brand_row.home_video = clip
    brand_row.save()
    response = get(client)
    page = response.content.decode()
    assert response.status_code == 200 and section(page) == "" and "evil.example" not in page and "<iframe" not in page


def test_a_deleted_video_row_empties_the_slot(client, site, brand_row, picture):
    clip = make_clip(picture)
    brand_row.home_video = clip
    brand_row.save()
    clip.delete()
    response = get(client)
    assert response.status_code == 200 and section(response.content.decode()) == ""


# --- the video block in a page body ------------------------------------------------------------------------------------------

def test_a_video_block_shows_the_video_on_any_page(client, site, picture):
    page = make_page(site, [video_block(make_clip(picture, title="Orientation"))])
    html = get(client, page.url).content.decode()
    assert 'class="block"' in html and "<video" in html and 'aria-label="Orientation"' in html and "autoplay" not in html.lower()


def test_an_embed_block_is_click_to_load_too(client, site, picture):
    page = make_page(site, [video_block(make_clip(picture, link=YOUTUBE, title="Embedded"))])
    html = get(client, page.url).content.decode()
    assert "data-video-embed" in html and "<iframe" not in html and "youtube-nocookie" not in html


def test_a_block_whose_video_was_deleted_renders_nothing_to_visitors_and_a_note_to_editors(client, site, picture, make_user):
    clip = make_clip(picture)
    page = make_page(site, [video_block(clip)])
    clip.delete()
    response = get(client, page.url)
    assert response.status_code == 200 and "video-block" not in response.content.decode() and "slot-placeholder" not in response.content.decode()
    client.force_login(make_user("e@test.example", "website_editor"))
    note = get(client, page.url).content.decode()
    assert "Video: a video goes here" in note and "/cms/snippets/website/videoclip/" in note and "Open Videos in the website editor" in note


# --- the content security policy and the shipped files -----------------------------------------------------------------------

def test_the_policy_on_a_public_page_frames_exactly_the_two_privacy_friendly_hosts(client, site, filled):
    policy = dict(part.strip().split(" ", 1) for part in get(client)["Content-Security-Policy"].split(";") if " " in part.strip())
    assert policy["frame-src"] == "https://www.youtube-nocookie.com https://player.vimeo.com"
    assert "'unsafe-eval'" not in policy["script-src"] and policy["media-src"] == "'self'" and policy["connect-src"] == "'self'"


def test_the_player_script_builds_the_frame_only_from_the_two_hosts_and_never_autoplays():
    from pathlib import Path

    from django.conf import settings

    script = (Path(settings.BASE_DIR) / "modules" / "website" / "static" / "website" / "media.js").read_text(encoding="utf-8")
    hosts = set(re.findall(r"https?://[A-Za-z0-9.-]+", script))
    assert hosts == {"https://www.youtube-nocookie.com", "https://player.vimeo.com"}
    assert "autoplay" not in script.lower() and not re.search(r"\bon(click|load|error)\s*=", script)


# --- who may add a video, and the audit row --------------------------------------------------------------------------------

def post_clip(client, picture, **fields):
    data = {"title": "From the editor", "link": "", "poster": picture("poster").pk}
    data.update(fields)
    return client.post(ADD, data)


def test_an_editor_adds_a_video_with_an_uploaded_file_and_the_audit_row_says_so(client, site, editor, picture):
    client.force_login(editor)
    saved = post_clip(client, picture, file=upload("welcome.mp4", MP4, "video/mp4"), captions=upload("welcome.vtt", VTT, "text/vtt"))
    assert saved.status_code == 302
    clip = VideoClip.objects.get(title="From the editor")
    assert clip.file.name.startswith("website/videos/welcome") and clip.captions.name.startswith("website/captions/welcome")
    row = video_audit().get()
    assert row.action == "create" and row.actor == editor and row.summary.startswith('Video "From the editor" created')
    assert row.changes["after"]["file"] == clip.file.name and row.changes["before"] == {}


def test_the_editor_form_refuses_each_bad_video_with_a_message_and_saves_nothing(client, site, editor, picture, settings):
    client.force_login(editor)
    settings.VIDEO_MAX_MB = 1
    cases = [
        ({"file": upload("fake.mp4", b"%PDF-1.4 not a video" + b"0" * 200)}, "not a real MP4"),
        ({"file": upload("big.mp4", MP4 + b"\0" * 1_500_000)}, "The limit is 1 MB"),
        ({"link": "https://example.com/watch?v=dQw4w9WgXcQ"}, "not a YouTube or Vimeo address"),
        ({"link": YOUTUBE, "poster": ""}, "Choose a poster picture"),
        ({}, "Add a video file, or paste a YouTube or Vimeo link"),
        ({"file": upload("a.mp4", MP4), "captions": upload("c.vtt", b"not captions")}, "WEBVTT"),
    ]
    for fields, message in cases:
        refused = post_clip(client, picture, **fields)
        assert refused.status_code == 200 and message in refused.content.decode(), message
    assert not VideoClip.objects.exists() and not video_audit().exists()


def test_changing_a_video_writes_an_update_row_with_before_and_after_and_saving_unchanged_writes_none(site, picture):
    clip = make_clip(picture, title="First title")
    assert video_audit().count() == 1
    clip.title = "Second title"
    clip.save()
    update = video_audit().latest("id")
    assert update.action == "update" and update.changes["before"] == {"title": "First title"} and update.changes["after"] == {"title": "Second title"}
    clip.save()
    assert video_audit().count() == 2


@pytest.mark.parametrize("held", [("office_staff",), ("faculty",), ("student",), ("dean",)])
def test_other_roles_cannot_open_or_add_a_video(client, site, make_user, picture, held):
    client.force_login(make_user("other@test.example", *held))
    assert client.get(ADD).status_code == 403
    assert post_clip(client, picture, file=upload("a.mp4", MP4, "video/mp4")).status_code == 403
    assert not VideoClip.objects.exists()


def test_a_visitor_who_is_not_signed_in_is_sent_to_the_sign_in_page(client, site, picture):
    assert client.get(ADD).status_code == 302 and "/accounts/login" in client.get(ADD)["Location"]
    assert post_clip(client, picture, file=upload("a.mp4", MP4, "video/mp4")).status_code == 302 and not VideoClip.objects.exists()


def test_a_super_admin_may_add_a_video(client, site, make_user, picture):
    from modules.website import editors

    person = make_user("admin@test.example", "super_admin")
    editors.sync_user(person.pk)
    client.force_login(person)
    assert post_clip(client, picture, file=upload("a.mp4", MP4, "video/mp4")).status_code == 302 and VideoClip.objects.count() == 1


def test_the_editor_group_may_add_change_and_view_videos_but_not_delete_them(editor):
    from modules.website import editors

    names = {p.codename for p in editors.ensure_group().permissions.all()}
    assert {"add_videoclip", "change_videoclip", "view_videoclip"} <= names and "delete_videoclip" not in names


def test_the_editor_is_warned_after_saving_an_uploaded_video_without_captions(client, site, editor, picture):
    client.force_login(editor)
    saved = post_clip(client, picture, file=upload("a.mp4", MP4, "video/mp4"))
    page = client.get(saved["Location"]).content.decode()
    assert "This uploaded video has no captions" in page and "created" in page
