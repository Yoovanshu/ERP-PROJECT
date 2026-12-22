"""`core.media.serve`: the media folder served with byte ranges, which Safari needs before it will play an uploaded video."""
import pytest
from django.test import RequestFactory

from core import media

DATA = bytes(range(256)) * 40  # 10,240 bytes, every value distinct enough to see which part came back


@pytest.fixture
def root(tmp_path):
    (tmp_path / "videos").mkdir()
    (tmp_path / "videos" / "clip.mp4").write_bytes(DATA)
    (tmp_path / "note.txt").write_text("hello", encoding="utf-8")
    return tmp_path


def ask(root, path, range_header=None):
    extra = {"HTTP_RANGE": range_header} if range_header else {}
    return media.serve(RequestFactory().get("/media/" + path, **extra), path, document_root=root)


def body(response):
    return b"".join(response.streaming_content) if response.streaming else response.content


def test_a_plain_request_gets_the_whole_file_and_is_told_that_ranges_work(root):
    response = ask(root, "videos/clip.mp4")
    assert response.status_code == 200 and response["Accept-Ranges"] == "bytes" and body(response) == DATA


@pytest.mark.parametrize("header, first, last", [("bytes=0-1", 0, 1), ("bytes=100-199", 100, 199), ("bytes=10000-", 10000, 10239), ("bytes=-500", 9740, 10239),
                                                 ("bytes=10200-99999", 10200, 10239), ("bytes=0-", 0, 10239)])
def test_a_range_gets_exactly_that_part_with_the_headers_a_browser_needs(root, header, first, last):
    response = ask(root, "videos/clip.mp4", header)
    assert response.status_code == 206 and body(response) == DATA[first:last + 1]
    assert response["Content-Range"] == f"bytes {first}-{last}/{len(DATA)}" and response["Content-Length"] == str(last - first + 1)
    assert response["Accept-Ranges"] == "bytes" and response["Content-Type"] == "video/mp4"


@pytest.mark.parametrize("header", ["bytes=10240-", "bytes=99999-100000", "bytes=-0", "bytes=200-100"])
def test_a_range_outside_the_file_is_refused_with_416_and_the_size(root, header):
    response = ask(root, "videos/clip.mp4", header)
    assert response.status_code == 416 and response["Content-Range"] == f"bytes */{len(DATA)}"


@pytest.mark.parametrize("header", ["bytes=0-1,5-9", "items=0-5", "bytes=abc-def", "bytes=-", "garbage"])
def test_a_range_the_server_does_not_handle_gets_the_whole_file(root, header):
    response = ask(root, "videos/clip.mp4", header)
    assert response.status_code == 200 and body(response) == DATA


def test_a_path_that_leaves_the_media_folder_or_is_missing_is_not_served(root):
    with pytest.raises(Exception) as caught:
        ask(root, "../outside.txt", "bytes=0-1")
    assert caught.type.__name__ in ("SuspiciousFileOperation", "Http404")
    with pytest.raises(Exception) as caught:
        ask(root, "videos/nothing.mp4", "bytes=0-1")
    assert caught.type.__name__ == "Http404"


def test_a_range_on_a_small_text_file_works_too(root):
    response = ask(root, "note.txt", "bytes=1-3")
    assert response.status_code == 206 and body(response) == b"ell" and response["Content-Type"].startswith("text/plain")


def test_the_range_view_is_the_one_the_site_uses_for_media_where_no_web_server_is_in_front(settings):
    from pathlib import Path

    urls = (Path(settings.BASE_DIR) / "config" / "urls.py").read_text(encoding="utf-8")
    assert "from core.media import serve as serve_media" in urls and "django.views.static" not in urls


# --- Website documents are never served from /media/ -------------------------

