"""A large upload that a page refuses early is still read to its end, so the proxy does not turn the refusal into a 502.

Gunicorn discards at most 64 KiB of a body the application did not read and then closes the connection, so Caddy, still sending, answers
"502 Bad Gateway". `UnreadBodyMiddleware` (core/middleware.py) reads and throws away the rest before the answer is returned. These tests count
what is read from the request's input stream: the point of the fix is that the whole body is taken, in small pieces, and that nothing else changes."""
import logging
import re
from pathlib import Path

import pytest
from django.http import HttpResponse
from django.test import Client, RequestFactory

from core import middleware as mw
from core.middleware import UNREAD_BODY_CHUNK, UNREAD_BODY_MAX, UNREAD_BODY_MIN, UnreadBodyMiddleware, discard_unread_body

ROOT = Path(__file__).resolve().parents[2]
BOUNDARY = "t020boundary"
MULTIPART = f"multipart/form-data; boundary={BOUNDARY}"


class CountingInput:
    """A request's `wsgi.input` that counts what is read from it, how many reads there were and the biggest single read."""

    def __init__(self, body, fail_after=None):
        self.body = body
        self.position = 0
        self.reads = 0
        self.biggest_read = 0
        self.fail_after = fail_after  # raise OSError once this many bytes have been handed out

    @property
    def consumed(self):
        return self.position

    def read(self, size=-1):
        if self.fail_after is not None and self.position >= self.fail_after:
            raise OSError("the visitor went away")
        if size is None or size < 0:
            size = len(self.body) - self.position
        if self.fail_after is not None:
            size = min(size, self.fail_after - self.position)
        data = self.body[self.position:self.position + size]
        self.position += len(data)
        self.reads += 1
        self.biggest_read = max(self.biggest_read, len(data))
        return data

    def readline(self, size=-1):
        return self.read(size if size and size > 0 else 8192)


def multipart_body(size):
    """A multipart form with one file part of about `size` bytes, the shape of a video upload."""
    head = f'--{BOUNDARY}\r\nContent-Disposition: form-data; name="file"; filename="clip.webm"\r\nContent-Type: video/webm\r\n\r\n'.encode()
    return head + b"\0" * size + f"\r\n--{BOUNDARY}--\r\n".encode()


def send(client, method, path, body, **extra):
    """Send `body` to `path` through the whole middleware stack, with a counting input stream. Returns (response, stream)."""
    stream = extra.pop("stream", None) or CountingInput(body)
    response = client.generic(method, path, data=body, content_type=MULTIPART, **{"wsgi.input": stream}, **extra)
    return response, stream


# --- the three early refusals of the task: no session, no CSRF cookie, and a body that is too large for Django -------------------------

@pytest.mark.parametrize("size", [1_000_000, 4_000_000])
def test_an_editor_whose_session_ended_gets_the_sign_in_redirect_and_the_whole_body_is_read(client, db, size):
    body = multipart_body(size)
    response, stream = send(client, "POST", "/cms/snippets/website/videoclip/add/", body)
    assert response.status_code == 302 and response["Location"].startswith("/accounts/login/?next=/cms/")
    assert stream.consumed == len(body)


def test_a_failed_security_token_gets_its_403_and_the_whole_body_is_read(db):
    body = multipart_body(2_000_000)
    response, stream = send(Client(enforce_csrf_checks=True), "POST", "/accounts/login/", body)
    assert response.status_code == 403
    assert stream.consumed == len(body)


def test_a_form_body_too_large_for_django_is_refused_and_still_read_to_its_end(db, settings):
    settings.DATA_UPLOAD_MAX_MEMORY_SIZE = 100_000
    body = b"a=" + b"x" * 1_000_000
    stream = CountingInput(body)
    response = Client().generic("POST", "/accounts/login/", data=body, content_type="application/x-www-form-urlencoded", **{"wsgi.input": stream})
    assert response.status_code == 400
    assert stream.consumed == len(body)


@pytest.mark.parametrize("method", ["PUT", "PATCH"])
def test_put_and_patch_are_treated_like_post(client, db, method):
    body = multipart_body(300_000)
    response, stream = send(client, method, "/cms/", body)
    assert response.status_code == 302
    assert stream.consumed == len(body)


def send_chunked(client, body, terminated=True, **extra):
    """A body sent in pieces: no Content-Length, `Transfer-Encoding: chunked`, and (under Gunicorn and Waitress) an input that ends by itself."""
    stream = CountingInput(body)
    environ = {"wsgi.input": stream, "HTTP_TRANSFER_ENCODING": "chunked", **extra}
    if terminated:
        environ["wsgi.input_terminated"] = True
    response = client.generic("POST", "/cms/snippets/website/videoclip/add/", data=b"", content_type=MULTIPART, **environ)
    return response, stream


def test_a_body_sent_in_pieces_is_read_to_its_end_too(client, db):
    body = multipart_body(1_500_000)
    response, stream = send_chunked(client, body)
    assert response.status_code == 302
    assert stream.consumed == len(body)
    assert stream.biggest_read <= UNREAD_BODY_CHUNK


