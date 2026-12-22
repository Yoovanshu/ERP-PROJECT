# Permission matrix

Who may see and change what in FCB Digital Campus: every role against every kind of data and action. This page is the rule; the code
follows it and the tests in `core/tests/test_permission_matrix.py` check it.
If the code and this page disagree, the code is wrong: fix it, or change this page on purpose.

## Principles
1. Least privilege: each role sees and changes only what its job needs.
2. Data has an owner. The owner's role writes it; others read only what their job needs, often as summaries.
3. The platform admin (super_admin) runs accounts and settings. It never reads private personal data, never acts in a portal on
   someone's behalf, never approves anything, never opens private files. The one exception to "never approves anything": two-step
   resets and sign-in email changes for other people, which a Dean or the platform admin approves (never their own, never one they asked for).
4. Nobody grants or ends their own roles. Nobody sets another person's password. There is no "sign in as" anywhere (the demo one-click
   sign-in exists only when DEMO_MODE is on, never in production, and only for the ten persona cards).
5. Nobody approves their own request. Approval chains skip nobody (no superuser bypass). A request that is no longer waiting (decided, sent back,
   cancelled, lapsed) cannot be decided again, and a decision is made on the request as it stands in the database at that moment, so two people
   deciding at once cannot both count (`core.approvals.decide`).
6. Two people for acts that are hard to undo or that move money or public figures: fee waiver, award of a PhD, publishing placement
   figures, granting privileged roles (made by one, told to the other), restricted data export (made by office, Dean told), two-step
   resets and sign-in email changes (asked for by the person or by office staff, approved by a Dean or the platform admin who is neither the person nor the one who asked).
7. Every sensitive action and every view of restricted data writes the audit log, with before and after values for changes (never a reason, a note or a
   plain profile answer: the row says one was given). The application and its users, the admin included, cannot change or delete the audit log (the database refuses); the holders of the database's own owner login can, and tampering is then detectable.
   Rows about conduct complaints, ethics applications, rights requests, nominees and consents are kept, but only the roles that may read those records are
   shown them (`core/audit_access.py`).
8. A role only counts while it is valid (dates). Notifications follow the same rule.
9. The data protection officer (DPDP Act 2023) reads the data inventory and the retention reviews and approves anonymising a
   person. The officer gets no general access to student records, marks, restricted fields or private files: only what one specific
   request needs ("per request"), through the privacy module, with a reason, in the audit log. The officer never anonymises their own
   account, and the last active super admin cannot be anonymised. The role is a sensitive one: the Dean or the platform admin gives it. The role needs two-step
   sign-in like office staff (`core.permissions.needs_two_step`).

## Roles (columns)
V visitor, S student, OB office bearer (scoped to a body), F faculty (teacher of their own groups), PC programme coordinator (scoped to programmes),
PhC PhD coordinator, FA faculty advisor (scoped to a body), GC grievance committee, EC ethics committee, O office staff, D Dean,
WE website editor, A super admin (platform admin), DPO data protection officer.

Portals: student (S), faculty (F), office (O, D), admin console (A). A super admin no longer opens the office portal.

