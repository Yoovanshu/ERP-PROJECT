# Profile Builder

The office designs the student profile form in the portal, without code. Students fill it in, and the office checks it.
Certificates and ID cards are then printed from verified data.

## Who does what

| Person | What they can do |
|---|---|
| Student | Fills in and submits the form, asks for a later change |
| Office staff | Design forms, verify profiles, open restricted answers with a reason |
| The Dean | Designs forms and reads profiles, but never restricted answers |

The full rule for every role is in the [permission matrix](../../docs/security/permission-matrix.md).

## How it works

- **Forms have versions.** A published form cannot change. A new version carries the old answers forward.
- **Questions appear only when they apply,** by type of student or by an earlier answer.
- **Sensitive answers are encrypted** (category, disability, Aadhaar, bank details). Each look needs a written reason, which is logged.
- **Exporting restricted answers tells the Dean.**
- **Making a question restricted later also protects old answers.** They move into the encrypted store, copies in the history included.
- **A photo cannot be changed by typing.** It has to be uploaded, checked, and owned by the student.

## Where to look

| File | What is in it |
|---|---|
| `services.py` | Choosing the form, saving, submitting, verifying |
| `restricted.py` | Encrypted answers and who may read them |
| `patterns.py` | Refuses text patterns that could stall the server |
| `selectors.py` | What other modules may read |

**Builds on:** [core](../../core/README.md), [academics](../academics/README.md), [people](../people/README.md), [privacy](../privacy/README.md).

**Events:** Publishes `profile.submitted`, `profile.verified` and `profile.returned`.

**Demo data:** One form for each type of student, and profiles in every state.

**Tests:** `python -m pytest modules/profiles`
