"""The public website's starting pages. Written in our own words; facts come from the
department's published information. Creates only what is
missing and never deletes pages, so it is safe to run on a live site."""
import datetime

from wagtail.models import Page, Site
from wagtail.rich_text import RichText

from .models import (AdmissionCyclePage, AdmissionIndexPage, AdmissionStep, EventIndexPage, EventPage, HomePage,
                     JournalIndexPage, JournalIssue, SiteSettings, StandardPage)

LEDGER = [
    ("Years of teaching commerce", 60, "+"),
    ("Alumni", 15000, "+"),
    ("M.Com students", 900, "+"),
    ("MBA students", 400, "+"),
    ("Doctoral scholars", 200, "+"),
]

ABOUT = """<h3>Where we come from</h3>
<p>The Department of Commerce was established in 1967 on the Delhi School of Economics campus of the University of Delhi. In 1993 the Faculty of Commerce and Business was formed, bringing together the Department of Commerce and the Department of Financial Studies. In 2019 it was reconstituted as a single-department faculty.</p>
<p>In 2017, its Golden Jubilee year, the department reports being ranked first in India and 85th in Asia by Times Higher Education.</p>
<h3>Vision</h3>
<p>To be a centre of excellence, and to lead in commerce and business education and research.</p>
<h3>Mission</h3>
<p>To build knowledge, skills, attitudes and values through dynamic, interactive learning, so that students leave as capable professional managers.</p>"""

CONTACT = """<h3>Visit or write to us</h3>
<p>Faculty of Commerce and Business, Department of Commerce, Delhi School of Economics, University of Delhi, Delhi 110007.</p>
<ul>
<li>General enquiries: <a href="mailto:office@commerce.example">office@commerce.example</a></li>
<li>PhD admissions: <a href="mailto:phd@commerce.example">phd@commerce.example</a></li>
<li>Grievances: <a href="mailto:grievance@commerce.example">grievance@commerce.example</a></li>
<li>Journal of Commerce and Business Studies: <a href="mailto:journal@commerce.example">journal@commerce.example</a></li>
<li>This website: <a href="mailto:website@commerce.example">website@commerce.example</a></li>
</ul>
<h3>Corporate relations</h3>
<ul>
<li>M.Com: <a href="mailto:placements@commerce.example">placements@commerce.example</a></li>
<li>MBA (IB): <a href="mailto:placements@mibdu.org">placements@mibdu.org</a></li>
<li>MBA (HRD): <a href="mailto:corporate.relations@commerce.example">corporate.relations@commerce.example</a></li>
<li>MBA (BA): <a href="mailto:crt@mbadu.org">crt@mbadu.org</a></li>
</ul>"""

BCOM = """<p>The B.Com programmes are taught in the University of Delhi's colleges. The department designs their curriculum and syllabi under the Undergraduate Curriculum Framework (UGCF), sets question papers and issues guidelines to teachers.</p>
<h3>What this page holds</h3>
<ul>
<li>Syllabi for semesters 1 to 8</li>
<li>UGCF and LOCF documents, and amendments to Ordinance V</li>
<li>The multiple entry and exit scheme</li>
<li>Minutes of guideline meetings for each paper</li>
</ul>
<p>Notices for guideline meetings are published under Notices, in the category "Guideline meetings".</p>"""

JCBS = """<p>The Journal of Commerce and Business Studies (JCBS) is the department's peer-reviewed journal, published twice a year since 2013. It carries research on accounting, finance, marketing, human resources, international business and the wider economy.</p>
<p>Papers go through double-blind review, usually taking about three months. There is no publication fee. The journal follows an ethics policy aligned with COPE, including rules on disclosing the use of AI tools.</p>"""

MBA_STEPS = [
    ("announcement", "Advertisement"), ("brochure", "Admission brochure"), ("registration", "Registration on the DU MBA admission portal"),
    ("shortlist", "Shortlisted candidates for group discussion and interview"), ("interview", "Day-wise group discussion and interview schedule"),
    ("merit_list", "Merit list"), ("counselling", "First admission list, with revised and additional lists"),
    ("counselling", "Second to fifth admission lists"), ("final", "Final counselling round and seat upgradation"),
]
MCOM_STEPS = [
    ("registration", "CUET (PG) conducted by NTA"), ("registration", "Registration and preferences on DU CSAS (PG)"),
    ("counselling", "Allocation rounds"), ("final", "Acceptance, document verification and fee payment"),
]
PHD_STEPS = [
    ("announcement", "Notification on the DU PhD admission portal"), ("registration", "Online registration"),
    ("interview", "Interview schedule"), ("result", "Provisional admission list"),
]


def _child(parent, model, slug, **fields):
    existing = model.objects.child_of(parent).filter(slug=slug).first()
    if existing:
        return existing, False
    page = model(slug=slug, **fields)
    parent.add_child(instance=page)
    page.save_revision().publish()
    return page, True


