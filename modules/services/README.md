# Service Desk

Every "please give me a document" request in one place: bonafide, character and no-objection letters, ID cards, library cards and duplicate receipts.
A letter is written, numbered and issued as a PDF as soon as the last person approves it.

## Who does what

| Person | What they can do |
|---|---|
| Student | Asks for a document, follows it, downloads it, shows a digital ID card |
| Office staff | Work the queue, write letter templates, print cards, withdraw a document |
| The Dean | Decides at the Dean's step, and controls which approvals a document needs |
| Anyone | Checks that a document is genuine |

The full rule for every role is in the [permission matrix](../../docs/security/permission-matrix.md).

## How it works

- **Anyone can check a document.** Each one has a QR code. A serial number alone shows nothing, because serial numbers are easy to guess.
- **A lost card stops working.** Printing a replacement withdraws the old one first.
- **PDFs are made in the background** in production, so approving a request does not hold up the page.
- **Office staff write letters, but not programs.** Templates allow a short list of words and tags. Scripts, outside links and restricted answers are refused.
- **Nobody issues their own document.**

## Where to look

| File | What is in it |
|---|---|
| `services.py` | Requests, issuing, withdrawing, cards |
| `letters.py` | The safe template engine |
| `verification.py` | The public check |
| `background.py` | PDFs made by the worker |

**Builds on:** [core](../../core/README.md), [academics](../academics/README.md), [people](../people/README.md), [profiles](../profiles/README.md).

**Events:** Publishes `service.requested`, `service.approved` and `document.issued`. Listens to `ethics.cleared` and issues the clearance letter.

**Demo data:** Requests in every state, and issued letters and ID cards for invented students.

**Tests:** `python -m pytest modules/services`
