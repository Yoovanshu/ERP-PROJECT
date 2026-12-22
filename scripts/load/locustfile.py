"""Locust load test for FCB Digital Campus: students, faculty, office staff and visitors, each signing in once and then clicking about.

LOAD-TEST STACK ONLY. This file signs in as the fictional people that `manage.py seed_demo` and `manage.py seed_load_users` make, with the known
demo password. Run it against the separate load-test Docker project (`fcb-phase5-load`, DEMO_MODE=true) and never against the production
site or a stack that holds real data.

    pip install -r requirements-dev.txt                     (locust is a development tool, not part of the site)
    LOAD_STEPS=50,100,200,400,800 LOAD_HOLD=120 LOAD_OUT=load-results \\
        locust -f scripts/load/locustfile.py --headless --host https://localhost

What a simulated person does (the mix of people is the class weights below):
    student   80   sign in once, then every 5 to 15 seconds opens one of: home, timetable, subjects, attendance, marks, notices, documents, notifications
    faculty    8   home, the class list, ONE register (read only), the marks list, ONE marks grid (read only), timetable, notices
    office     2   home, the request queue, the student list, ONE student record, notices, fees
    visitor   10   public pages, no sign-in: home, programmes, people, about, events, admissions, notices, search
Nothing here writes more than the sign-in itself (a session row and an audit entry). A person's browser keeps the style sheets and scripts after the
first page, so each simulated person fetches them once, at sign-in.

Settings, all optional, from the environment:
    LOAD_PASSWORD   the demo password (fcb-demo-2026)
    LOAD_STUDENTS, LOAD_FACULTY, LOAD_OFFICE   how many accounts exist (what `seed_load_users` was asked for): 1000, 60, 20
    LOAD_OUT        a folder for requests.csv (one line per request) and steps.json (when each step began and ended)
    LOAD_STEPS      "50,100,200": raise the number of simulated people through these steps and hold each for LOAD_HOLD seconds (default 120);
                    without it, use Locust's own --users, --spawn-rate and --run-time
    LOAD_SPAWN_RATE how many people sign in per second while a step ramps up (3). Each sign-in costs about 0.6 of one CPU core on the server
                    (the password is stretched 1,000,000 times on purpose), so a fast ramp is a login storm, not a browsing load.
"""
import csv
import itertools
import json
import os
import random
import re
import time
from pathlib import Path

from locust import FastHttpUser, LoadTestShape, between, events, task

PASSWORD = os.environ.get("LOAD_PASSWORD", "fcb-demo-2026")
ACCOUNTS = {"student": int(os.environ.get("LOAD_STUDENTS", "1000")), "faculty": int(os.environ.get("LOAD_FACULTY", "60")),
            "office": int(os.environ.get("LOAD_OFFICE", "20"))}
EMAIL = {"student": "load.student{:04d}@load.fcb.example", "faculty": "load.faculty{:03d}@load.fcb.example", "office": "load.office{:02d}@load.fcb.example"}
OUT = Path(os.environ.get("LOAD_OUT", "load-results"))
_counters = {kind: itertools.count(1) for kind in ACCOUNTS}
_log = {"file": None, "writer": None}


def next_account(kind):
    """The email of the next account of this kind, round and round (more simulated people than accounts share accounts, which Django allows)."""
    number = (next(_counters[kind]) - 1) % ACCOUNTS[kind] + 1
    return EMAIL[kind].format(number)


# --- one line per request, for exact percentiles ------------------------------------------------------------------------------------------

@events.init.add_listener
def open_request_log(environment, **kwargs):
    OUT.mkdir(parents=True, exist_ok=True)
    handle = open(OUT / "requests.csv", "w", newline="", encoding="utf-8", buffering=1 << 16)
    _log["file"], _log["writer"] = handle, csv.writer(handle)
    _log["writer"].writerow(["start", "name", "ms", "ok", "status", "error"])


