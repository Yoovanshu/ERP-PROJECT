# Privacy

Designed around India's Digital Personal Data Protection Act, 2023. The wording of the notices is a draft, and a lawyer has not approved it.

## What a person can do

On one page, **My data**, anyone who signs in can:

- see what the system holds about them, in plain words
- download it
- ask for a correction or for erasure
- give or withdraw consent for each optional use
- name someone to act for them

Requests go to a data protection officer with a due date of 30 days.

## How the system knows what it holds

Each module has a file, `personal.py`, that lists its personal data: what it is, why it is held, who sees it, how long it is kept, and what happens to it on erasure.

The download and the erasure are both built from those lists. A test looks at every table and fails if a column looks personal and is not on a list. A new table cannot be added without someone deciding what happens to its data.

## What erasure does

A university has to keep some records. So erasing a person removes the person, not the record.

| Before | After |
|---|---|
| Name, email, phone, date of birth, photo | Replaced with a stand-in or emptied |
| Encrypted answers | Emptied |
| Uploaded files | Moved to a sealed folder that the site never serves |
| Messages the person wrote | Replaced by a standard sentence |
| Marks, attendance and fee amounts | Kept, no longer tied to a name |
| Issued certificates | Kept, because others may still need to check them. This is one of the points for the lawyer |

The officer sees the plan before approving it.

**Backups were the hard part.** Restoring last month's backup would bring an erased person back. So the system keeps a separate list of erasures outside the database, and applies it again after every restore.

## Students under 18

The date of birth decides this, and it is worked out fresh each time, so the flag ends on the 18th birthday. Optional uses wait for a guardian's consent.

## Asking for less

- Blood group, mother's name and disability questions are optional.
- Placement data holds totals only, never one student's offer.
- An anonymous grievance stores no name, email, account or IP address.

More detail: the [privacy module](../modules/privacy/README.md).
