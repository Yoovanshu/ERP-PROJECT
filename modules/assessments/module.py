"""Plugs Internal assessment into the portals."""
from django.urls import reverse

from core.modules import FCBModule, NavItem, register


def _is_student(user):
    return getattr(user, "student", None) is not None


def _teaches(user):
    faculty = getattr(user, "faculty", None)
    return faculty is not None and faculty.assignments.current().exists()


@register
class AssessmentsModule(FCBModule):
    key = "assessments"
    title = "Internal assessment"
    description = "Components per course, a marks grid with paste from Excel, release to students, locking and DU export."
    depends_on = ("core", "academics", "people", "electives")  # electives first, so demo marks include elective classes

    def personal_data(self):
        from .personal import DECLARATIONS

        return DECLARATIONS

    def personal_data_exempt(self):
        from .personal import EXEMPT

        return EXEMPT

    def export_personal_data(self, user):
        """The generic export, but only the marks the student may see on the Marks page: a draft a teacher has not released is left out."""
        from .selectors import released_mark_ids

        held = super().export_personal_data(user)
        rows = held.get("assessments.Mark")
        if rows:
            student = getattr(user, "student", None)
            allowed = {str(pk) for pk in released_mark_ids(student)} if student is not None else set()
            rows = [row for row in rows if row["id"] in allowed]
            if rows:
                held["assessments.Mark"] = rows
            else:
                del held["assessments.Mark"]
        return held

    def nav_items(self):
        return [
            NavItem("Marks", "assessments:mine", "notebook-pen", "student", order=28, visible=_is_student),
            NavItem("Marks", "assessments:teaching", "notebook-pen", "faculty", order=28, visible=_teaches),
            NavItem("Internal marks", "assessments:office", "notebook-pen", "faculty", order=530, section="Programme", roles=("programme_coordinator",)),
            NavItem("Internal marks", "assessments:office", "notebook-pen", "office", order=245, section="Teaching"),
        ]

    @staticmethod
    def _fact(view):
        """The "Internal marks" fact of one course's view (selectors.student_view), or nothing when there is nothing to show yet."""
        from .services import internal_max

        if not view["rows"]:
            return []
        if view["locked"]:
            value = f"{view['total']} / {internal_max()}"
        else:
            released = [(c, m) for c, m in view["rows"] if m and m.marks is not None]
            if not released:
                return []
            c, m = released[-1]
            value = f"{c.name}: {m.marks.normalize():f} / {c.max_marks.normalize():f}"
        return [{"label": "Internal marks", "value": value, "tone": "lilac", "url": reverse("assessments:mine")}]

    def subject_facts(self, student, group):
        from .selectors import student_view

        return self._fact(student_view(student, group.offering))

    def subject_facts_for(self, student, groups):
        """The marks of every subject in five queries (selectors.student_views), not five for each subject."""
        from .selectors import student_views

        views = student_views(student, groups)
        return {group.pk: self._fact(views[group.offering_id]) for group in groups}

    def events_emitted(self):
        return ["marks.released", "marks.locked"]

    def seed_demo(self, ctx):
        from .seed import seed_demo

        return seed_demo(ctx)
