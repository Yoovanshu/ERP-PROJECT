"""Notices: the department's current public announcements (real titles and links from
commerce.du.ac.in; the source page shows no dates, so publish dates here are approximate), and
fictional portal notices for the demo audiences."""
import datetime
import random

from django.utils import timezone

from . import services
from .models import Notice

PUBLIC = [
    # title, category, summary, link, label, (year, month, day), pinned
    ("Filling up of examination forms for M.Com. and MBA students, December/January 2026-27 session", "examination",
     "The University's notice on examination forms for this session: dates, fees and steps.",
     "https://exam.du.ac.in/exam/exam/uploads/2026/09/20260901093421_c456e25a.pdf", "University notice (PDF)", (2026, 9, 1), True),
    ("12th Annual International Commerce Conference: Future Ready Commerce for Resilience and Innovation", "events",
     "The department's annual conference on 22 and 23 January 2027.", "/events/12th-aicc/", "Conference page", (2026, 8, 20), False),
    ("12th AICC call for papers: submit your abstract", "events", "Abstracts for the conference are due by 30 October 2026.",
     "https://forms.gle/PxjFdoaqwzmYHTN36", "Submit an abstract", (2026, 8, 20), False),
    ("Journal of Commerce and Business Studies, Volume 13, Issue 1 (January to June 2026)", "general",
     "The latest issue of the department's peer-reviewed journal.",
     "https://drive.google.com/file/d/1fMzZh_GONL-4Z2h28LjxbVuztKC528qr/view?usp=drive_link", "Read the issue", (2026, 7, 15), False),
    ("MBA (BA) Semester I: document verification", "admission", "Schedule and documents for verification of newly admitted MBA (BA) students.",
     "https://drive.google.com/file/d/105cBCnROh477hH3S5wBlvPEg5_hYLSgp/view?usp=drive_link", "Open the notice", (2026, 8, 5), False),
    ("MBA programme fee submission", "fees", "How and by when newly admitted MBA students submit the programme fee.",
     "https://drive.google.com/file/d/1abFnR5Ur6qBzSeVknk3KN6MwEQ8AVMPg/view?usp=drive_link", "Open the notice", (2026, 8, 10), False),
]


def _when(y, m, d, hour=11):
    return timezone.make_aware(datetime.datetime(y, m, d, hour, 0))


def seed_demo(ctx):
    if Notice.objects.exists():
        return "Notices already present"
    from modules.academics.models import Batch, Programme

    rng = random.Random(13)
    office = ctx["users"]["office"]
    for title, category, summary, link, label, day, pinned in PUBLIC:
        Notice.objects.create(title=title, category=category, summary=summary, link_url=link, link_label=label, pinned=pinned,
                              is_public=True, publish_at=_when(*day), author=office,
                              body=services.plain_to_html(summary + " The full text is in the linked document."))
    now = timezone.now()
    students = [str(p.pk) for p in Programme.objects.exclude(code="phd")]
    mba_ba_senior = [str(b.pk) for b in Batch.objects.filter(programme__code="mba-ba", label="2025-27")]
    juniors = [str(b.pk) for b in Batch.objects.filter(label="2026-28")]
    portal = [
        ("Exam forms: fill them by 16 October", "examination", "Fill the University examination form, then tick it off under Fees and exams.",
         "The University's examination form for the December/January session is open. Fill it on the University portal and pay the examination fee.\n\n"
         "Then open Fees and exams in this portal and tick “I have submitted the exam form”, so the office knows who still needs help.",
         {"programmes": students}, True, True, 2),
        ("Semester IV programme electives are open", "electives", "Rank your choices before the window closes on 5 October.",
         "Open Electives in the portal, tap the options you want in order of preference, and save. You can change your order until the window closes.",
         {"batches": mba_ba_senior}, False, False, 4),
        ("Finish your profile by 10 October", "general", "ID cards are printed only for verified profiles.",
         "Open My profile, fill in the remaining answers and upload a clear passport-size photo. The office verifies profiles in the order they arrive.",
         {"batches": juniors}, False, True, 6),
        ("Faculty meeting on Friday, 3 pm, Conference Room", "general", "Agenda: internal assessment deadlines and the conference.",
         "Items: internal assessment schedule for the odd semester, AICC committees, and hall use during examinations.",
         {"roles": ["faculty"]}, False, False, 1),
    ]
    delivered = 0
    for title, category, summary, text, audience, pinned, ack, days_ago in portal:
        notice = Notice.objects.create(title=title, category=category, summary=summary, body=services.plain_to_html(text), audience=audience,
                                       is_public=False, pinned=pinned, requires_ack=ack, publish_at=now - datetime.timedelta(days=days_ago, hours=3),
                                       author=office, link_url="", link_label="")
        delivered += services.deliver(notice, office)
        for receipt in notice.receipts.all():
            if rng.random() < 0.6:
                receipt.read_at = notice.publish_at + datetime.timedelta(hours=rng.randint(1, 30))
                if ack and rng.random() < 0.8:
                    receipt.acknowledged_at = receipt.read_at
                receipt.save(update_fields=["read_at", "acknowledged_at"])
    return f"{len(PUBLIC)} public notices, {len(portal)} portal notices to {delivered} people"
