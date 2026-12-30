# Fees and exam forms

The University collects fees on its own portals, so this module **tracks** payments and never takes money.
Students add a payment reference and a receipt, and the office confirms it. For exams, every student gets a three-item checklist: form, fee, admit card.

## Who does what

| Person | What they can do |
|---|---|
| Student | Own fee cards, proof of payment, exam checklist |
| Office staff | Publish fees, check proofs, send reminders, ask for a waiver |
| The Dean | Reads, and decides waivers |

The full rule for every role is in the [permission matrix](../../docs/security/permission-matrix.md).

## How it works

- **A waiver needs two people.** Office staff ask, the Dean decides, and the person who asked can never approve it.
- **A fee is marked paid only with a receipt or a written reason.** Marking many at once skips those without a receipt and says how many were left.
- **Reminders go only to those who have not paid,** at most once every 20 hours.
- **Notes about a person stay out of the audit log.** The log says that a reason was given, not what it was.
- **The overview costs four queries** however many fees the term has.

## Where to look

| File | What is in it |
|---|---|
| `services.py` | Publishing fees, payments, checks, exam forms |
| `waivers.py` | The two-person waiver |
| `access.py` | Who may do what |

**Builds on:** [core](../../core/README.md), [academics](../academics/README.md), [people](../people/README.md).

**Events:** Publishes `fee.submitted`, `fee.verified` and `fee.rejected`.

**Demo data:** Placeholder amounts, marked as such on every page.

**Tests:** `python -m pytest modules/fees`
