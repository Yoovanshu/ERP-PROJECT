"""The super admin runs accounts and settings. It opens no portal page of the teaching modules, and a student opens no staff page."""
import importlib
import re
import uuid

import pytest
from django.urls import reverse

MODULES = ["academics", "assessments", "attendance", "electives", "timetable", "people"]
STUDENT_PAGES = {"academics:my_subjects", "assessments:mine", "attendance:mine", "attendance:check_in", "attendance:leave", "electives:mine", "electives:rank",
                 "timetable:mine"}  # pages a student is meant to open (timetable:mine is shared with faculty)


def portal_pages():
    """(url name, a url for it) for every portal page of the teaching modules, with placeholder ids for the object pages."""
    found = []
    for key in MODULES:
        urls = importlib.import_module(f"modules.{key}.urls")
        for pattern in urls.urlpatterns:
            route = str(pattern.pattern)
            if not route.startswith("portal/"):
                continue
            args = [uuid.uuid4() if "uuid" in part else "x" for part in re.findall(r"<([^>]+)>", route)]
            name = f"{urls.app_name}:{pattern.name}"
            found.append((name, reverse(name, args=args)))
    return found


def test_the_walk_finds_the_portal_pages():
    names = {name for name, _ in portal_pages()}
    assert {"assessments:offering", "attendance:register", "electives:window", "timetable:version", "people:student_detail", "academics:structure"} <= names
    assert len(names) >= 40


@pytest.mark.parametrize("name,url", portal_pages())
def test_the_super_admin_opens_no_portal_page_of_the_teaching_modules(client, cast, name, url):
    client.force_login(cast.admin)
    assert client.get(url).status_code == 403
    assert client.post(url, {"action": "anything"}).status_code == 403


@pytest.mark.parametrize("name,url", [(n, u) for n, u in portal_pages() if n not in STUDENT_PAGES])
def test_a_student_opens_no_staff_page(client, cast, name, url):
    client.force_login(cast.student.user)
    assert client.get(url).status_code == 403
    assert client.post(url, {"action": "anything"}).status_code == 403


@pytest.mark.parametrize("name,url", [(n, u) for n, u in portal_pages() if n not in STUDENT_PAGES])
def test_a_person_whose_coordinator_role_has_ended_opens_no_coordinator_page(client, cast, name, url):
    """The ended coordinator now holds only the faculty role, with no teaching record: the coordinator and office pages are closed to them.
    A page that looks the object up before it checks the person answers 404 for the made-up id; none answers 200."""
    client.force_login(cast.ended_coordinator)
    response = client.get(url)
    assert response.status_code in (403, 404)
    assert client.post(url, {"action": "anything"}).status_code in (403, 404)