@pytest.fixture
def media_urls(settings):
    """The site's real address list with `/media/` switched on, as in the local apps (no Caddy in front). Put back afterwards."""
    import importlib

    from django.urls import clear_url_caches

    import config.urls

    settings.SERVE_MEDIA = True
    importlib.reload(config.urls)
    clear_url_caches()
    yield
    settings.SERVE_MEDIA = False
    importlib.reload(config.urls)
    clear_url_caches()


def root_collection():
    from wagtail.models import Collection

    return Collection.get_first_root_node() or Collection.add_root(name="Root")  # the tests skip migrations, which would have made it


def make_document(title, collection, filename="council-minutes.pdf", content=b"%PDF-1.4 minutes of the council"):
    from django.core.files.base import ContentFile
    from wagtail.documents.models import Document

    document = Document(title=title, collection=collection)
    document.file.save(filename, ContentFile(content), save=True)
    return document


@pytest.mark.django_db
def test_a_document_in_a_private_collection_is_refused_at_its_stored_path_and_still_checked_at_wagtails_address(client, media_urls):
    from wagtail.models import CollectionViewRestriction

    private = root_collection().add_child(name="Office only")
    CollectionViewRestriction.objects.create(collection=private, restriction_type=CollectionViewRestriction.LOGIN)
    secret = make_document("Council minutes", private)
    stored = "/media/" + secret.file.name  # /media/documents/council-minutes.pdf
    assert stored.startswith("/media/documents/")
    assert client.get(stored).status_code == 404
    assert client.get(stored, HTTP_RANGE="bytes=0-4").status_code == 404
    for tricky in ("/media/./documents/x", "/media/a/../documents/" + secret.filename, "/media/Documents/" + secret.filename, "/media/documents"):
        assert client.get(tricky).status_code == 404, tricky
    sent = client.get(secret.url)  # Wagtail's own door still asks for a sign-in
    assert sent.status_code in (302, 403) and b"minutes" not in b"".join(sent.streaming_content if sent.streaming else [sent.content])


@pytest.mark.django_db
def test_a_public_document_is_still_served_at_wagtails_address_and_other_media_still_comes_from_media(client, media_urls, settings):
    public = make_document("Open prospectus", root_collection(), "prospectus.pdf", b"%PDF-1.4 open prospectus")
    assert client.get("/media/" + public.file.name).status_code == 404  # the stored path is closed for every document, public ones included
    opened = client.get(public.url)
    assert opened.status_code == 200 and b"open prospectus" in b"".join(opened.streaming_content)
    (settings.MEDIA_ROOT / "faculty").mkdir(parents=True, exist_ok=True)
    (settings.MEDIA_ROOT / "faculty" / "photo.txt").write_text("a public picture", encoding="utf-8")
    other = client.get("/media/faculty/photo.txt")
    assert other.status_code == 200 and b"a public picture" in b"".join(other.streaming_content)


@pytest.mark.parametrize("path", ["documents/x.pdf", "documents", "./documents/x.pdf", "a/../documents/x.pdf", "DOCUMENTS/x.pdf", "Documents/sub/x.pdf",
                                  "documents\\x.pdf", "/documents/x.pdf"])
def test_the_closed_folder_check_reads_the_path_the_way_the_disk_would(path):
    assert media.is_closed_folder(path)


@pytest.mark.parametrize("path", ["faculty/documents/x.pdf", "original_images/a.jpg", "website/videos/clip.mp4", "documents-old/x.pdf", "note.txt"])
def test_the_closed_folder_check_leaves_every_other_media_folder_alone(path):
    assert not media.is_closed_folder(path)


def test_the_stored_documents_folder_is_not_served_even_when_the_file_is_there(root):
    (root / "documents").mkdir()
    (root / "documents" / "minutes.pdf").write_bytes(b"%PDF-1.4 secret")
    with pytest.raises(Exception) as caught:
        ask(root, "documents/minutes.pdf")
    assert caught.type.__name__ == "Http404"
    assert ask(root, "note.txt").status_code == 200  # the rest of the folder is served as before