@events.request.add_listener
def write_request(request_type, name, response_time, response_length, response, context, exception, start_time=None, **kwargs):
    if _log["writer"] is None:
        return
    status = getattr(response, "status_code", 0) or 0
    _log["writer"].writerow([f"{start_time or time.time():.3f}", name, f"{response_time:.1f}", 0 if exception else 1, status,
                             str(exception)[:80] if exception else ""])


@events.quitting.add_listener
def close_request_log(environment, **kwargs):
    if _log["file"]:
        _log["file"].close()


# --- the people --------------------------------------------------------------------------------------------------------------------------------

class Person(FastHttpUser):
    """Shared behaviour: sign in once (with the style sheets and scripts), then keep going with one page every 5 to 15 seconds."""

    abstract = True
    wait_time = between(5, 15)
    network_timeout = 60.0
    connection_timeout = 30.0
    kind = ""

    def on_start(self):
        self.signed_in = False
        self.found = {}
        if self.kind in ACCOUNTS:
            self.email = next_account(self.kind)
            self.sign_in()

    def label(self, text):
        return f"{self.kind}: {text}"

    def sign_in(self):
        """GET the sign-in page, fetch its style sheets and scripts once, POST the password. Tries three times; each try is a request in the log."""
        for attempt in range(3):
            with self.client.get("/accounts/login/", name="sign-in page (GET)", catch_response=True) as page:
                if page.status_code != 200:
                    page.failure(f"HTTP {page.status_code}")
                    time.sleep(2)
                    continue
                html = page.text
            token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', html)
            if attempt == 0:
                for path in sorted(set(re.findall(r'(?:href|src)="(/static/[^"]+\.(?:css|js))"', html))):
                    self.client.get(path, name="static file (first visit only)")
            data = {"username": self.email, "password": PASSWORD, "next": "", "csrfmiddlewaretoken": token.group(1) if token else ""}
            with self.client.post("/accounts/login/", data=data, headers={"Referer": f"{self.host}/accounts/login/"}, name="sign in (POST)",
                                  catch_response=True) as reply:
                if reply.status_code == 200 and "/accounts/login/" not in (reply.url or ""):
                    self.signed_in = True
                    return
                reply.failure(f"sign-in gave HTTP {reply.status_code} at {reply.url}")
            time.sleep(2)

    def page(self, path, text, expect_portal=True):
        """Open one page. Fails when the answer is not 200 or the site sent the person back to the sign-in page. Returns the HTML, or "" on a failure."""
        if expect_portal and not self.signed_in:
            self.sign_in()
            if not self.signed_in:
                return ""
        with self.client.get(path, name=self.label(text), catch_response=True) as reply:
            if reply.status_code != 200:
                reply.failure(f"HTTP {reply.status_code}")
                return ""
            if expect_portal and "/accounts/login/" in (reply.url or ""):
                reply.failure("sent back to sign in")
                self.signed_in = False
                return ""
            return reply.text

    def remember(self, key, html, pattern):
        """Keep the addresses on a page that match `pattern`, to open one of them later."""
        links = sorted(set(re.findall(pattern, html)))
        if links:
            self.found[key] = links

    def one_of(self, key):
        return random.choice(self.found[key]) if self.found.get(key) else None


class Student(Person):
    weight = 80
    kind = "student"

    @task(4)
    def home(self):
        self.page("/portal/student/", "home")

    @task(3)
    def timetable(self):
        self.page("/portal/timetable/", "timetable")

    @task(2)
    def subjects(self):
        self.page("/portal/academics/subjects/", "subjects")

    @task(3)
    def attendance(self):
        self.page("/portal/attendance/", "attendance")

    @task(2)
    def marks(self):
        self.page("/portal/marks/", "marks")

    @task(2)
    def notices(self):
        self.page("/portal/notices/", "notices")

    @task(1)
    def documents(self):
        self.page("/portal/services/", "documents")

    @task(1)
    def notifications(self):
        self.page("/portal/notifications/", "notifications")


