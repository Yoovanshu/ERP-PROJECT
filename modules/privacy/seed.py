"""Demo data for Privacy: the demo data protection officer.

`dpo@fcb.example` (Dr. Leena Dsouza, one of the fictional demo faculty of `modules/academics/seed.py`, linked to her account by
`modules/people/seed.py`) is given the role `data_protection_officer`, so the queue "Requests about data" can be shown without
setting an officer up by hand. Fictional person only: never a real member of staff. Like the other staff personas she gets no
two-step secret here; the site asks for one at her first sign-in where two-step is required for staff.
"""
from core.services import assign_role


def seed_demo(ctx):
    """Give the demo officer her role. Safe to run twice (the role is given once). Returns a line for the seed log."""
    officer = ctx.get("users", {}).get("dpo")
    if officer is None:
        return None
    assign_role(officer, "data_protection_officer")
    return "demo data protection officer (dpo@fcb.example)"
