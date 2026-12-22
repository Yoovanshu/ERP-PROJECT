"""The module switches are read from the cache once for a request, not once for every module and every question.

With Redis as the cache every read is a network round trip, and building the sidebar and the home page asked "is this module on?" forty times for one
page (found by profiling the student home page in a load test)."""
from django.core.cache import cache
from django.http import HttpResponse
from django.test import Client

from core import modules
from core.middleware import RequestContextMiddleware
from core.models import ModuleFlag
from core.modules import registry
from modules.privacy import services as privacy_services


def count_reads(monkeypatch):
    reads = []
    real_get = modules.cache.get

    def get(key, *args, **kwargs):
        reads.append(key)
        return real_get(key, *args, **kwargs)

    monkeypatch.setattr(modules.cache, "get", get)
    return reads


def test_a_student_home_page_reads_the_module_switches_once(student, monkeypatch):
    privacy_services.acknowledge(student.user)
    client = Client(HTTP_HOST="127.0.0.1")
    client.force_login(student.user)
    session = client.session
    session["portal"], session["two_step_ok"] = "student", True
    session.save()
    assert client.get("/portal/student/").status_code == 200  # the first load fills the cache
    reads = count_reads(monkeypatch)
    assert client.get("/portal/student/").status_code == 200
    assert reads.count(modules.FLAGS_KEY) == 1, f"the switches were read {reads.count(modules.FLAGS_KEY)} times for one page"


def test_enabled_asks_for_the_switches_once_not_once_per_module(db, monkeypatch):
    cache.delete(modules.FLAGS_KEY)
    reads = count_reads(monkeypatch)
    assert len(registry.enabled()) == len(registry.all())
    assert reads.count(modules.FLAGS_KEY) == 1


def test_outside_a_request_nothing_is_kept_so_the_jobs_see_a_change_at_once(db, monkeypatch):
    cache.delete(modules.FLAGS_KEY)
    assert registry.is_enabled("fees")
    ModuleFlag.objects.create(key="fees", enabled=False)
    registry.forget_flags()
    assert not registry.is_enabled("fees")


def test_what_a_request_has_read_stays_for_that_request_until_a_switch_is_changed(rf, db):
    cache.delete(modules.FLAGS_KEY)
    seen = []

    def view(request):
        seen.append(registry.is_enabled("fees"))
        ModuleFlag.objects.create(key="fees", enabled=False)
        cache.delete(modules.FLAGS_KEY)
        seen.append(registry.is_enabled("fees"))  # the page does not change under itself part way through
        registry.forget_flags()  # what the "switch a module" page does after saving
        seen.append(registry.is_enabled("fees"))
        return HttpResponse("done")

    RequestContextMiddleware(view)(rf.get("/"))
    assert seen == [True, True, False]
    assert not hasattr(rf.get("/"), "_fcb_module_flags")  # nothing is kept on a request that is not in flight
