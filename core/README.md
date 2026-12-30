# Core

What every feature needs, written once. No feature has its own sign-in, approval or logging code.

## What is in here

| Topic | What it does | Main files |
|---|---|---|
| Accounts | Sign-in, two-step codes, passkeys, Google sign-in, recovery codes | `backends.py`, `twostep.py`, `passkeys.py`, `google_signin.py`, `recovery_codes.py` |
| Limits on guessing | Counts failed tries and locks for a while | `ratelimit.py`, `signin_guard.py` |
| Roles | Who holds which role today, for which programme | `roles.py`, `scopes.py`, `services.py` |
| Permissions | Which role opens which page | `permissions.py` |
| Approvals | One engine for documents, bookings, leave, waivers and awards | `approvals.py` |
| Audit log | Writes, chains and checks the record of who did what | `audit.py`, `audit_hash.py`, `audit_verify.py` |
| Private files | Checks uploads, and who may open each file | `files.py`, `file_access.py` |
| Encryption | Locks sensitive answers | `crypto.py`, `fields.py` |
| Personal data | Download and erasure across every module | `personal_data.py`, `personal_engine.py`, `erasure_ledger.py` |
| Background work | Emails and PDFs that wait their turn | `outbox.py`, `worker.py` |
| Leavers | Switches an account off and keeps the records | `lifecycle.py` |
| PDFs | Makes letters safely | `pdf.py` |
| Modules | The contract every feature follows, and events between them | `modules.py`, `events.py` |

## Three parts worth reading

### The approval engine (`approvals.py`)
A chain is a list of steps, and each step names a role. The engine moves a request along the chain and keeps four promises:

1. Nobody decides their own request.
2. Nobody skips a step, not even an administrator.
3. A decided request cannot be decided again.
4. A chain with no steps refuses to start. It never approves by itself.

### The audit chain (`audit_hash.py`, `audit_verify.py`)
Each entry carries the fingerprint of the one before it, so an edited entry shows. The [security page](../docs/security/README.md#the-audit-log) explains it with a picture.

```bash
python manage.py verify_audit_log
```

### The module contract (`modules.py`)
Every feature is an object with the same shape. It can offer menu entries, home page cards, search results, numbers, reports, scheduled jobs and its list of personal data. The rest of the system asks for these and needs to know nothing else about the feature.

## Useful commands

| Command | What it does |
|---|---|
| `python manage.py run_worker` | Sends waiting emails and makes waiting PDFs |
| `python manage.py run_jobs` | Runs every scheduled job once |
| `python manage.py verify_audit_log` | Checks the audit chain |
| `python manage.py retention_report` | Lists records kept longer than planned. Changes nothing |
| `python manage.py rotate_field_key` | Moves encrypted answers to a new key |
| `python manage.py seed_demo` | Loads the invented demo data |

**Tests:** `python -m pytest core`
