"""The personal data held by Notices: who read or acknowledged a notice.

Notices themselves are institutional text, not personal data. A notice aimed at named people lists their account numbers in `audience`; those
numbers name no one once the account is anonymised.
"""
from core.modules import STAFF_TEXT, PersonalData, keep

DECLARATIONS = [
    PersonalData("notices.NoticeReceipt", ["read_at", "acknowledged_at"], "communication", "Show who has read a notice, and who has acknowledged one that needs it.",
                 "Office staff and the Dean see counts and who has not yet acknowledged. The person sees their own.", "notifications", "user",
                 {name: keep("An acknowledgement is evidence that the person was told, and the row names no one once the account is anonymised.")
                  for name in ["read_at", "acknowledged_at"]}),
]

EXEMPT = {
    "notices.Notice.body": "A notice is " + STAFF_TEXT + ". It may name a person, for example in a list of results.",
    "notices.Notice.author": "Who wrote a notice is kept for accountability.",
    "notices.Notice.audience": "A notice aimed at named people lists account numbers, not names; they name no one once the account is anonymised.",
}
