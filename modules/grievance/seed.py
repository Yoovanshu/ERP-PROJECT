"""Demo grievances in every state (some anonymous, one overdue, one conduct complaint the office
cannot see) and research ethics applications from demo students and faculty. All fictional.

Committees: Prof. Arjun Sethi (coordinator persona) sits on the grievance committee, and both he and
Dr. Meera Iyer (faculty persona) sit on the research ethics committee, so both queues can be tried. Dr. Meera
supervises the scholars whose applications are seeded, so Prof. Sethi reviews those (nobody reviews a study they
supervise) and the demo Dean decides them. A new anonymous grievance stores no account: the person has the access code.
"""
import datetime

from django.utils import timezone

from core.refs import next_ref
from core.services import assign_role

from . import services
from .models import EthicsApplication, Grievance, GrievanceMessage

# who (persona key, "public", or a student email), anonymous, category, subject, description, status, days ago, handler replies
TICKETS = [
    ("student", False, "academic", "Internal marks for Business Analytics are not shown",
     "The internal assessment for Business Analytics was held three weeks ago. The marks are still not in the portal, and the end-semester "
     "exam is close. Other sections can already see theirs.", "in_progress", 3,
     [("committee", "Thank you. The course teacher is entering the marks this week. We will confirm here once they are released."),
      ("person", "Thank you. Could you also check the quiz marks from week 6? Those are missing too.")]),
    ("mcom", False, "infrastructure", "Projector in Room 7 flickers in every class",
     "The projector in Room 7 flickers every few minutes, so slides are hard to read from the back rows. It has been like this since the break.",
     "resolved", 12, [("committee", "The lamp has been ordered. Until it arrives, Room 7 classes can use the portable projector from the office.")]),
    ("public", True, "infrastructure", "Water cooler on the second floor not working",
     "The water cooler near the stairs on the second floor has not worked for four days. Students walk down to the ground floor between classes.",
     "open", 1, []),
    ("public-named", False, "administrative", "Fee receipt not received after paying online",
     "I paid my daughter's MBA programme fee online on the first of the month. The payment went through, but no receipt came by email, "
     "and the portal still shows the fee as unpaid.", "in_progress", 13, [("committee", "We have asked the accounts section to match your payment. Please share the transaction reference here.")]),
    ("student", True, "conduct", "Seniors pressuring first-years to pay for a party",
     "Some second-year students are asking first-year students to pay 2,000 rupees each for a party, and are making it hard for those who refuse. "
     "I do not want my name used.", "in_progress", 2,
     [("internal", "Spoke to the class representatives of both years. Meeting with the students named in the second message on Thursday."),
      ("committee", "Thank you for telling us. The committee is acting on this, and no one will learn who raised it.")]),
    ("phd", False, "administrative", "Fellowship for August not paid",
     "My fellowship for August has not reached my account. The July payment came on time.", "closed", 20,
     [("committee", "The bill was held for a missing attendance sheet. It has been sent again today.")]),
    ("faculty", False, "infrastructure", "Wi-Fi drops in the faculty rooms after 3 pm",
     "The Wi-Fi in the first-floor faculty rooms drops every afternoon, usually after 3 pm, for 10 to 20 minutes.", "in_progress", 4,
     [("committee", "The network team found an overloaded access point and will add a second one next week.")]),
    ("public-named", False, "administrative", "Original certificate not returned after verification",
     "My son's original Class XII marksheet was kept for verification in August and has not been returned.", "resolved", 25,
     [("committee", "Found in the admission file. It can be collected from the office any working day.")]),
    ("aisha.bansal@students.fcb.example", False, "examination", "Examination fee paid twice",
     "The payment page timed out, so I paid the examination fee again. My bank shows two payments of the same amount.", "open", 0, []),
]

RESOLUTIONS = {
    "Projector in Room 7 flickers in every class": "A new lamp was fitted and the projector was cleaned. The office checked it with a full class on Monday.",
    "Fellowship for August not paid": "The August fellowship was paid with the September instalment. Attendance sheets now go with the bill every month.",
    "Original certificate not returned after verification": "The marksheet was returned to the student at the office, who signed for it.",
}

PUBLIC_PEOPLE = ["Rekha Malhotra", "Sunil Arora"]


def _stamp(model, pk, when, **extra):
    model.objects.filter(pk=pk).update(created_at=when, updated_at=when, **extra)