def test_a_body_sent_in_pieces_is_left_alone_when_the_server_does_not_end_its_input(client, db):
    """The development server (wsgiref) leaves `wsgi.input` open at the end of the body: reading until it is empty would wait for ever."""
    body = multipart_body(1_500_000)
    response, stream = send_chunked(client, body, terminated=False)
    assert response.status_code == 302
    assert stream.reads == 0


def test_a_post_without_any_body_costs_one_empty_read_at_most(client, db):
    stream = CountingInput(b"")
    response = client.generic("POST", "/cms/", data=b"", **{"wsgi.input": stream, "wsgi.input_terminated": True})
    assert response.status_code == 302
    assert stream.consumed == 0 and stream.reads <= 1


def test_the_body_is_taken_in_small_pieces_never_all_at_once(client, db):
    body = multipart_body(3_000_000)
    _, stream = send(client, "POST", "/cms/", body)
    assert stream.biggest_read <= UNREAD_BODY_CHUNK
    assert stream.reads >= len(body) // UNREAD_BODY_CHUNK


# --- what must not change --------------------------------------------------------------------------------------------------------------

def test_a_small_refused_request_is_left_alone(client, db):
    body = multipart_body(1_000)
    response, stream = send(client, "POST", "/cms/", body)
    assert response.status_code == 302
    assert stream.reads == 0, "Gunicorn discards a small body itself; the application reads nothing"


def test_a_body_of_exactly_64_kib_is_left_alone_and_one_byte_more_is_read(client, db):
    exact = b"x" * UNREAD_BODY_MIN
    _, stream = send(client, "POST", "/cms/", exact)
    assert stream.reads == 0
    over = b"x" * (UNREAD_BODY_MIN + 1)
    _, stream = send(client, "POST", "/cms/", over)
    assert stream.consumed == len(over)


@pytest.mark.parametrize("method", ["GET", "HEAD", "DELETE", "OPTIONS"])
def test_a_method_that_does_not_carry_a_form_is_never_read(client, db, method):
    body = multipart_body(300_000)
    _, stream = send(client, method, "/cms/", body)
    assert stream.reads == 0


def test_a_body_the_page_read_in_full_is_not_read_again():
    """A successful upload: the view reads everything, so the middleware finds nothing left and asks the stream for nothing."""
    body = multipart_body(500_000)
    stream = CountingInput(body)
    seen = {}

    def view(request):
        seen["post_files"] = list(request.FILES)
        seen["after_view"] = stream.consumed
        return HttpResponse("saved", status=201)

    request = RequestFactory().generic("POST", "/upload/", data=body, content_type=MULTIPART, **{"wsgi.input": stream})
    response = UnreadBodyMiddleware(view)(request)
    assert response.status_code == 201 and response.content == b"saved"
    assert seen["post_files"] == ["file"]
    assert seen["after_view"] == len(body)
    assert stream.consumed == len(body), "nothing was read after the view had finished"
    reads_after_view = stream.reads
    UnreadBodyMiddleware(lambda r: HttpResponse("again"))(request)
    assert stream.reads == reads_after_view


def test_the_answer_is_returned_unchanged_whatever_the_status():
    body = multipart_body(200_000)
    for status in (200, 204, 302, 400, 403, 404, 500):
        request = RequestFactory().generic("POST", "/x/", data=body, content_type=MULTIPART, **{"wsgi.input": CountingInput(body)})
        marker = HttpResponse("answer", status=status)
        marker["X-Test"] = "kept"
        assert UnreadBodyMiddleware(lambda r: marker)(request) is marker


@pytest.mark.parametrize("value", [None, "", "abc", "-5", "0"])
def test_a_request_without_a_content_length_or_with_a_bad_one_is_left_alone(value):
    stream = CountingInput(b"x" * 200_000)
    request = RequestFactory().post("/x/", **{"wsgi.input": stream})
    request.META.pop("CONTENT_LENGTH", None)
    if value is not None:
        request.META["CONTENT_LENGTH"] = value
    assert UnreadBodyMiddleware(lambda r: HttpResponse("ok"))(request).status_code == 200
    assert stream.reads == 0


# --- stopping: errors, the size limit, the time limit, the socket ---------------------------------------------------------------------------

def test_a_read_that_fails_does_not_raise_and_the_answer_is_still_returned(client, db, caplog):
    body = multipart_body(1_000_000)
    stream = CountingInput(body, fail_after=300_000)
    with caplog.at_level(logging.WARNING, logger="fcb.request"):
        response, _ = send(client, "POST", "/cms/", body, stream=stream)
    assert response.status_code == 302
    assert stream.consumed == 300_000
    assert any("a read failed" in record.getMessage() and "UnreadablePostError" in record.getMessage() for record in caplog.records)


def test_the_discarding_stops_at_the_size_limit_and_says_so(caplog):
    body = multipart_body(1_000_000)
    stream = CountingInput(body)
    request = RequestFactory().generic("POST", "/x/", data=body, content_type=MULTIPART, **{"wsgi.input": stream})
    with caplog.at_level(logging.WARNING, logger="fcb.request"):
        thrown = discard_unread_body(request, max_bytes=250_000)
    assert thrown == 250_000
    assert 250_000 <= stream.consumed <= 250_001, "the limit, plus the one byte that shows the body goes on"
    assert any("size limit" in record.getMessage() for record in caplog.records)


