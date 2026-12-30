# People

Students, faculty and staff, and the public faculty directory. The office imports a whole batch from a CSV or Excel file and sees every row checked before anything is saved.
At the other end, graduates' accounts are switched off after a notice period.

## Who does what

| Person | What they can do |
|---|---|
| Office staff | Import, edit, change a student's status, send sign-in links |
| The Dean | Reads records and can send a sign-in link |
| Programme coordinator | A short record of the students in their programmes, without contact details |
| Faculty | Edit their own public profile |
| Anyone | The public faculty directory |

The full rule for every role is in the [permission matrix](../../docs/security/permission-matrix.md).

## How it works

- **Import is preview, then confirm.** Each row shows its problem in plain words. The good rows are saved together or not at all.
- **Sign-in links are queued,** so inviting a thousand people does not hold up a page.
- **The office cannot take over a teacher's login.** A sign-in email changes only when a second person approves it and the new address confirms it.
- **Graduates get 14 days' notice** before their account is switched off, 90 days after graduating. Every record is kept.
- **Opening a student's contact details is logged.**

## Where to look

| File | What is in it |
|---|---|
| `services.py` | Import, status changes, account links |
| `onboarding.py` | Faculty import and batch invitations |
| `graduates.py` | Switching off graduates' accounts |
| `rules.py` | Who may do what, dates of birth |

**Builds on:** [core](../../core/README.md), [academics](../academics/README.md).

**Events:** Listens to `account.email_changed`, so the directory record follows the account.

**Demo data:** Every person is invented, including the directory.

**Tests:** `python -m pytest modules/people`