def seed_pages():
    if not SiteSettings.objects.exists():
        SiteSettings.objects.create()
    home = HomePage.objects.first()
    if home is None:
        root = Page.get_first_root_node()
        home = HomePage(title="Faculty of Commerce and Business", slug="fcb-home",
                        ledger=[("line", {"label": label, "value": value, "suffix": suffix}) for label, value, suffix in LEDGER])
        root.add_child(instance=home)
        home.save_revision().publish()
    site = Site.objects.filter(is_default_site=True).first()
    if site is None:
        Site.objects.create(hostname="localhost", port=80, root_page=home, is_default_site=True, site_name="Faculty of Commerce and Business")
    elif site.root_page_id != home.id:
        site.root_page = home
        site.site_name = "Faculty of Commerce and Business"
        site.save()

    created = 0
    about, new = _child(home, StandardPage, "about", title="About the department", tone="bougainvillea",
                        intro="The Department of Commerce has taught at the Delhi School of Economics since 1967. Today it is the Faculty of Commerce and Business: two-year MBA and M.Com programmes, a doctoral school and a peer-reviewed journal.",
                        body=[("facts", {"items": [{"value": "1967", "label": "Department founded"}, {"value": "1993", "label": "Faculty formed"},
                                                    {"value": "5", "label": "Programmes"}, {"value": "37", "label": "Faculty members"}]}),
                              ("text", RichText(ABOUT)),
                              ("callout", {"tone": "marigold", "title": "Leadership", "text": RichText("<p>Dean and Head of Department: Prof. Varun Hattangadi.</p>")})])
    created += new
    _, new = _child(home, StandardPage, "contact", title="Contact", tone="sky", show_in_footer=True,
                    intro="Where to find us, and who to write to.", body=[("text", RichText(CONTACT)),
                    ("button", {"label": "Open in Maps", "url": "https://www.google.com/maps?q=28.684567,77.209242", "primary": True})])
    created += new
    _, new = _child(home, StandardPage, "undergraduate-curriculum", title="B.Com curriculum (UGCF)", tone="neem",
                    intro="The department designs the curriculum for B.Com programmes taught across University of Delhi colleges.",
                    body=[("text", RichText(BCOM))])
    created += new

    admissions, new = _child(home, AdmissionIndexPage, "admissions", title="Admissions and results",
                             intro="Every admission round as a timeline, from the first advertisement to the final list. The University runs registration and results on its own portals; each step links there.")
    created += new
    for slug, title, label, status, tone, url, steps, intro in [
        ("mba-2026-28", "MBA (IB, HRD, BA) 2026-28", "MBA (IB), MBA (HRD), MBA (BA)", "closed", "bougainvillea",
         "https://mbaadmission.uod.ac.in/index.php/site/login", MBA_STEPS, "Admissions to the three MBA programmes for the 2026-28 batch."),
        ("mcom-2026-28", "M.Com 2026-28", "M.Com", "closed", "neem", "", MCOM_STEPS,
         "Admission to the M.Com through CUET (PG) and the University's Common Seat Allocation System, CSAS (PG)."),
        ("phd-2026-27", "PhD 2026-27", "PhD in Commerce", "upcoming", "lilac", "https://admission.uod.ac.in/?Ph.D.-Admissions", PHD_STEPS,
         "Admission to the PhD programme through the University of Delhi PhD admission portal, under Ordinance VI (2023) and UGC regulations."),
    ]:
        cycle, new = _child(admissions, AdmissionCyclePage, slug, title=title, programmes_label=label, status=status, tone=tone,
                            apply_url=url, intro=intro)
        if new:
            for order, (kind, step) in enumerate(steps):
                AdmissionStep.objects.create(page=cycle, sort_order=order, kind=kind, title=step)
            cycle.save_revision().publish()
        created += new

    events, new = _child(home, EventIndexPage, "events", title="Events", intro="Conferences, symposia, workshops and the moments that bring the department together.")
    created += new
    for slug, fields in [
        ("12th-aicc", dict(title="12th Annual International Commerce Conference", kind="conference", starts_on=datetime.date(2027, 1, 22),
                           ends_on=datetime.date(2027, 1, 23), theme="Future Ready Commerce for Resilience and Innovation", featured=True,
                           venue="Delhi School of Economics", tone="bougainvillea", deadline_label="Call for papers open",
                           summary="The department's international conference returns for its twelfth edition in the Diamond Jubilee year. Researchers, teachers and students present new work on commerce, finance, management and the economy.")),
        ("symposium-global-frontiers", dict(title="Symposium on Global Frontiers in Commerce and Management Research", kind="symposium",
                                            starts_on=datetime.date(2026, 9, 11), ends_on=datetime.date(2026, 9, 11), tone="sky",
                                            summary="A symposium held with INDAM on new directions in commerce and management research.")),
        ("orientation-2026", dict(title="Orientation Programme for M.Com and MBA", kind="orientation", starts_on=datetime.date(2026, 7, 28),
                                  ends_on=datetime.date(2026, 7, 28), venue="Sir Shankar Lal Concert Hall", tone="marigold",
                                  summary="Welcoming the new M.Com and MBA (IB, HRD, BA) batches to the department.")),
    ]:
        _, new = _child(events, EventPage, slug, **fields)
        created += new

    research, new = _child(home, JournalIndexPage, "research", title="Research", issn="2322-0767",
                           intro="Doctoral research, faculty publications and the Journal of Commerce and Business Studies.",
                           body=[("text", RichText(JCBS)),
                                 ("facts", {"items": [{"value": "2322-0767", "label": "ISSN"}, {"value": "Twice a year", "label": "Published"},
                                                      {"value": "Double-blind", "label": "Peer review"}, {"value": "None", "label": "Publication fee"}]}),
                                 ("links", {"title": "Read and submit", "links": [
                                     {"label": "Past issues on the current department website", "url": "https://www.commerce.du.ac.in/research-and-publications/journal-of-commerce-business-studies-jcbs", "note": ""}
                                     ]})])
    created += new
    JournalIssue.objects.get_or_create(volume=13, issue=1, defaults={
        "period": "January to June 2026", "year": 2026, "is_latest": True,
        "url": "https://drive.google.com/file/d/1fMzZh_GONL-4Z2h28LjxbVuztKC528qr/view?usp=drive_link"})
    return f"Home page and {created} new pages"