def test_a_body_that_ends_exactly_at_the_limit_is_not_reported_as_cut_short(caplog):
    body = b"x" * 200_000
    stream = CountingInput(body)
    request = RequestFactory().generic("POST", "/x/", data=body, content_type=MULTIPART, **{"wsgi.input": stream})
    with caplog.at_level(logging.WARNING, logger="fcb.request"):
        assert discard_unread_body(request, max_bytes=200_000) == 200_000
    assert not [record for record in caplog.records if record.name == "fcb.request"]


def test_the_discarding_stops_at_the_time_limit_and_says_so(caplog):
    body = multipart_body(500_000)
    stream = CountingInput(body)
    request = RequestFactory().generic("POST", "/x/", data=body, content_type=MULTIPART, **{"wsgi.input": stream})
    with caplog.at_level(logging.WARNING, logger="fcb.request"):
        assert discard_unread_body(request, max_seconds=0) == 0
    assert stream.reads == 0
    assert any("time limit" in record.getMessage() for record in caplog.records)


def test_a_clock_that_runs_out_between_two_reads_stops_the_discarding(monkeypatch):
    body = multipart_body(1_000_000)
    stream = CountingInput(body)
    request = RequestFactory().generic("POST", "/x/", data=body, content_type=MULTIPART, **{"wsgi.input": stream})
    ticks = iter([0.0, 0.0, 1.0, 100.0, 100.0])
    monkeypatch.setattr(mw.time, "monotonic", lambda: next(ticks))
    assert discard_unread_body(request, max_seconds=30) == 2 * UNREAD_BODY_CHUNK


class FakeSocket:
    """What Gunicorn puts in the environ as `gunicorn.socket`: only the timeout calls matter here."""

    def __init__(self, timeout=None):
        self.timeout = timeout
        self.calls = []

    def gettimeout(self):
        return self.timeout

    def settimeout(self, value):
        self.calls.append(value)
        self.timeout = value


def test_under_gunicorn_a_silent_visitor_only_holds_the_thread_for_the_idle_limit_and_the_socket_is_put_back():
    body = multipart_body(400_000)
    sock = FakeSocket(timeout=None)
    request = RequestFactory().generic("POST", "/x/", data=body, content_type=MULTIPART, **{"wsgi.input": CountingInput(body), "gunicorn.socket": sock})
    assert discard_unread_body(request, idle_seconds=7) == len(body)
    assert sock.calls == [7, None], "the idle limit while reading, then what the socket had before"


def test_the_socket_is_put_back_even_when_the_read_fails():
    body = multipart_body(400_000)
    sock = FakeSocket(timeout=12.5)
    request = RequestFactory().generic("POST", "/x/", data=body, content_type=MULTIPART,
                                       **{"wsgi.input": CountingInput(body, fail_after=100_000), "gunicorn.socket": sock})
    assert discard_unread_body(request) == 100_000
    assert sock.timeout == 12.5


def test_a_socket_that_cannot_be_put_back_does_not_raise():
    class BrokenSocket(FakeSocket):
        def settimeout(self, value):
            if self.calls:
                raise OSError("closed")
            super().settimeout(value)

    body = multipart_body(200_000)
    request = RequestFactory().generic("POST", "/x/", data=body, content_type=MULTIPART, **{"wsgi.input": CountingInput(body), "gunicorn.socket": BrokenSocket()})
    assert discard_unread_body(request) == len(body)


# --- where the stack uses it -----------------------------------------------------------------------------------------------------------------

def test_the_middleware_sits_before_everything_that_can_refuse_a_request(settings):
    order = list(settings.MIDDLEWARE)
    mine = order.index("core.middleware.UnreadBodyMiddleware")
    assert mine == order.index("core.middleware.RequestIdMiddleware") + 1, "right behind the request id, so its log lines carry it"
    for refuses in (
        "django.contrib.sessions.middleware.SessionMiddleware",
        "django.middleware.csrf.CsrfViewMiddleware",
        "django.contrib.auth.middleware.AuthenticationMiddleware",
        "core.middleware.TwoStepMiddleware",
        "core.middleware.SessionTimeoutMiddleware",
        "core.security.AdminAreaMiddleware",
        "wagtail.contrib.redirects.middleware.RedirectMiddleware",
    ):
        assert mine < order.index(refuses), f"it must wrap {refuses}"


def test_the_size_limit_is_not_below_the_biggest_body_caddy_lets_through():
    text = (ROOT / "docker" / "Caddyfile").read_text(encoding="utf-8")
    limits = [int(number) * 1_000_000 for number in re.findall(r"max_size (\d+)MB", text)]
    assert limits, "no request_body limit found in docker/Caddyfile"
    assert UNREAD_BODY_MAX >= max(limits), "raise UNREAD_BODY_MAX in core/middleware.py together with the limit in docker/Caddyfile"
