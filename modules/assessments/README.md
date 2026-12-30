# Internal assessment

Teachers set up the parts of a course mark (class test, project, mid-term), type the marks into a grid or paste them from Excel, and release them.
The programme coordinator then locks the course. This replaces emailed spreadsheets and totals typed twice.

## Who does what

| Person | What they can do |
|---|---|
| Instructor of a class | Sets the components, enters and releases marks for that class |
| Tutor | Enters marks for that class, cannot release them |
| Programme coordinator | Reads, locks and unlocks. Never enters a mark |
| Office staff | Read released marks and download the sheet |
| The Dean | Reads released marks |
| Student | Sees a mark once it is released, and the total once the course is locked |

The full rule for every role is in the [permission matrix](../../docs/security/permission-matrix.md).

## How it works

- **A grid saves all or nothing.** One bad cell stops the save and names the student and the component.
- **A teacher can only touch their own class.** A mark for anyone else's student stops the whole save.
- **Every changed mark keeps its old and new value** in the audit log.
- **A course locks only when its weights add up to 100%.** Unlocking needs a reason, and every lock stays on record.
- **The total is scaled to 30 marks** (a setting) and rounded half up to one decimal place.

## Where to look

| File | What is in it |
|---|---|
| `rules.py` | Who may do what |
| `services.py` | Components, the grid, release, lock and totals |
| `selectors.py` | What each person may see |

**Builds on:** [core](../../core/README.md), [academics](../academics/README.md), [people](../people/README.md), [electives](../electives/README.md).

**Events:** Publishes `marks.released` and `marks.locked`.

**Demo data:** Three components for each course this term, the first two marked, with about 3% absent.

**Tests:** `python -m pytest modules/assessments`