def seed_demo(ctx):
    if Grievance.objects.exists():
        return "Grievances already present"
    from modules.people.models import Faculty, Student

    users = ctx["users"]
    committee, supervisor_reviewer, dean = users["coordinator"], users["faculty"], users["dean"]
    assign_role(committee, "grievance_committee")
    assign_role(supervisor_reviewer, "ethics_committee")
    assign_role(committee, "ethics_committee")
    reviewer = committee  # the member who takes up the seeded applications: Dr. Meera supervises those scholars
    now = timezone.now()
    public = iter(PUBLIC_PEOPLE)
    for who, anonymous, category, subject, text, status, days, replies in TICKETS:
        when = now - datetime.timedelta(days=days, hours=5)
        person = None
        if who not in ("public", "public-named"):
            person = users.get(who) or Student.objects.filter(user__email=who).first().user
        name = "" if anonymous else (person.full_name if person else next(public))
        email = "" if anonymous else (person.email if person else f"{name.split()[0].lower()}.parent@example.com")
        item = Grievance.objects.create(
            ticket_no=next_ref("GR"), access_code=services.hash_code(services.new_access_code()), submitted_by=None if anonymous else person, is_anonymous=anonymous, name=name,
            contact_email=email, category=category, subject=subject, description=text, status=status,
            due_on=services.working_days_after(when.date(), services.RESPONSE_DAYS),
            assigned_to=committee if status != "open" else None,
            resolution=RESOLUTIONS.get(subject, ""), resolved_at=when + datetime.timedelta(days=4) if status in ("resolved", "closed") else None)
        for index, (kind, body) in enumerate(replies, start=1):
            author = None if kind == "person" and (anonymous or person is None) else (person if kind == "person" else item.assigned_to or committee)
            message = GrievanceMessage.objects.create(grievance=item, author=author, body=body, internal=kind == "internal")
            _stamp(GrievanceMessage, message.pk, when + datetime.timedelta(hours=20 * index))
        _stamp(Grievance, item.pk, when)
    escalated = services.escalate_overdue()

    # Research ethics
    meera = Faculty.objects.filter(user=supervisor_reviewer).first()
    rohan = users["phd"]
    first = services.apply_for_ethics(rohan, "Financial literacy and retirement saving among gig workers in Delhi",
                                      "A survey of about 400 app-based delivery and ride-hailing workers in Delhi, followed by 20 interviews, on how they save "
                                      "for old age and whether financial literacy changes that. Participants are adults who volunteer through worker associations.",
                                      True, "Paper and phone surveys with no names on the answer sheets. Interview recordings are kept on the department's "
                                      "encrypted drive and deleted after transcription. Anonymised data is kept for five years.", supervisor=meera)
    services.decide_ethics(first, reviewer, "in_review")
    services.decide_ethics(first, dean, "approved", "Cleared. Please share the Hindi version of the consent form with the committee before interviews start.")
    scholar = Student.objects.filter(programme__code="phd").exclude(user=rohan).select_related("user").first()
    second = services.apply_for_ethics(scholar.user, "Board diversity and ESG disclosure in listed Indian firms",
                                       "A panel study of NIFTY 500 firms from 2015 to 2025 linking board gender and independence to the quality of ESG "
                                       "disclosures in annual and BRSR reports. No people take part; all data is public.", False,
                                       "Public company filings and a commercial database the department subscribes to.", supervisor=meera)
    services.decide_ethics(second, reviewer, "in_review")
    services.apply_for_ethics(committee, "How MBA students use AI tutors: a classroom survey",
                              "An anonymous survey of MBA students across the three specialisations about how they use AI tutors for coursework, "
                              "and whether it changes how they prepare for class discussion.", True,
                              "An online form with no sign-in and no names. Responses are kept on the department's drive for three years.")
    sana = users["mcom"]
    fourth = services.apply_for_ethics(sana, "Trust in UPI payments among small shopkeepers",
                                       "Interviews with 30 small shopkeepers in North Delhi markets on why they prefer or avoid UPI payments, for the M.Com "
                                       "dissertation.", True, "Interviews recorded on a phone and typed up.")
    services.decide_ethics(fourth, reviewer, "returned", "Please add how shopkeepers' names will be kept apart from their answers, where the "
                                                        "recordings will be stored and when they will be deleted. A Hindi consent form is also needed.")
    for app, days in ((first, 18), (second, 9), (fourth, 6)):
        EthicsApplication.objects.filter(pk=app.pk).update(created_at=now - datetime.timedelta(days=days))
    return f"{len(TICKETS)} grievances ({escalated} sent to the Dean as overdue), 4 ethics applications"
