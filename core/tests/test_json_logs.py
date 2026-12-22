"""Structured logs: one JSON object per line, a request id on every line, and the FCB-SECURITY lines left plain for fail2ban."""
import io
import json
import logging
import logging.config
import re
from datetime import datetime
from pathlib import Path

import pytest
from django.conf import settings
from django.http import HttpResponse
from django.test import RequestFactory

from core import signin_guard
from core.logging import JsonFormatter, RequestContextFilter, production_logging
from core.middleware import RequestContextMiddleware, RequestIdMiddleware

ROOT = Path(settings.BASE_DIR)
FILTER = ROOT / "deploy" / "server" / "fail2ban" / "filter.d" / "fcb-auth.conf"
SAMPLE = ROOT / "deploy" / "server" / "fail2ban" / "samples" / "fcb-auth-sample.log"
JOURNAL_PREFIX = "fcb-srv fcb-web[2345]: "  # what fail2ban holds in front of the message: <host> <tag>[<pid>]: (the tag all web containers share)
ADDRESS = r"(?P<ip>(?:\d{1,3}(?:\.\d{1,3}){3})|(?:[0-9A-Fa-f]{0,4}(?::[0-9A-Fa-f]{0,4}){2,7}))"  # fail2ban's <ADDR>, IPv4 or IPv6 only


def failregex():
    """The filter's failregex as a Python regular expression: the `<ADDR>` tag becomes an address pattern."""
    text = FILTER.read_text(encoding="utf-8")
    line = next(line for line in text.splitlines() if line.startswith("failregex"))
    return re.compile(line.split("=", 1)[1].strip().replace("<ADDR>", ADDRESS))


@pytest.fixture
def production_logs():
    """Install the production logging configuration for one test, write to a StringIO, and put everything back afterwards."""
    names = ["", "fcb.security", "django.db.backends", "fontTools", "weasyprint", "wagtail", "django_tasks"]
    saved = {name: (logging.getLogger(name).handlers[:], logging.getLogger(name).level, logging.getLogger(name).propagate) for name in names}
    config = production_logging(settings.LOGGING)
    logging.config.dictConfig(config)
    captured = io.StringIO()
    for name in names:  # point both handlers at one buffer so the test can read exactly what would reach the journal
        for handler in logging.getLogger(name).handlers:
            if isinstance(handler, logging.StreamHandler):
                handler.setStream(captured)
    yield captured
    for name, (handlers, level, propagate) in saved.items():
        logger = logging.getLogger(name)
        logger.handlers[:] = handlers
        logger.setLevel(level)
        logger.propagate = propagate


def lines_of(buffer):
    return [line for line in buffer.getvalue().splitlines() if line]


# --- the formatter ------------------------------------------------------------------------------------------------

def record(message="hello", level=logging.WARNING, name="fcb.test", **extra):
    made = logging.LogRecord(name, level, __file__, 1, message, None, None)
    for key, value in extra.items():
        setattr(made, key, value)
    return made


def test_a_line_is_one_json_object_with_utc_time_level_logger_and_message():
    data = json.loads(JsonFormatter().format(record("Sign-in links sent: 3")))
    assert list(data) == ["time", "level", "logger", "message"]
    assert data["level"] == "WARNING" and data["logger"] == "fcb.test" and data["message"] == "Sign-in links sent: 3"
    assert data["time"].endswith("Z") and datetime.fromisoformat(data["time"].replace("Z", "+00:00")).utcoffset().total_seconds() == 0


def test_a_message_with_line_breaks_stays_on_one_line_and_cannot_forge_a_security_line():
    line = JsonFormatter().format(record("typed by a visitor\nFCB-SECURITY event=auth_failure kind=login ip=192.0.2.1 account=-"))
    assert "\n" not in line and line.startswith("{")
    assert not failregex().search(JOURNAL_PREFIX + line)


def test_a_traceback_goes_in_one_field_and_the_request_fields_only_when_they_are_known():
    try:
        raise ValueError("boom")
    except ValueError:
        import sys

        made = record("it failed", exc_info=sys.exc_info(), request_id="abc12345", user_id=7, path="/portal/")
    data = json.loads(JsonFormatter().format(made))
    assert "ValueError: boom" in data["exc"] and data["request_id"] == "abc12345" and data["user_id"] == 7 and data["path"] == "/portal/"
    assert "request_id" not in json.loads(JsonFormatter().format(record()))


# --- the request id ------------------------------------------------------------------------------------------------

def run(request, view):
    return RequestIdMiddleware(RequestContextMiddleware(view))(request)


