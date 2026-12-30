# ERP Project: a digital campus for a university faculty

One web application that replaces the paper forms, spreadsheets and separate websites of a university department.
It has a public website and four portals (student, faculty, office and administrator) behind a single login.

Built for the Faculty of Commerce and Business, Delhi School of Economics, University of Delhi, as a department intern project.

![The office home page: what needs attention, the service desk and profiles to verify](docs/images/office-portal.png)

**Read more:** [Project overview](docs/overview.md) | [Architecture](docs/architecture.md) | [Key decisions](docs/decisions.md) | [Security](docs/security/README.md) | [Testing and results](docs/testing.md) | [The 18 features](modules/README.md)

## At a glance

| | |
|---|---|
| Features | 18 modules, 14 roles, 4 portals and a public website |
| Tests | 3,566, run on every change |
| Load test | About 250 people at once on a 4-processor machine, 60,290 requests with no errors |
| Speed work | Database queries across 241 pages cut from 21,337 to 6,634 |
| Status | Built and tested with invented data. Not live |

## What it does

| Area | What people can do |
|---|---|
| Public website | Programmes, faculty pages, admissions, notices and events, edited by staff without code (Wagtail) |
| Timetable | Fill a term's classes automatically without clashes, move or cancel a class, tell everyone affected |
| Attendance | Mark a register, check in with a class code, spot students who are falling short |
| Marks | Enter, lock and release internal marks; every change keeps the old and the new value |
| Electives | Rank choices; first choices are placed first, and a full course goes to the earlier request |
| Fees and exams | Fee schedules, payment proofs, waivers that need two people |
| Service desk | Ask for certificates and ID cards, issued as PDF with a QR code anyone can verify |
| Halls and events | Book a hall, with approvals and no double bookings |
| Doctoral programme | Track a scholar from registration to award |
| Placements | Drives, applications, results and published figures |
| Grievances and ethics | Private cases, including anonymous ones, with their own access rules |
| Privacy | See, correct, download or erase personal data, in line with India's DPDP Act 2023 |
| Reports | One page of live numbers for the office, each table downloadable to Excel |

## Screens

| Public website | Student timetable |
|---|---|
| ![Public home page](docs/images/home.png) | ![A week of classes](docs/images/timetable.png) |
| **Reports** | **Faculty portal, dark theme** |
| ![Reports page with live numbers](docs/images/reports.png) | ![Faculty home in the dark theme](docs/images/faculty-dark.png) |

It works on a phone as well:

<img src="docs/images/phone.png" alt="The student home page on a phone" width="260">

## How it is built

- **Python and Django 5.2**, with **Wagtail** for the public website
- **PostgreSQL** in production, SQLite on a laptop
- **Server-rendered pages** with HTMX and Alpine.js, and a design system of its own in light and dark
- **Docker Compose** for production: Caddy (HTTPS), the web app, PgBouncer, PostgreSQL, Redis and a background worker

```
Browser
   |
Caddy (HTTPS, static files)
   |
Django app  ----  Redis (cache, rate limits)
   |        \
PgBouncer    Background worker and scheduled jobs
   |
PostgreSQL
```

The code is split into 18 feature modules under `modules/`. Each one has the same shape: `services.py` holds the business rules,
`selectors.py` the read-only queries, and `views.py` stays thin. Modules talk to each other through events instead of importing one another,
so a feature can be switched off without breaking the rest. The [architecture page](docs/architecture.md) follows one click through the system.

| Folder | What is in it |
|---|---|
| [`core/`](core/README.md) | Accounts, roles, approvals, audit log, private files, events |
| [`modules/`](modules/README.md) | The 18 features, each with its own page |
| [`portals/`](portals/README.md), [`ui/`](ui/README.md) | The frame of the portals and the design system |
| [`config/`](config/README.md) | Settings for development, tests and production |
| [`docker/`](docker/README.md), [`deploy/`](deploy/README.md) | The production stack and server hardening files |
| [`scripts/`](scripts/README.md) | Setup, browser checks, load tests |
| [`docs/`](docs/README.md) | Everything explained, starting without technical words |

## Security and privacy

- Two-step sign-in, passkeys, and Google sign-in for university accounts
- Every role's rights are written in one [permission matrix](docs/security/permission-matrix.md), and the tests read that page and check the code against it
- An append-only audit log, chained so that tampering can be detected
- Sensitive answers are encrypted in the database, and every private file has its own access rule
- Nobody can approve their own request

How each of these works: [Security](docs/security/README.md) and [Privacy](docs/privacy.md).

## Run it

You need Python 3.12 or 3.13. For PDF letters, also install Pango (`brew install pango` on a Mac).

```bash
bash scripts/start.sh
```

The first start installs the packages, creates a database and fills it with demo data. Then open http://127.0.0.1:8000 and sign in as
`student@fcb.example`, `faculty@fcb.example`, `office@fcb.example` or `dean@fcb.example`. The password for all of them is `fcb-demo-2026`.

To run it as a production stack, copy `.env.example` to `.env`, fill it in, and run `docker compose -f compose.prod.yaml up -d --build`. The steps are in [Running it on a server](docs/deployment.md).

## Tests

```bash
.venv/bin/python -m pytest                                  # the test suite (3,566 tests)
.venv/bin/python manage.py shell < scripts/dev/smoke.py     # opens every page as every kind of user
```

The measured results, before and after, are in [Testing and results](docs/testing.md).

## About the data

Every person in this repository is invented, including the faculty and staff directory. The email addresses are examples.
The site has not gone live. The code is shared for viewing as a portfolio project; no licence to reuse it is given.
