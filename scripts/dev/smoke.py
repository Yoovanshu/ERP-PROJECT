"""Smoke test: every public page and every sidebar page for every demo persona.

Run after `python manage.py seed_demo`:
    python manage.py runscript scripts/dev/smoke.py     (or: python manage.py shell < scripts/dev/smoke.py)
Prints PROBLEMS: 0 when every page answers 200 (or a redirect for public pages).
"""
import traceback
from django.test import Client
from django.test.utils import setup_test_environment
from core.demo import PERSONAS
from core.models import User
from core.modules import registry
from core.permissions import PORTALS, portals_for
from modules.privacy import services as privacy_services

PUBLIC = ["/", "/programmes/", "/programmes/mba-ba/", "/programmes/phd/", "/people/", "/people/varun-hattangadi/",
          "/about/", "/contact/", "/admissions/", "/admissions/mba-2026-28/", "/events/", "/events/12th-aicc/", "/research/",
          "/undergraduate-curriculum/", "/campus/", "/campus/board/", "/campus/halls/", "/timetable/", "/search/?q=finance",
          "/notices/", "/placements/", "/student-life/", "/grievance/", "/verify/", "/research/phd/", "/accounts/login/", "/privacy/", "/accessibility/", "/sitemap/", "/terms/", "/copyright/", "/nope-404/"]
setup_test_environment()
c = Client(HTTP_HOST="127.0.0.1")
bad = []
for url in PUBLIC:
    try:
        r = c.get(url)
        if r.status_code not in (200, 302) and url != "/nope-404/":
            bad.append((None, url, r.status_code))
    except Exception as e:
        bad.append((None, url, repr(e)[:200]))
for email in [persona["email"] for persona in PERSONAS]:  # every demo person, so a new persona is covered automatically
    user = User.objects.get(email=email)
    privacy_services.acknowledge(user)  # a signed-in person is sent to the privacy notice once; the demo people have read it
    c = Client(HTTP_HOST="127.0.0.1")
    c.force_login(user)
    for portal in portals_for(user):
        s = c.session; s["portal"] = portal; s["two_step_ok"] = True; s.save()
        urls = {"/portal/" + portal + "/"}
        for _, items in registry.nav_for(user, portal):
            for item in items:
                urls.add(item.url())
        for url in sorted(urls):
            if url == "#":
                bad.append((email, f"{portal}: unresolved nav url", "#"))
                continue
            try:
                r = c.get(url)
                if r.status_code != 200:
                    bad.append((email, url, r.status_code))
            except Exception as e:
                bad.append((email, url, "".join(traceback.format_exception_only(type(e), e))[:300]))
print("PROBLEMS:", len(bad))
for row in bad:
    print(" ", row)
if bad:
    raise SystemExit(1)  # so an automatic check (the GitHub run) fails when any page does
