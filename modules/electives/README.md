# Electives

Replaces the online forms used to choose electives. Students rank their choices, the coordinator places everyone with one click, and publishing puts each student in the right class.
The elective then appears in their timetable, attendance and marks at once.

## Who does what

| Person | What they can do |
|---|---|
| Student | Ranks choices and sees the result once published |
| Programme coordinator | Runs the windows of their own programmes |
| Office staff | Run every window, including electives shared between programmes |
| The Dean | Reads |

The full rule for every role is in the [permission matrix](../../docs/security/permission-matrix.md).

## How it works

- **Choices are placed in rounds.** Everyone's first choice, then the second, and so on.
- **A full course goes to the earlier request.** This is the only rule, and the page says so in plain words.
- **A student who ranked nothing** is placed where there is most room.
- **Moves by hand are kept** when the placing is run again, and are written to the audit log.
- **Results stay private until published,** in the student's own data download as well.

### An example

Three students rank two courses. Course A has one seat, course B has two.

| Student | Sent at | First choice | Second choice | Gets |
|---|---|---|---|---|
| Asha | 10:05 | A | B | A |
| Ravi | 10:20 | A | B | B, because A was full |
| Meena | 09:50 | B | A | B |

## Where to look

| File | What is in it |
|---|---|
| `windows.py` | Creating, opening and closing a window |
| `services.py` | Preferences, placing, moving, publishing |
| `rules.py` | Who may do what |

**Builds on:** [core](../../core/README.md), [academics](../academics/README.md), [people](../people/README.md).

**Events:** Publishes `electives.published`.

**Demo data:** One set already published, one open for ranking, one closed and ready to place.

**Tests:** `python -m pytest modules/electives`
