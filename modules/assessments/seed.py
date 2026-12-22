"""Demo internal assessment for this term. Most courses: three components, the first two marked
and the class test released. Summer internship reports (assessed early in the term) are fully
marked and locked, so seniors see a final total."""
import datetime
import random
from decimal import Decimal

from django.utils import timezone

from modules.academics.models import CourseOffering

from . import selectors
from .models import AssessmentComponent, ComponentRelease, Mark, MarkLock

COMPONENTS = [("Class test", 20, 30), ("Project or case analysis", 20, 40), ("Mid-term examination", 30, 30)]
INTERNSHIP = [("Project report", 50, 60), ("Viva voce", 25, 40)]


def _mark(comp, student, ability, rng, by):
    if rng.random() < 0.03:
        return Mark(component=comp, student=student, absent=True, entered_by=by)
    share = min(1.0, max(0.1, ability.get(student.pk, 0.7) + rng.uniform(-0.1, 0.1)))
    return Mark(component=comp, student=student, marks=Decimal(round(share * float(comp.max_marks) * 2)) / 2, entered_by=by)


def _release(component, groups, when):
    """Release a component to every group of its course, at a past time (demo data is written directly, not through the services)."""
    AssessmentComponent.objects.filter(pk=component.pk).update(released_at=when)
    for group in groups:
        ComponentRelease.objects.get_or_create(component=component, group=group)


def seed_demo(ctx):
    if AssessmentComponent.objects.exists():
        return "Assessment components already present"
    rng = random.Random(30)
    ability = {s.pk: min(0.97, max(0.4, rng.gauss(0.72, 0.1))) for s in ctx.get("students", [])}
    offerings = list(CourseOffering.objects.filter(term=ctx["term"], groups__isnull=False).distinct().select_related("course"))
    marks, locked = [], 0
    for offering in offerings:
        internship = "internship" in offering.course.title.lower()
        plan = INTERNSHIP if internship else COMPONENTS
        comps = [AssessmentComponent.objects.create(offering=offering, name=name, max_marks=Decimal(top), weight=Decimal(weight), order=i)
                 for i, (name, top, weight) in enumerate(plan)]
        teacher = offering.groups.first().assignments.current().first()
        by = teacher.faculty.user if teacher and teacher.faculty.user_id else None
        students = list(selectors.students_for(offering))
        groups = list(offering.groups.all())
        for comp in (comps if internship else comps[:2]):
            marks += [_mark(comp, s, ability, rng, by) for s in students]
        if internship:
            for comp in comps:
                _release(comp, groups, timezone.now() - datetime.timedelta(days=6))
            MarkLock.objects.create(offering=offering, locked_by=ctx["users"].get("coordinator") or ctx["users"]["office"], note="Assessed at the start of the term")
            locked += 1
        elif rng.random() < 0.75:
            _release(comps[0], groups, timezone.now() - datetime.timedelta(days=rng.randint(3, 20)))
    Mark.objects.bulk_create(marks)
    return f"{len(offerings)} courses with components, {len(marks)} marks, {locked} locked"
