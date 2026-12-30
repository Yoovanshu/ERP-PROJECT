# The 18 features

Each folder here is one feature with its own tables, rules, pages and tests. The [architecture page](../docs/architecture.md) explains how they fit together.

## Teaching and learning

| Module | What it does |
|---|---|
| [academics](academics/README.md) | Programmes, batches, courses, and the classes of this term |
| [timetable](timetable/README.md) | Builds the week, finds clashes, moves and cancels classes |
| [attendance](attendance/README.md) | Registers, check-in codes, leave, shortages |
| [assessments](assessments/README.md) | Internal marks: enter, release, lock |
| [electives](electives/README.md) | Ranked choices, placing, publishing |
| [phd](phd/README.md) | A scholar's path from registration to award |

## Office work

| Module | What it does |
|---|---|
| [people](people/README.md) | Student, faculty and staff records, imports, the public directory |
| [profiles](profiles/README.md) | Profile forms the office designs and verifies |
| [services](services/README.md) | Certificates, letters and ID cards, with a QR code to check them |
| [fees](fees/README.md) | Fee and exam form tracking, waivers |
| [analytics](analytics/README.md) | One page of live numbers from every module |

## Campus life

| Module | What it does |
|---|---|
| [spaces](spaces/README.md) | Halls, and a guarantee against double booking |
| [bookings](bookings/README.md) | Asking for a hall, with approvals |
| [notices](notices/README.md) | Public notices and targeted messages |
| [placements](placements/README.md) | Placement figures, checked by two people |
| [website](website/README.md) | The public site, edited without code |

## Rights and care

| Module | What it does |
|---|---|
| [grievance](grievance/README.md) | Complaints, anonymous if wanted, and research ethics |
| [privacy](privacy/README.md) | Seeing, correcting and erasing personal data |

## Adding a feature

```bash
python manage.py startmodule library
```

This makes a folder with the standard files. The system finds it by itself. No list has to be edited.
