# Timetable

Builds a weekly timetable as a draft, checks it for clashes and publishes it. Publishing creates a dated class for every week of the term, skips holidays, and books the hall.
Teachers then move or cancel their own classes, and students are told at once.

## Who does what

| Person | What they can do |
|---|---|
| Office staff | Every draft, automatic filling, publishing, any class |
| Programme coordinator | Drafts for their own programmes. Cannot publish |
| Teacher | Moves or cancels their own classes, adds an extra one |
| The Dean | Reads |
| Student | My timetable and a list of changes |
| Anyone | The public week, by section or hall |

The full rule for every role is in the [permission matrix](../../docs/security/permission-matrix.md).

## How it works

- **It explains a clash.** The same teacher, hall, section or students twice, or a hall that is too small, is listed in words.
- **It can fill a term by itself.** Two classes a week for each group, on different days, in the same hall where possible.
- **Publishing a new version replaces only future classes.** The past stays as it was.
- **A teacher moving a class gets suggestions** of times when the students, the teacher and a big enough hall are all free.

### How the automatic filling works
It is a rule-based (greedy) method. It places one class at a time in the best free slot and does not search every combination.
With 70 groups meeting twice a week there are 140 classes to place, in 22 weekly periods and 8 teaching halls.

Measured on Tuesday, 22 December 2026, over 40 runs in different orders:

| Classes placed | Runs |
|---|---|
| All 140 | 34 |
| 139 | 4 |
| 138 | 2 |

One run took about 0.3 seconds. When something does not fit, the page says how many groups are left, and the office places them by hand.

## Where to look

| File | What is in it |
|---|---|
| `services.py` | Drafts, clash checks, publishing |
| `autofill.py` | Automatic filling |
| `classes.py` | Moving, cancelling and adding one class |
| `rules.py` | Who may do what |

**Builds on:** [core](../../core/README.md), [academics](../academics/README.md), [people](../people/README.md), [spaces](../spaces/README.md).

**Events:** Publishes `timetable.published`, `session.rescheduled`, `session.cancelled` and `session.added`.

**Demo data:** One published version for the odd semester, with one class moved and one cancelled.

**Tests:** `python -m pytest modules/timetable`
