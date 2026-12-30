# Halls and rooms

The halls, and one table that records every use of them: classes, bookings, exams and maintenance. A hall can never be given to two things at once.
A public board shows what is on now and next.

## Who does what

| Person | What they can do |
|---|---|
| Office staff | Add and edit halls, block dates |
| The Dean | Reads |
| Anyone | The live board and the list of halls |

The full rule for every role is in the [permission matrix](../../docs/security/permission-matrix.md).

## How it works

- **Every use goes through one function, `reserve`.** It locks the hall, checks for a clash, and either records the use or refuses with a message naming the clash.
- **The database checks as well.** On PostgreSQL an exclusion constraint refuses two overlapping uses, whatever the code does.
- **Back-to-back is fine.** A class ending at 11:00 and one starting at 11:00 do not clash.
- **The public board shows confirmed uses only.** A request still waiting is not public.
- **Released slots stay on record** and are never deleted.

## Where to look

| File | What is in it |
|---|---|
| `services.py` | Reserve, release, move, find free halls |
| `selectors.py` | Day grid, live board |

**Builds on:** [core](../../core/README.md).

**Events:** Publishes `hall.reserved` and `hall.released`.

**Demo data:** Nine invented halls: six classrooms, a seminar room, a computer lab and a conference room.

**Tests:** `python -m pytest modules/spaces`
