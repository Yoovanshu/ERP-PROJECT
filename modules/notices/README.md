# Notices

Public notices become proper web pages that can be searched and read on a phone. Targeted notices reach exactly the right people in the portal.
An important notice asks the reader to confirm, and the office sees who has not.

## Who does what

| Person | What they can do |
|---|---|
| Office staff and the Dean | Write to any audience and to the public website |
| Programme coordinator | Writes to their own programme, its batches and sections |
| Teacher | Writes to the classes they teach |
| Website editor | Edits public website notices only |
| Students and faculty | Inbox: all, unread, to confirm |

The full rule for every role is in the [permission matrix](../../docs/security/permission-matrix.md).

## How it works

- **The audience is a rule, not a list.** Programmes, batches, sections, classes, student bodies, roles or named people. The page describes it in plain words before sending.
- **An empty audience is refused.** It never quietly means everyone.
- **A notice can wait.** A scheduled job delivers it at the right time, once.
- **A role that has ended receives nothing.**

## Where to look

| File | What is in it |
|---|---|
| `services.py` | Audience, delivery, reading, confirming, reminders |
| `handlers.py` | Turns PhD events into public notices |

**Builds on:** [core](../../core/README.md), [academics](../academics/README.md), [people](../people/README.md).

**Events:** Publishes `notice.published`. Listens to `phd.milestone_scheduled` and `phd.award_approved`, so a public seminar gets its notice without being typed twice.

**Demo data:** Public announcements, plus invented portal notices.

**Tests:** `python -m pytest modules/notices`
