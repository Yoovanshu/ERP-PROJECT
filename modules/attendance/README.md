# Attendance

Registers for the dated classes that the timetable creates. Everyone starts as present and the teacher taps the few who are not.
Students see a percentage for each subject, and what it means: "you can miss 3 more" or "attend the next 4".

## Who does what

| Person | What they can do |
|---|---|
| Teacher of the class | Marks the register and corrects it for 72 hours |
| Programme coordinator | Reopens one register for a limited time, with a reason; decides leave requests |
| Office staff | Read summaries and shortage lists, and download the exam eligibility list |
| The Dean | Reads the same summaries |
| Student | Own attendance, class code check-in, leave requests |

The full rule for every role is in the [permission matrix](../../docs/security/permission-matrix.md).

## How it works

- **Check-in with a class code.** Four digits on the projector, replaced every 20 seconds and valid for 60. Five wrong tries lock the student out for ten minutes. A code works only around class time.
- **Approved leave marks the classes by itself,** as on duty or medical.
- **Percentages round down,** so 74.6% never shows as 75%.
- **A late correction leaves a trace.** After the first save, every changed mark is logged with its old and new value.
- **The shortage page reads every rule in one query.** It once needed 1,400, and a test now stops that coming back.

### The arithmetic

To stay at a minimum share *m* after attending *a* of *h* classes:

- classes that can still be missed = floor(*a* / *m* - *h*)
- classes to attend in a row = ceil((*m* x *h* - *a*) / (1 - *m*))

With 20 attended out of 24 and a 75% rule, a student can miss 2 more: 20 / 0.75 - 24 = 2.67, rounded down.

## Where to look

| File | What is in it |
|---|---|
| `registers.py` | Who may edit a register, saving and reopening it |
| `services.py` | Standing, class codes, leave, shortages |
| `rules.py` | Who may do what |

**Builds on:** [core](../../core/README.md), [academics](../academics/README.md), [people](../people/README.md), [timetable](../timetable/README.md), [electives](../electives/README.md).

**Events:** Publishes `attendance.marked`, `leave.requested` and `leave.approved`.

**Demo data:** Registers for the classes held so far, with a few students below the line.

**Tests:** `python -m pytest modules/attendance`
