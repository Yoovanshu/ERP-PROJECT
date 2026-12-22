"""Demo elective windows: this term's open electives and M.Com discipline electives (already
published, so students sit in those classes), next term's MBA (BA) programme electives (open now,
Aarav has not ranked yet), and MBA (IB) programme electives (closed, ready to allocate)."""
import datetime
import random

from django.utils import timezone

from modules.academics.models import Batch, Course, CourseOffering, Programme, Term

from . import services
from .models import ElectiveOption, ElectivePreference, ElectiveWindow


def _at(day, hour=10):
    return timezone.make_aware(datetime.datetime.combine(day, datetime.time(hour, 0)))


def _window(title, term, programme, batches, opens, closes, status, picks, low, high, rule="preference", basket=""):
    window = ElectiveWindow.objects.create(title=title, term=term, programme=programme, opens_at=opens, closes_at=closes, status=status,
                                           picks=picks, min_choices=low, max_choices=high, rule=rule, basket=basket,
                                           instructions="Rank the options you would like, first choice first. Places go by choice; "
                                                        "when an option is full, earlier submissions are served first.")
    window.batches.set(batches)
    return window


def _options(window, groups=None, codes=None, capacity=40):
    if groups:
        for i, group in enumerate(groups):
            ElectiveOption.objects.create(window=window, offering=group.offering, group=group, capacity=capacity, order=i)
    for i, code in enumerate(codes or []):
        offering, _ = CourseOffering.objects.get_or_create(course=Course.objects.get(code=code), term=window.term, programme=window.programme)
        ElectiveOption.objects.create(window=window, offering=offering, capacity=capacity, order=i)


def _rank_all(window, rng, skip=(), share=1.0, days_ago=(20, 40)):
    options = [str(o.pk) for o in window.options.all()]
    weights = [rng.uniform(0.5, 3) for _ in options]  # some options are more popular
    for student in services.students_for(window):
        if student.pk in skip or rng.random() > share:
            continue
        pool, ranked = list(options), []
        while pool and len(ranked) < window.max_choices:
            pick = rng.choices(pool, weights=[weights[options.index(o)] for o in pool])[0]
            pool.remove(pick)
            ranked.append(pick)
        ranked = ranked[:rng.randint(window.min_choices, window.max_choices)]
        when = timezone.now() - datetime.timedelta(days=rng.randint(*days_ago), hours=rng.randint(0, 23), minutes=rng.randint(0, 59))
        ElectivePreference.objects.create(window=window, student=student, rankings=ranked, submitted_at=when)


def seed_demo(ctx):
    if ElectiveWindow.objects.exists():
        return "Elective windows already present"
    rng = random.Random(2027)
    term = ctx.get("term") or Term.current()
    even = Term.objects.filter(academic_year=term.academic_year, kind="even").first()
    office = ctx["users"]["office"]
    personas = ctx.get("persona_students", {})
    shared = ctx.get("elective_groups", [])
    by_label = {}
    for group in shared:
        by_label.setdefault(group.label, []).append(group)
    mba_senior = list(Batch.objects.filter(programme__code__in=("mba-ba", "mba-ib", "mba-hrd"), label="2025-27"))
    mcom = Programme.objects.get(code="mcom")
    start = term.starts_on

    # This term, already published: students sit in these groups.
    done = []
    w = _window("Semester III open electives", term, None, mba_senior, _at(start - datetime.timedelta(days=12)), _at(start - datetime.timedelta(days=5)),
                "closed", 1, 2, 4, basket="Open elective")
    _options(w, groups=by_label.get("MBA open elective", []), capacity=12)
    done.append(w)
    w = _window("Semester I discipline electives (M.Com)", term, mcom, Batch.objects.filter(programme=mcom, label="2026-28"),
                _at(start + datetime.timedelta(days=2)), _at(start + datetime.timedelta(days=9)), "closed", 2, 2, 4, basket="Discipline specific elective")
    _options(w, groups=by_label.get("M.Com Junior elective", []), capacity=18)
    done.append(w)
    w = _window("Semester III discipline electives (M.Com)", term, mcom, Batch.objects.filter(programme=mcom, label="2025-27"),
                _at(start - datetime.timedelta(days=10)), _at(start - datetime.timedelta(days=3)), "closed", 2, 2, 4, basket="Discipline specific elective")
    _options(w, groups=by_label.get("M.Com Senior elective", []), capacity=18)
    done.append(w)
    sana = personas.get("mcom")
    for window in done:
        _rank_all(window, rng, skip={sana.pk} if sana else (), days_ago=(55, 70))
        services.allocate(window, office)
        services.publish(window, office)

    # Next term: MBA (BA) programme electives, open now. Aarav has not ranked yet.
    now = timezone.now()
    if even:
        mba_ba = Programme.objects.get(code="mba-ba")
        w = _window("Semester IV programme electives, MBA (BA)", even, mba_ba, Batch.objects.filter(programme=mba_ba, label="2025-27"),
                    _at(timezone.localdate() - datetime.timedelta(days=4), 10), _at(timezone.localdate() + datetime.timedelta(days=6), 17), "open", 2, 3, 5,
                    basket="Programme elective")
        _options(w, codes=["MBABAEC10", "MBABAEC11", "MBABAEC12", "MBABAEC06", "MBABAEC07", "MBABAEC03", "MBABAEC14", "MBABAEC01"], capacity=5)
        aarav = personas.get("student")
        _rank_all(w, rng, skip={aarav.pk} if aarav else (), share=0.7, days_ago=(0, 3))
        mba_ib = Programme.objects.get(code="mba-ib")
        w = _window("Semester IV programme electives, MBA (IB)", even, mba_ib, Batch.objects.filter(programme=mba_ib, label="2025-27"),
                    _at(timezone.localdate() - datetime.timedelta(days=12), 10), _at(timezone.localdate() - datetime.timedelta(days=1), 17), "closed", 2, 2, 4,
                    basket="Programme elective")
        _options(w, codes=["MBIBEC02", "MBIBEC03", "MBIBEC04", "MBIBEC05", "MBIBEC06"], capacity=5)
        _rank_all(w, rng, days_ago=(2, 10))
    return f"{ElectiveWindow.objects.count()} elective windows, {ElectivePreference.objects.count()} rankings"