## Codes
R read, W create or change, Ap approve or decide, own = only their own, scope = only within their scope, grp = only groups they teach,
sum = summaries and counts only (no named individual's detail unless listed), rel = only after release, req = needs a written reason and is audited,
2p = second person required, n = told by notification, - = none.

## Matrix
| Data or action | V | S | OB | F | PC | PhC | FA | GC | EC | O | D | WE | A | DPO |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Public website pages, notices, faculty directory, placements (published) | R | R | R | R | R | R | R | R | R | R | R | R,W | R | R |
| Faculty and staff directory records (internal list and edit) | - | - | - | own W (public profile page) | - | - | - | - | - | W (a linked record's email is read-only) | R | W public fields (never the email, the account link or the Dean flag) | - | - |
| Website editor `/cms/` (pages, images, documents) | - | - | - | - | - | - | - | - | - | - | - | W | W (2FA) | - |
| Brand and media settings and videos (logos, colours, fonts, home page pictures, home page video and gallery, section banners; videos in Snippets; `/cms/`; every change audited) | - | - | - | - | - | - | - | - | - | - | - | W | W (2FA) | - |
| Student master record (non-restricted fields) | - | own R, W via correction request | own | grp R (name, roll, programme) | scope R | scholars R | - | - | - | R, W, verify | R | - | - | - (per request only: what one rights request needs, through the privacy module, audited) |
| Coordinator student list (short record, own programme only) | - | - | - | - | scope R (short record: no contact details) | - | - | - | - | R (full record) | R (full record) | - | - | - |
| Restricted fields (category, disability, Aadhaar, bank) | - | own R, W | own | - | - | - | - | - | - | R req, audited; export req + D n | - | - | - | - (never read by the officer; they are in the person's own download) |
| Profile Builder forms (design) | - | - | - | - | - | - | - | - | - | W (cannot un-restrict a field with answers) | W | - | - | - |
| Attendance registers (mark, edit inside window) | - | own R | own R | grp W | scope: unlock a register for the teacher (time-limited), not mark | - | - | - | - | sum R, named shortage lists (screen and Excel) | sum R, named shortage lists on screen (no Excel) | - | - | - |
| Leave requests | - | own W | own W | - | scope Ap | - | - | - | - | R | R | - | - | - |
| Marks (enter, release) | - | own rel R | own rel R | grp W, release grp | scope lock or unlock (not enter); R scope | - | - | - | - | rel R, export | rel R, sum | - | - | - (per request only, as for the student master record) |
| Assessment components | - | own R | own R | W for offerings they teach | scope R | - | - | - | - | R | R | - | - | - |
| Elective windows and allocation | - | own preferences W | own | - | scope W | - | - | - | - | W | R | - | - | - |
| Timetable drafts | - | - | - | - | scope W | - | - | - | - | W, publish | R | - | - | - |
| Published timetable and classes | - | own R | own R | own R; move or cancel own class | scope R | - | - | - | - | W | R | - | - | - |
| Timetable: move or cancel one class | - | - | - | own class | - | - | - | - | - | W any class | - | - | - | - |
| Academic structure (years, terms, batches, promotion, teacher assignment) | - | - | - | - | - | - | - | - | - | W | R | - | - | - |
| Course catalogue and academic calendar | - | - | - | - | - | - | - | - | - | W | R | - | - | - |
| Halls and hall requests | - | - | own body W | own W | own W | - | scope Ap | - | - | W, Ap (not own request) | Ap | - | - | - |
| Service desk requests (bonafide, cards) | - | own W | own W | - | - | - | - | - | - | R, Ap, issue (not own request) | Ap at Dean step | - | - | - |
| Letter templates, service types | - | - | - | - | - | - | - | - | - | W templates | W approval chain and auto-issue of a type | - | - | - |
| Issued documents, revoke | - | own R | own R | - | - | - | - | - | - | revoke req (reason never public) | R | - | - | - |
| Fee schedules and records | - | own R, upload proof | own | - | - | - | - | - | - | W, verify (proof or reason) | R | - | - | - |
| Fee waiver | - | - | - | - | - | - | - | - | - | request | Ap (2p) | - | - | - |
| Grievances (general) | public form, own W | own W | own W | own W | own W | own W | own W | R, W, decide | - | R (non-conduct), route | R, escalation | - | - | - (per request only, as for the student master record) |
| Grievances (conduct) | own W | own W | own W | own W | own W | own W | own W | R, W, decide | - | - | R | - | - | - |
| Anonymous grievance submitter | - | - | - | - | - | - | - | never stored | - | - | - | - | - | - |
| Ethics applications | - | own W | own | own W | - | - | - | - | R, review | - | Ap decision | - | - | - |
| PhD journey and progress reports | - | own (scholar) W | - | supervisor R, sign-off of own scholars | - | R all, sign-off, schedule | - | - | - | R status | R status | - | - | - |
| PhD award (viva held) | - | - | - | - | - | record (not as the scholar's supervisor) | - | - | - | - | Ap (2p) | - | - | - |
| Placement figures | published R | R | R | R | R | R | R | R | R | W draft, Ap publish (2p: another member of the office, never their own draft) | Ap publish (2p: not the drafter) | - | - | - |
| Portal notices | - | own R | own R | own R; send to own groups | scope send | - | - | - | - | W send | W send | - | - | - |
| Reports and analytics | - | - | - | - | scope sum | - | - | - | - | sum, tables, Excel of every table | all sum, Programmes at a glance, tables on screen, Excel of tables of figures only (a table that names people is not downloaded) | - | - | - |
| Private files | - | own | own | per module rule | per module rule | per module rule | per module rule | grievance files | ethics files | per module rule (not grievance, not ethics) | per module rule | - | - | - (per request only, as for the student master record; a sealed file is opened by nobody) |
| Accounts: invite S, F, OB, FA | - | - | - | - | - | - | - | - | - | W (never self) | W | - | W | - |
| Accounts: grant sensitive roles (PC, PhC, GC, EC, WE, DPO) | - | - | - | - | - | - | - | - | - | - | W (not self), A n | - | W (not self), D n | - |
| Accounts: grant privileged roles (O, D, A) | - | - | - | - | - | - | - | - | - | - | - | - | W (not self), all D and A n, person n | - |
| Accounts: switch off or on | - | - | - | - | - | - | - | - | - | accounts with no sensitive or privileged role (not self) | also accounts with sensitive roles, and office staff; not a Dean or A (not self) | - | anyone but self and the last active A | - |
| Accounts: resend sign-in link (to the person's own email only; shown on screen only in DEMO_MODE) | - | - | - | - | - | - | - | - | - | same as switch off | same as switch off | - | anyone but self (use "Forgot your password?") | - |
| Accounts: bulk onboarding (CSV of new students or faculty, invites sent in the background) | - | - | - | - | - | - | - | - | - | W (the CSV imports and the New academic year page; they write student and directory records; ordinary roles only) | - (no CSV import: it writes student and directory records; invites one person at a time in Settings, People and roles) | - | - (no CSV import: it writes student and directory records; invites one person at a time in Settings, People and roles) | - |
| Accounts: offboard a leaver (switch off, end roles, keep history) | - | - | - | - | - | - | - | - | - | same as switch off | same as switch off | - | same as switch off | - |
| Accounts: reset someone's two-step sign-in (lost phone) | - | own request | own request | own request | own request | own request | own request | own request | own request | request for others, never approve | Ap (not own request) | - | Ap (not own request) | - |
| Accounts: change someone's sign-in email | - | own request | own request | own request | own request | own request | own request | own request | own request | request for others, never approve | Ap (not own request) | - | Ap (not own request) | - |
| Accounts: recovery codes (own only) | - | own W (shown once; the password or a current code is asked again) | own W | own W | own W | own W | own W | own W | own W | own W | own W | own W | own W | - |
| Accounts: passkeys (own only, optional) | - | own W (optional) | own W (optional) | own W (optional) | own W (optional) | own W (optional) | own W (optional) | own W (optional) | own W (optional) | own W (optional; the six-digit code stays) | own W (optional; the six-digit code stays) | own W (optional; the six-digit code stays) | own W (optional; the six-digit code stays) | - |
| Accounts: Google sign-in (own existing account only) | - (it never creates an account) | own | own | own | own | own | own | own | own | own (first step only) | own (first step only) | own (first step only) | own (first step only) | - |
| Accounts: set a password for someone else | - | - | - | - | - | - | - | - | - | - | - | - | - (nobody, ever) | - |
| Accounts: sign in as someone else | - | - | - | - | - | - | - | - | - | - | - | - | - (nobody, ever) | - |
| Module switches | - | - | - | - | - | - | - | - | - | - | - | - | W | - |
| Approval chains | - | - | - | - | - | - | - | - | - | R | W (A n) | - | R | - |
| Audit log | - | - | - | - | - | - | - | - | - | R (not grievance, ethics, rights-request, nominee or consent rows) | R (not rights-request, nominee or consent rows) | - | R (read only; nobody writes or deletes; not grievance, ethics, rights-request, nominee or consent rows) | - |
| My data and rights requests (own) (the page `/portal/my-data/`: what is held, download, consents, requests, nominee) | - (the contact in the privacy notice) | own R, W | own R, W | own R, W | own R, W | own R, W | own R, W | own R, W | own R, W | own R, W | own R, W | - (no portal; the contact in the privacy notice) | own R, W | own R, W (never decides their own request) |
| Rights request queue (DPO) (requests from people about their own data, with due dates, the erasure plan, a new notice version, the list of students under 18) | - | - | - | - | - | - | - | - | - | - | - | - | - | R, W, Ap (not a request about the officer: another officer decides it; the Dean is told when restricted answers or a PhD record are anonymised) |
| Guardian consent for a student under 18 (the office records it; the student can always withdraw) | - | own R, W (withdraw only) | - | - | - | - | - | - | - | R, W (looks at the documents, never copies them) | - | - | - | - |
| Data inventory, retention schedule and retention reviews (core/retention.py; the list of records past their period) | - | - | - | - | - | - | - | - | - | - | R | - | - | R, Ap (decides what to do with each review; a review itself changes nothing) |
| Personal data: anonymise one person in every module (erasure keeps every row; the audit log is left as it is) | - | - | - | - | - | - | - | - | - | - | - | - | - | Ap (a reason is written; never their own account; the last active super admin is refused; audited) |
| `/django-admin/` | - | - | - | - | - | - | - | - | - | - | - | - | off in production; superuser with 2FA when on; no passwords, no private tables; approval chains read-only | - |

## Private files in detail
Who may open each kind of uploaded or generated file. The owner (the person it belongs to) always may. Every open by anyone else is
written to the audit log.

| File kind | Others who may open it |
|---|---|
| Fee payment proof | office staff |
| Issued document (letter, card) | office staff, the Dean |
| Profile files, including restricted ones | office staff |
| Profile photo | office staff, a teacher teaching that student this term, the programme coordinator of the student's programme |
| Leave evidence | office staff, the programme coordinator of the student's programme |
| Event report photo | office staff, the faculty advisor of that student body |
| PhD progress report | the scholar's supervisors, the PhD coordinator (not the office) |
| Grievance attachment, general case | the grievance committee, office staff, the Dean |
| Grievance attachment, conduct case | the grievance committee, the Dean (not the office) |
| Anonymous grievance attachment | as its case type; it has no owner, so nothing points back to the sender |
| Ethics document | the ethics committee, the Dean, the named supervisor (not the office) |
| Anything else | the owner only |

The Dean reads fee, leave and event records but not the proof files behind them (need to know). The super admin opens no private file.

## Notes for implementation
- `OFFICE_ROLES = {office_staff, dean}`. A new `admin` portal for `super_admin` holds Settings: people and roles, modules, approval chains (read),
  audit log. Office and Dean keep the Settings pages they need (people for S and F, approval chains for the Dean, audit log).
- A Django superuser still counts as `super_admin` (so `createsuperuser` makes the first admin), but nothing else: no approval bypass, no office portal.
- Every module's private file access becomes an explicit `files.access_rule`; the blanket "office opens every file" goes.
- Approvals: `can_act` is false for the person who made the request (and for the student the request is about).
- A shared helper returns the people who hold a role now (dates honoured), for notifications and handler lists.
- Marks and attendance changes record old and new values per student in the audit `changes` field.
- Unlocking marks keeps the lock row (an `unlocked_at` and `unlocked_by`), never deletes it.
- Revocation reasons are internal; `/verify/` says only "withdrawn".
- Public campus board shows only approved bookings.
- Helpers that act only on a person's own session have no row: sign out on all other devices (`/accounts/sessions/end-others/`) and "Stay signed in" (`POST /accounts/session/extend/`). Any signed-in person may use them for their own session and nobody else's, and the second one only restarts the silence timer (never the 12-hour limit). The public information pages (`/accessibility/`, `/sitemap/`, `/terms/`, `/copyright/`) fall under the first row of the matrix, "Public website pages".

## How the tests check this
The tests read this page: they take the role columns and the cells from the table above, so a change here changes what the tests expect.
- `core/tests/test_permission_matrix.py`: a guard that every role key is a column of this page and in exactly one tier of `core/roles.py`
  (the role `class_rep` has no rights of its own and counts as a student), that every role the code mentions is known, and the walk through
  each of the ten demo personas on a seeded demo world (every sidebar page opens, every kind of link shown on those pages opens, every
  notification link opens for the person it was sent to, and the platform admin is refused on every office page).
- `core/tests/test_matrix_pages.py`: for every portal, every address in each person's sidebar opens for that person, and every address in
  any person's sidebar, and one detail page of each kind, is refused (403, or the sign-in page for a visitor) to each person whose columns
  say "-" for its row. Quick-find offers only pages that open for the person. The table that maps an address to a row of this page is in
  that file; a sidebar address without a row fails the test.
- `core/tests/test_matrix_actions_teaching.py`, `core/tests/test_matrix_actions_office.py`, `core/tests/test_matrix_actions_cases.py` and
  `core/tests/test_matrix_actions_platform.py`: one short test for each row with W, Ap, own, grp, scope or 2p. The right person succeeds and
  each kind of wrong person is refused. The platform file also checks each kind of private file against the table above.
- `core/tests/matrix_world.py` and `core/tests/matrix_files.py`: the one person for each column (and people whose role has ended) and the
  files and records that these tests share.

Other tests that check rules on this page: `core/tests/test_file_access.py` (each kind of private file, with its audit row),
`core/tests/test_file_links.py` (a page never links to a file the viewer cannot open) and `modules/profiles/tests/test_photo_access.py`
(a programme coordinator also opens the profile photo of a student in their own programme, so the photos on their registers load).
