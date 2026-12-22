"""Logging for the server: one JSON object per line, except the sign-in security lines, which stay plain text for fail2ban.

Why two kinds of line. The server team searches and counts JSON lines (`journalctl ... -o cat | jq`), and a JSON line can never be broken
or forged by what a visitor typed: a line break inside a message is written as `\\n`, so one log call is always one line. The lines
that start `FCB-SECURITY` (core/signin_guard.py) are different: fail2ban reads them with a regular expression that wants the line to start
with that word, so they are written exactly as before, one plain line, nothing added (deploy/server/fail2ban/filter.d/fcb-auth.conf).

    {"time":"2026-10-19T09:30:00.123Z","level":"WARNING","logger":"fcb.jobs","message":"...","request_id":"3f2a...","user_id":42,"path":"/portal/"}

`request_id` comes from `RequestIdMiddleware` (core/middleware.py), `user_id` is the account number (never the email, never a name) and
`path` is the address without its query string, because a query string can carry a one-time code. Fields that are not known are left out.
A traceback goes in `exc`.

`production_logging(base)` turns the settings' LOGGING (config/settings/base.py) into the production form. Development keeps the readable
plain form of the base settings.
"""
import contextvars
import copy
import datetime
import json
import logging

request_id_var = contextvars.ContextVar("fcb_request_id", default="")  # set for the length of one request by RequestIdMiddleware
SECURITY_PREFIX = "FCB-SECURITY "


def current_request_fields(logged_request=None):
    """{"request_id", "user_id", "path"} for what is known right now, without touching the database or the session.

    The signed-in person is read only when the request has already looked them up (Django keeps the result on the request), so
    writing a log line never causes a query, and never fails because the session store is the thing that is broken.

    `logged_request` is the request a log record names itself (`record.request`). Django logs every 400, 403, 404 and 500 answer
    (`django.request`: "Not Found: /x/", "Forbidden: /y/") AFTER the middleware has finished, when the request id and the current request
    are already gone, so those lines are given their fields from the request the record carries."""
    fields = {}
    from .middleware import get_current_request

    request = get_current_request() or logged_request
    request_id = request_id_var.get() or getattr(request, "request_id", "")
    if request_id:
        fields["request_id"] = request_id
    if request is not None:
        fields["path"] = getattr(request, "path", "") or ""
        user = getattr(request, "__dict__", {}).get("_cached_user")
        if user is not None and getattr(user, "is_authenticated", False):
            fields["user_id"] = user.pk
    return fields


class RequestContextFilter(logging.Filter):
    """Copies the request id, the account number and the path onto every record, for the JSON formatter."""

    def filter(self, record):
        for name, value in current_request_fields(getattr(record, "request", None)).items():
            setattr(record, name, value)
        return True


class SecurityLines(logging.Filter):
    """Lets through only the plain FCB-SECURITY lines that fail2ban reads."""

    def filter(self, record):
        return str(record.getMessage()).startswith(SECURITY_PREFIX)


class OtherLines(logging.Filter):
    """Lets through everything except the FCB-SECURITY lines (those are written plain, by their own handler)."""

    def filter(self, record):
        return not str(record.getMessage()).startswith(SECURITY_PREFIX)


class JsonFormatter(logging.Formatter):
    """One JSON object on one line: time (ISO, UTC), level, logger, message, and the request fields when there are any."""

    def format(self, record):
        moment = datetime.datetime.fromtimestamp(record.created, tz=datetime.timezone.utc)
        data = {
            "time": moment.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for name in ("request_id", "user_id", "path"):
            if getattr(record, name, None) not in (None, ""):
                data[name] = getattr(record, name)
        if record.exc_info:
            data["exc"] = self.formatException(record.exc_info)
        elif record.exc_text:
            data["exc"] = record.exc_text
        return json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=str)


def production_logging(base):
    """The production form of the LOGGING dict `base`: JSON for everything, plain text for the FCB-SECURITY lines.

    Every logger and level in `base` is kept. The root logger and the loggers write JSON through the handler `console`; the logger
    `fcb.security` also has the handler `security`, which writes only the FCB-SECURITY lines, plain, with nothing added. Other
    messages on that logger (a refused PDF address, a refused admin page) are written as JSON like the rest."""
    config = copy.deepcopy(base)
    config["filters"] = {
        "request": {"()": "core.logging.RequestContextFilter"},
        "security_lines": {"()": "core.logging.SecurityLines"},
        "other_lines": {"()": "core.logging.OtherLines"},
    }
    config["formatters"] = {"json": {"()": "core.logging.JsonFormatter"}, "plain": {"format": "%(message)s"}}
    config["handlers"] = {
        "console": {"class": "logging.StreamHandler", "formatter": "json", "filters": ["request", "other_lines"]},
        "security": {"class": "logging.StreamHandler", "formatter": "plain", "filters": ["security_lines"]},
    }
    config["root"] = {**config.get("root", {}), "handlers": ["console"]}
    loggers = config.setdefault("loggers", {})
    loggers["fcb.security"] = {**loggers.get("fcb.security", {}), "handlers": ["security", "console"], "propagate": False}
    return config
