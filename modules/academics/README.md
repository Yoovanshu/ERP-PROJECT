# Academics

The structure everything else stands on: academic years and terms, programmes, batches, sections, the course catalogue, and the classes that run this term.
The public programme pages are drawn from the same records, so the syllabus on the website never goes out of date.

## Who does what

| Person | What they can do |
|---|---|
| Office staff | Change years, terms, batches, courses and the calendar; decide who teaches which class |
| The Dean | Reads the same pages |
| Faculty | My teaching: their classes with size and roster |
| Students | My subjects: this term's classes and teachers |
| Anyone | The public programme pages |

The full rule for every role is in the [permission matrix](../../docs/security/permission-matrix.md).

## How it works

- **One step creates a term's classes.** `create_offerings_from_structure` offers each section its mandatory courses. It is safe to run twice.
- **Finished batches move to alumni together.** A preview shows who is affected before anything changes.
- **"Who teaches this class?" has one answer.** It lives in `access.py`, and marks, attendance, timetable and electives all ask it. Giving or taking a class changes a teacher's rights the same day.
- **Taking a teacher off a class ends the assignment, it does not delete it.** The row gets an end date, so the history stays.
- **Lists stay fast.** Rosters for many classes are read in three queries, however many classes there are.

## Where to look

| File | What is in it |
|---|---|
| `services.py` | Current term, offerings, promotion, teacher assignment |
| `access.py` | Who teaches or coordinates what |
| `selectors.py` | Read-only queries used across the project |

**Builds on:** [core](../../core/README.md).

**Events:** None. Other modules read from it directly.

**Demo data:** Five programmes, 194 courses and the programme structure from the published syllabi, plus an invented academic year with invented teachers.

**Tests:** `python -m pytest modules/academics`
