"""Plugs Privacy into the portals: My data for everyone, the data protection officer's queue, the reminder job and the personal data it holds."""
from core.modules import FCBModule, NavItem, register

OFFICER = ("data_protection_officer",)
PORTALS = ("student", "faculty", "office", "admin")


def _waiting(user):
    from .rights import open_requests

    return open_requests().exclude(user=user).count() or None


@register
class PrivacyModule(FCBModule):
    key = "privacy"
    title = "Privacy"
    description = "The privacy notice (versioned), consent records, My data, rights requests with due dates, and the data protection officer's queue."
    depends_on = ("core", "people")

    def personal_data(self):
        from .personal import DECLARATIONS

        return DECLARATIONS

    def personal_data_exempt(self):
        from .personal import EXEMPT

        return EXEMPT

    def nav_items(self):
        # The officer's entry is shown in whichever portal the officer has. Office staff are not given the queue by the matrix: the entry is shown to
        # the role, and the page refuses everybody else.
        mine = [NavItem("My data", "privacy:my_data", "shield", portal, order=915, section="You") for portal in PORTALS]
        officer = [NavItem("Requests about data", "privacy:queue", "shield-check", portal, order=620, section="Data protection", roles=OFFICER, badge=_waiting)
                   for portal in ("faculty", "office", "admin")]
        return mine + officer

    def events_emitted(self):
        return ["privacy.notice_published", "privacy.consent_given", "privacy.consent_withdrawn", "privacy.request_received", "privacy.request_decided"]

    def scheduled_jobs(self):
        from .rights import remind_job

        return [remind_job]

    def seed_demo(self, ctx):
        from .seed import seed_demo

        return seed_demo(ctx)