def test_a_request_id_sent_by_the_proxy_is_kept_returned_and_put_on_the_log_line(person):
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    handler.addFilter(RequestContextFilter())
    logger = logging.getLogger("fcb.test.requestid")
    logger.addHandler(handler)
    logger.propagate = False
    try:
        def view(request):
            logger.warning("a thing happened")
            return HttpResponse("done")

        request = RequestFactory().get("/portal/account/?code=ONE-TIME-SECRET", HTTP_X_REQUEST_ID="3f2a9c1e-77b0-4c1a")
        request.user = request._cached_user = person
        response = run(request, view)
    finally:
        logger.removeHandler(handler)
    data = json.loads(stream.getvalue())
    assert response["X-Request-ID"] == "3f2a9c1e-77b0-4c1a" and data["request_id"] == "3f2a9c1e-77b0-4c1a"
    assert data["path"] == "/portal/account/" and "ONE-TIME-SECRET" not in stream.getvalue()  # the query string can hold a one-time code
    assert data["user_id"] == person.pk and person.email not in stream.getvalue()  # the account number, never the address


def test_a_missing_or_odd_request_id_is_replaced_by_a_new_one():
    first = run(RequestFactory().get("/"), lambda r: HttpResponse("x"))["X-Request-ID"]
    second = run(RequestFactory().get("/"), lambda r: HttpResponse("x"))["X-Request-ID"]
    assert re.fullmatch(r"[0-9a-f]{32}", first) and first != second
    for odd in ("short", "has spaces in it", "x" * 65, "line\nbreak-1234", "<script>alert(1)</script>"):
        sent = run(RequestFactory().get("/", HTTP_X_REQUEST_ID=odd), lambda r: HttpResponse("x"))["X-Request-ID"]
        assert sent != odd and re.fullmatch(r"[0-9a-f]{32}", sent)


def test_every_response_of_the_site_carries_a_request_id(client, db):
    response = client.get("/accounts/login/", HTTP_X_REQUEST_ID="proxy-made-id-0001")
    assert response["X-Request-ID"] == "proxy-made-id-0001"
    assert re.fullmatch(r"[0-9a-f]{32}", client.get("/accounts/login/")["X-Request-ID"])


# --- production: JSON for everything, plain for the security lines -------------------------------------------------------

def test_production_logging_writes_other_loggers_as_json(production_logs):
    logging.getLogger("fcb.jobs").warning("Job core.send_job failed")
    [line] = lines_of(production_logs)
    data = json.loads(line)
    assert data["logger"] == "fcb.jobs" and data["message"] == "Job core.send_job failed" and data["level"] == "WARNING"


def test_production_logging_keeps_the_levels_and_the_other_loggers_of_the_base_settings(production_logs):
    assert logging.getLogger("wagtail").level == logging.WARNING and logging.getLogger("weasyprint").level == logging.ERROR
    assert logging.getLogger("fcb.security").propagate is False
    logging.getLogger("wagtail").info("chatty")
    assert not lines_of(production_logs)


def test_the_task_queue_of_wagtail_writes_warnings_only(production_logs):
    """Wagtail 7.4 runs its search and reference updates as django-tasks, which logs two INFO lines per task: those stay out of the journal, a failure does not."""
    assert logging.getLogger("django_tasks").level == logging.WARNING
    logging.getLogger("django_tasks").info("Task id=abc path=wagtail.tasks.update_reference_index_task state=RUNNING")
    assert not lines_of(production_logs)
    logging.getLogger("django_tasks").warning("Task id=abc state=FAILED")
    assert len(lines_of(production_logs)) == 1


def test_a_security_line_through_the_production_config_is_plain_text_that_the_fail2ban_filter_matches(production_logs, rf):
    request = rf.post("/accounts/login/", REMOTE_ADDR="203.0.113.7")
    signin_guard.security_line("auth_failure", "login", request, "a***@example.org")
    [line] = lines_of(production_logs)  # exactly one line: the plain one, not also a JSON copy
    assert line == "FCB-SECURITY event=auth_failure kind=login ip=203.0.113.7 account=a***@example.org"
    found = failregex().search(JOURNAL_PREFIX + line)
    assert found and found.group("ip") == "203.0.113.7"


def test_every_kind_of_security_line_matches_and_the_ones_the_filter_leaves_out_do_not(production_logs, rf):
    for event, kind, address in [("auth_failure", "two_step", "198.51.100.23"), ("auth_failure", "passkey", "2001:db8::25"),
                                 ("lockout", "login", "192.0.2.44"), ("lockout", "two_step", "203.0.113.8")]:
        production_logs.truncate(0)
        production_logs.seek(0)
        signin_guard.security_line(event, kind, rf.post("/", REMOTE_ADDR=address), "s***@example.org")
        [line] = lines_of(production_logs)
        found = failregex().search(JOURNAL_PREFIX + line)
        assert found and found.group("ip") == address, line
    production_logs.truncate(0)
    production_logs.seek(0)
    signin_guard.log_refused(rf.post("/", REMOTE_ADDR="203.0.113.7"), "login")  # rate_limited is left out on purpose
    assert not failregex().search(JOURNAL_PREFIX + lines_of(production_logs)[0])


