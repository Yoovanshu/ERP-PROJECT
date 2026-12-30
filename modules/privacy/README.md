# Privacy

Lets people use their rights under India's Digital Personal Data Protection Act, 2023: see what is held about them, download it, correct it, ask for erasure, and withdraw consent.
A data protection officer works through the requests.

## Who does what

| Person | What they can do |
|---|---|
| Everyone who signs in | My data: what is held, a download, consents, requests, a nominee |
| Data protection officer | The queue of requests, never their own; publishes the privacy notice |
| Office staff | Record a guardian's consent for a student under 18 |
| Anyone | Reads the privacy notice |

The full rule for every role is in the [permission matrix](../../docs/security/permission-matrix.md).

## How it works

- **The notice has versions.** A published version is never edited. A new one is added, and everyone is asked to read it once.
- **Consent is a separate choice for each purpose,** never ticked in advance, and withdrawn in one press.
- **Each request has a due date,** 30 days by default, with a reminder a week before.
- **Erasure means making a person anonymous.** Records the university must keep stay, but no longer name anyone. The officer sees the plan before approving it.
- **Every module declares its own personal data** in a `personal.py`. A test fails if a column that looks personal is not declared.

## Where to look

| File | What is in it |
|---|---|
| `rights.py` | Requests, from asking to deciding |
| `services.py` | Notices and consent |
| `plan.py` | What an erasure would change |
| `minors.py` | Students under 18 |

**Builds on:** [core](../../core/README.md), [people](../people/README.md).

**Events:** Publishes `privacy.notice_published`, `privacy.consent_given`, `privacy.consent_withdrawn`, `privacy.request_received` and `privacy.request_decided`.

**Demo data:** One data protection officer and a draft notice. The wording is a draft and has not been approved by a lawyer.

**Tests:** `python -m pytest modules/privacy`
