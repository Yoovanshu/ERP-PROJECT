# Security

The system will hold marks, fees, grievances and identity details. This page explains how they are protected, in plain words.

## Signing in

| Protection | How it works |
|---|---|
| Two-step sign-in | A password, then a six-digit code from a phone. Required for staff on a real server. Each code works once |
| Passkeys | An optional way in with a fingerprint, face or device PIN |
| Google sign-in | For university accounts, if the university turns it on. It never creates an account |
| Guessing is limited | Ten wrong passwords in 15 minutes lock password sign-in for that account for 15 minutes. Codes and reset links have their own limits |
| Lost phone | Ten single-use recovery codes. Without them, a second person has to approve a reset |
| Sessions end | After 2 hours without use, or 30 minutes for staff, and always after 12 hours. A warning appears first |
| No shared secrets | Staff never set or see someone else's password. People choose their own from an emailed link |

The lock stops only the password. Otherwise a stranger could lock the Dean out on purpose by typing wrong passwords.

## Who may do what

There are 14 roles. The [permission matrix](permission-matrix.md) lists each role against each kind of data. It is a document and also a test: the test suite reads the table and checks the code against it.

The main rules:

1. Nobody approves their own request.
2. The administrator runs the system and reads no private records.
3. A role can be limited to one programme and can end on a date. After that date it gives nothing.
4. Nobody can give a role to themselves.
5. Acts that are hard to undo need two people.

## Private files

Receipts, medical letters and reports are never at a public address. Each kind has its own rule for who may open it:

| File | Who can open it, besides the owner |
|---|---|
| Fee receipt | Office staff |
| Leave evidence | Office staff and the coordinator of that student's programme |
| PhD progress report | The scholar's supervisors and the PhD coordinator. Not the office |
| Conduct complaint attachment | The grievance committee and the Dean. Not the office |

Each time someone other than the owner opens a private file, it is logged.

## The audit log

Each entry holds a fingerprint (a SHA-256 hash) made from its own content and the fingerprint before it:

```
entry 1 ──► hash A
entry 2 + hash A ──► hash B
entry 3 + hash B ──► hash C
```

If someone edits entry 2, hash B no longer matches, and neither does anything after it. A daily job checks the chain.
In PostgreSQL a trigger also refuses to change or delete an entry.

**The limit:** a person who controls the database server itself could rebuild the whole chain. A daily marker is written to the server's own log, outside the database, so that this can be noticed.

Passwords, private answers and written reasons never go into the log.

## Encryption

Category, disability, Aadhaar and bank answers are encrypted in the database, and so are the secrets behind two-step codes. A stolen copy of the database does not show them without the key, which is kept somewhere else.

## Protecting the pages

- A strict content security policy: only the site's own scripts run.
- Uploads are checked by what the file really contains, not by its name. Pictures lose their location data.
- The PDF maker cannot fetch anything from the internet or read other files on the server.
- Excel downloads neutralise cells that could run as formulas.
- Outside packages are scanned for known weaknesses. An exception needs a written reason and an end date.

## What has not been done

The project has been reviewed internally, but **no outside company has tested it**. That should happen before real data goes in.
