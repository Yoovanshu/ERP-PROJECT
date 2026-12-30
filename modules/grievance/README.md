# Grievances and research ethics

Anyone can raise a grievance, with a name or anonymously, and follow it with a ticket number and an access code. The promise is an answer within 7 working days. If that is missed, the Dean is told automatically.
The same module handles research ethics applications.

## Who does what

| Person | What they can do |
|---|---|
| Anyone | Raises a grievance and follows it with a ticket and code |
| Grievance committee | Answers every grievance, including conduct complaints |
| Office staff | See general grievances and pass them on. Never see conduct complaints |
| The Dean | Reads, and acts once a case is overdue |
| Ethics committee | Reviews applications |
| The Dean, for ethics | Clears or does not clear a study, after the committee took it up |

The full rule for every role is in the [permission matrix](../../docs/security/permission-matrix.md).

## How it works

- **Anonymous means anonymous.** No name, email, account or IP address is stored. Not even the session keeps a link.
- **The access code is stored as a hash,** the way passwords are. A copy of the database shows nothing that can be typed in.
- **The code is shown once.** A shared computer forgets an open ticket after 15 minutes without use.
- **Nobody handles their own case.**
- **A cleared study gets its letter by itself.** This module publishes an event, and the Service Desk issues a numbered letter.

## Where to look

| File | What is in it |
|---|---|
| `services.py` | Who sees what, the life of a case, ethics decisions |
| `tracking.py` | The ticket a device has open |
| `handlers.py` | Who may open an attachment |

**Builds on:** [core](../../core/README.md), [people](../people/README.md).

**Events:** Publishes `grievance.submitted`, `grievance.resolved`, `ethics.submitted` and `ethics.cleared`.

**Demo data:** Nine invented grievances and four ethics applications, in every state.

**Tests:** `python -m pytest modules/grievance`
