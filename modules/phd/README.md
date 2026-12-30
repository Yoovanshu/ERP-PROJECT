# Doctoral programme

Each scholar sees their journey from registration to award and what is due next. Supervisors sign progress reports, and the PhD office asks everyone for a report in one step.
A public seminar appears on the website by itself.

## Who does what

| Person | What they can do |
|---|---|
| Scholar | Own journey, uploads progress reports |
| Supervisor | Signs a report off, or asks for changes |
| PhD coordinator | Asks for reports, schedules seminars and vivas, records the result |
| The Dean | Approves the award |
| Office staff | Read each scholar's status, not the reports |
| Anyone | Public seminars, with a calendar file |

The full rule for every role is in the [permission matrix](../../docs/security/permission-matrix.md).

## How it works

- **A degree needs two people.** The coordinator records the viva and the Dean approves the award. Neither the scholar nor their supervisor can approve it.
- **A coordinator cannot record the viva of their own scholar.** Another coordinator must.
- **A viva stays private until the award is approved.**
- **The calendar file is built by hand to the standard (RFC 5545).** Whatever a person typed is escaped, so a title cannot add lines of its own.

## Where to look

| File | What is in it |
|---|---|
| `services.py` | The journey, reports, scheduling |
| `awards.py` | The two-person award |
| `ics.py` | The calendar file |

**Builds on:** [core](../../core/README.md), [academics](../academics/README.md), [people](../people/README.md).

**Events:** Publishes `phd.report_submitted`, `phd.report_signed_off`, `phd.milestone_scheduled` and `phd.award_approved`.

**Demo data:** Fifteen invented scholars at different stages.

**Tests:** `python -m pytest modules/phd`
