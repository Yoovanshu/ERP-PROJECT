"""Query report: how many database queries, and how much time, each page costs, for every page each demo person can open.

Run it the way the smoke test runs, after `python manage.py seed_demo`:
    python manage.py shell < scripts/dev/query_report.py        (or: python manage.py runscript scripts/dev/query_report.py)
It opens the same pages as scripts/dev/smoke.py (the public pages, then every portal home and sidebar page of every demo person), loads each one
twice (the first load warms the caches and is thrown away), and prints the 15 pages with the most queries and the 15 slowest. A page that repeats
one query shape many times, which is almost always a missing select_related or prefetch_related (an "N+1"), shows the repeat count.

Set QUERY_REPORT_TOP to print more or fewer rows, and QUERY_REPORT_JSON to a file name to also write every page's numbers as JSON (for a before
and after comparison). It changes nothing in the database except what any page view does (sessions, the privacy notice acknowledgement).
"""
import json
import os
import re
import time
from collections import Counter

from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext, setup_test_environment

from core.demo import PERSONAS
from core.models import User
from core.modules import registry
from core.permissions import portals_for
from modules.privacy import services as privacy_services

PUBLIC = ["/", "/programmes/", "/programmes/mba-ba/", "/programmes/phd/", "/people/", "/people/varun-hattangadi/",
          "/about/", "/contact/", "/admissions/", "/admissions/mba-2026-28/", "/events/", "/events/12th-aicc/", "/research/",
          "/undergraduate-curriculum/", "/campus/", "/campus/board/", "/campus/halls/", "/timetable/", "/search/?q=finance",
          "/notices/", "/placements/", "/student-life/", "/grievance/", "/verify/", "/research/phd/", "/accounts/login/", "/privacy/"]
TOP = int(os.environ.get("QUERY_REPORT_TOP", "15"))
LITERAL = re.compile(r"'(?:[^']|'')*'|\b\d+(?:\.\d+)?\b")
PARAMS = re.compile(r"\(\?(?:, ?\?)+\)")


def shape(sql):
    """A query with its values taken out, so the same statement asked for 40 different rows counts as one shape repeated 40 times."""
    return PARAMS.sub("(?)", LITERAL.sub("?", sql))[:160]


def measure(client, url):
    """(status, number of queries, milliseconds in the database, milliseconds for the whole page, the most repeated query shape and its count)."""
    client.get(url)  # warm-up: first-use caches (module switches, templates) are not a page's own cost
    with CaptureQueriesContext(connection) as captured:
        started = time.perf_counter()
        response = client.get(url)
        total = (time.perf_counter() - started) * 1000
    shapes = Counter(shape(entry["sql"]) for entry in captured.captured_queries)
    worst = shapes.most_common(1)
    db_ms = sum(float(entry["time"]) for entry in captured.captured_queries) * 1000
    return response.status_code, len(captured), db_ms, total, (worst[0] if worst else ("", 0))


setup_test_environment()
rows = []
client = Client(HTTP_HOST="127.0.0.1")
for url in PUBLIC:
    status, queries, db_ms, total, (repeated, times) = measure(client, url)
    rows.append({"who": "visitor", "url": url, "status": status, "queries": queries, "db_ms": round(db_ms, 1), "ms": round(total, 1),
                 "repeated": repeated, "times": times})
for email in [persona["email"] for persona in PERSONAS]:
    user = User.objects.get(email=email)
    privacy_services.acknowledge(user)
    client = Client(HTTP_HOST="127.0.0.1")
    client.force_login(user)
    seen = set()
    for portal in portals_for(user):
        session = client.session
        session["portal"], session["two_step_ok"] = portal, True
        session.save()
        urls = {"/portal/" + portal + "/"}
        for _, items in registry.nav_for(user, portal):
            urls.update(item.url() for item in items if item.url() != "#")
        for url in sorted(urls - seen):  # a page two portals share is measured once for this person
            seen.add(url)
            status, queries, db_ms, total, (repeated, times) = measure(client, url)
            rows.append({"who": email.split("@")[0], "url": url, "status": status, "queries": queries, "db_ms": round(db_ms, 1), "ms": round(total, 1),
                         "repeated": repeated, "times": times, "portal": portal})


def table(title, ordered):
    print(f"\n{title}")
    print(f"{'queries':>7} {'db ms':>7} {'page ms':>8}  {'repeat':>6}  who / page")
    for row in ordered[:TOP]:
        print(f"{row['queries']:>7} {row['db_ms']:>7.1f} {row['ms']:>8.1f}  {row['times']:>5}x  {row['who']}: {row['url']}" + ("" if row["status"] == 200 else f"  [{row['status']}]"))


print(f"PAGES MEASURED: {len(rows)}   QUERIES IN TOTAL: {sum(r['queries'] for r in rows)}   MOST ON ONE PAGE: {max(r['queries'] for r in rows)}")
table(f"The {TOP} pages with the most queries", sorted(rows, key=lambda r: (-r["queries"], -r["ms"])))
table(f"The {TOP} slowest pages", sorted(rows, key=lambda r: -r["ms"]))
print("\nThe most repeated query on each of those pages (an N+1 shows as a high repeat count):")
for row in sorted(rows, key=lambda r: (-r["queries"], -r["ms"]))[:TOP]:
    if row["times"] > 4:
        print(f"  {row['times']:>4}x  {row['url']}  {row['repeated']}")
if os.environ.get("QUERY_REPORT_JSON"):
    with open(os.environ["QUERY_REPORT_JSON"], "w", encoding="utf-8") as handle:
        json.dump(rows, handle, indent=1)
    print("\nWritten:", os.environ["QUERY_REPORT_JSON"])