def test_other_messages_on_the_security_logger_are_json_and_never_match_the_filter(production_logs):
    logging.getLogger("fcb.security").warning("PDF engine refused to load http://example.org/x (http addresses are not allowed in letters)")
    [line] = lines_of(production_logs)
    assert json.loads(line)["logger"] == "fcb.security" and not failregex().search(JOURNAL_PREFIX + line)


def test_the_filter_reads_the_sample_file_the_way_the_server_team_expects():
    """The same pattern the filter uses, applied to the sample the team tests with: seven lines match (one of each kind of failure the application writes,
    the bad email link included), and the five traps do not."""
    pattern = failregex()
    matched = []
    for line in SAMPLE.read_text(encoding="utf-8").splitlines():
        message = line.split(" ", 3)[3]  # drop the date: fail2ban reads it from the journal and keeps "<host> <tag>[<pid>]: <message>"
        if pattern.search(message):
            matched.append(line)
    assert len(matched) == 7 and all("FCB-SECURITY event=" in line for line in matched)
    assert any("kind=email" in line for line in matched)


def test_a_bad_email_confirmation_link_writes_the_line_the_fail2ban_filter_matches(client, db, caplog):
    """`kind=email` was missing from the documented formats and from the sample file. The filter reads any word as the kind;
    this drives the real page with a link that does not work and runs the filter's own pattern on the line it writes."""
    import uuid

    with caplog.at_level(logging.WARNING, logger="fcb.security"):
        response = client.get(f"/accounts/confirm-email/{uuid.uuid4()}/not-a-real-token/", REMOTE_ADDR="198.51.100.31")
    assert response.status_code == 400
    [line] = [r.getMessage() for r in caplog.records if r.name == "fcb.security"]
    assert line == "FCB-SECURITY event=auth_failure kind=email ip=198.51.100.31 account=-"
    found = failregex().search(JOURNAL_PREFIX + line)
    assert found and found.group("ip") == "198.51.100.31"


def test_every_kind_the_application_writes_is_a_word_the_filter_reads_and_is_listed_in_the_documented_format():
    """The kinds are the words passed to `log_refused`, `token_failed`, `security_line` and `method_guard` anywhere in `core`. Each must be one word (the filter
    reads `kind=\\w+`) and appear in the format line of `core/signin_guard.py`, so a new kind cannot be written without being documented."""
    kinds = set()
    for source in (ROOT / "core").glob("*.py"):
        text = source.read_text(encoding="utf-8")
        kinds.update(re.findall(r"(?:log_refused|token_failed)\(request, \"(\w+)\"", text))
    assert {"login", "demo", "welcome", "reset", "email", "google", "passkey"} <= kinds
    documented = signin_guard.__doc__.split("event=auth_failure kind=<", 1)[1].split(">", 1)[0].split("|")
    assert kinds <= set(documented), kinds - set(documented)


def test_the_fail2ban_jail_reads_the_tag_every_web_container_logs_under():
    """With several web containers (--scale web=3) a jail that names one container would miss the others' sign-in lines."""
    import yaml

    compose = yaml.safe_load((ROOT / "compose.prod.yaml").read_text(encoding="utf-8"))
    tag = compose["services"]["web"]["logging"]["options"]["tag"]
    assert "{{" not in tag  # a fixed word, the same for web-1, web-2 and web-3
    jail = (ROOT / "deploy" / "server" / "fail2ban" / "jail.d" / "fcb.local").read_text(encoding="utf-8")
    assert f"journalmatch = SYSLOG_IDENTIFIER={tag}" in jail and "CONTAINER_NAME=fcb-digital-campus-web-1" not in jail


def test_the_four_hundred_lines_django_writes_after_the_middleware_carry_the_request_id_and_the_path(client, db):
    """Django logs "Not Found: /x/" and "Forbidden: /y/" when the whole middleware chain has finished, so the id has to come from the record's own request."""
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    handler.addFilter(RequestContextFilter())
    logger = logging.getLogger("django.request")
    logger.addHandler(handler)
    try:
        response = client.get("/no-such-page-for-the-log/?code=ONE-TIME-SECRET", HTTP_X_REQUEST_ID="proxy-made-id-0002")
    finally:
        logger.removeHandler(handler)
    data = json.loads(stream.getvalue().strip().splitlines()[-1])
    assert response.status_code == 404 and response["X-Request-ID"] == "proxy-made-id-0002"
    assert data["message"] == "Not Found: /no-such-page-for-the-log/" and data["request_id"] == "proxy-made-id-0002"
    assert data["path"] == "/no-such-page-for-the-log/" and "ONE-TIME-SECRET" not in stream.getvalue()