class Faculty(Person):
    weight = 8
    kind = "faculty"

    @task(3)
    def home(self):
        self.page("/portal/faculty/", "home")

    @task(2)
    def classes(self):
        html = self.page("/portal/attendance/teaching/", "class list")
        self.remember("registers", html, r"/portal/attendance/classes/[0-9a-f-]{36}/")

    @task(3)
    def register(self):
        path = self.one_of("registers")
        if path is None:
            return self.classes()
        self.page(path, "one register (read only)")

    @task(2)
    def marks_list(self):
        html = self.page("/portal/marks/teaching/", "marks list")
        self.remember("grids", html, r"/portal/marks/courses/[0-9a-f-]{36}/")

    @task(1)
    def marks_grid(self):
        path = self.one_of("grids")
        if path is None:
            return self.marks_list()
        self.page(path, "one marks grid (read only)")

    @task(2)
    def timetable(self):
        self.page("/portal/timetable/", "timetable")

    @task(1)
    def notices(self):
        self.page("/portal/notices/", "notices")


class Office(Person):
    weight = 2
    kind = "office"

    @task(3)
    def home(self):
        self.page("/portal/office/", "home")

    @task(3)
    def queue(self):
        self.page("/portal/services/queue/", "request queue")

    @task(2)
    def students(self):
        html = self.page("/portal/people/students/", "student list")
        self.remember("students", html, r"/portal/people/students/[0-9a-f-]{36}/")

    @task(2)
    def student_record(self):
        path = self.one_of("students")
        if path is None:
            return self.students()
        self.page(path, "one student record")

    @task(1)
    def notices(self):
        self.page("/portal/notices/manage/", "notices")

    @task(1)
    def fees(self):
        self.page("/portal/fees/office/", "fees")


class Visitor(Person):
    weight = 10
    kind = "visitor"
    PAGES = ["/", "/", "/programmes/", "/programmes/mba-ba/", "/people/", "/about/", "/events/", "/admissions/", "/notices/", "/research/",
             "/search/?q=finance", "/accounts/login/"]

    @task
    def public_page(self):
        path = random.choice(self.PAGES)
        self.page(path, "public page " + path.split("?")[0], expect_portal=False)


# --- the steps ---------------------------------------------------------------------------------------------------------------------------------

if os.environ.get("LOAD_STEPS"):
    STEPS = [int(part) for part in os.environ["LOAD_STEPS"].split(",") if part.strip()]
    HOLD = int(os.environ.get("LOAD_HOLD", "120"))
    SPAWN = float(os.environ.get("LOAD_SPAWN_RATE", "3"))
    GIVE_UP_RAMP = int(os.environ.get("LOAD_RAMP_LIMIT", "900"))  # seconds: stop waiting for a step to reach its number of people

    class Steps(LoadTestShape):
        """Raise the number of simulated people step by step, never lowering it, and write when each step ramped and held to steps.json."""

        def __init__(self):
            super().__init__()
            self.index, self.reached_at, self.began_at, self.rows = 0, None, None, []

        def tick(self):
            now = time.time()
            if self.began_at is None:
                self.began_at = now
            target = STEPS[self.index]
            count = self.get_current_user_count()
            if self.reached_at is None and count >= target:
                self.reached_at = now
            if self.reached_at is None and now - self.began_at > GIVE_UP_RAMP:
                self.reached_at = now  # the ramp took too long (people could not sign in): hold what there is
            if self.reached_at is not None and now - self.reached_at >= HOLD:
                self.rows.append({"users": target, "count_at_end": count, "ramp_start": self.began_at, "hold_start": self.reached_at, "hold_end": now})
                OUT.mkdir(parents=True, exist_ok=True)
                (OUT / "steps.json").write_text(json.dumps(self.rows, indent=1), encoding="utf-8")
                self.index += 1
                if self.index >= len(STEPS):
                    return None
                self.reached_at, self.began_at = None, now
                target = STEPS[self.index]
            return target, SPAWN
