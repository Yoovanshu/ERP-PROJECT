"""The optional purposes a person may agree to, as a fixed list.

Only choices the person can really refuse are here. Core academic and account use rests on a legitimate use and is not asked for. Acknowledging the
notice is recorded in the same table (purpose `ACKNOWLEDGED`) but it is not a consent: it only shows that the person was shown the notice.

Each purpose says who is asked (`audience`: "everyone", or role keys). A new purpose is added here, with its row in consent.md, and the notice is
re-issued if the change touches what people agreed to.
"""
from dataclasses import dataclass

from .models import ACKNOWLEDGED  # noqa: F401  re-exported: the acknowledgement purpose key


@dataclass(frozen=True)
class Purpose:
    """One thing a person may say yes to. `title` heads the tick, `text` is the sentence they agree to, `doc` is the row in consent.md."""

    key: str
    title: str
    text: str
    audience: tuple = ("everyone",)
    doc: str = ""


PURPOSES = [
    Purpose("public_profile_photo", "Public photograph",
            "Show my photograph on the public faculty directory. I can remove it at any time.", ("faculty",), "C1"),
    Purpose("public_profile_bio", "Public biography",
            "Show my biography on my public faculty profile. I can remove it at any time.", ("faculty",), "C2"),
    Purpose("public_profile_publications", "Publications and ORCID identifier",
            "Show my publications and ORCID identifier on my public faculty profile. I can remove them at any time.", ("faculty",), "C3"),
    Purpose("email_copies", "Email copies of notifications",
            "Send me an email copy of notifications that are not about my account's security, such as class changes and fee reminders.",
            ("everyone",), "C5"),
    Purpose("alumni_messages", "Messages from the department",
            "Send me messages from the department that are not about my own studies, such as an alumni newsletter.", ("student",), "C7"),
]
BY_KEY = {purpose.key: purpose for purpose in PURPOSES}


def get(key):
    """The purpose with this key, or None."""
    return BY_KEY.get(key)


def for_user(user):
    """The purposes this person is asked about, in list order: the ones for everyone and the ones for a role they hold."""
    return [p for p in PURPOSES if "everyone" in p.audience or user.has_role(*p.audience)]
