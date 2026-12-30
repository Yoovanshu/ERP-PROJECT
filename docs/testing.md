# Testing and results

Every number here was measured on the date given. The data was invented in every case.

## The kinds of check

| Check | What it proves | Command |
|---|---|---|
| Test suite | Each rule does what it should, and refuses what it should | `python -m pytest` |
| Smoke test | Every page opens for every kind of person | `python manage.py runscript scripts/dev/smoke.py` |
| Permission tests | The code matches the [permission matrix](security/permission-matrix.md) | part of the test suite |
| Browser check | The site works in a real browser, in light and dark, on a laptop, tablet and phone screen | `python scripts/dev/browser_check.py` |
| Accessibility check | No faults that the axe tool can find (WCAG 2.1, level AA) | `python scripts/dev/a11y_check.py` |
| Keyboard check | Key pages can be used without a mouse | `python scripts/dev/keyboard_check.py` |
| Load test | How many people the site can serve at once | `scripts/load/` |
| Package scan | No known weaknesses in outside packages | `bash scripts/dev/security_scan.sh` |

## Results

| What | Result | Date |
|---|---|---|
| Test suite, SQLite | 3,557 passed, 9 skipped, none failed | Tuesday, 22 December 2026 |
| Smoke test | 0 problems | Tuesday, 22 December 2026 |
| Browser check | 4,332 page views, 0 layout problems | Tuesday, 22 December 2026 |
| Accessibility faults found by axe | 212 before, 0 after, on 495 pages | Thursday, 29 October 2026 |
| Load test | 60,290 requests, no errors | Monday, 19 October 2026 |

Some tests are skipped on SQLite because they check features that only PostgreSQL has, such as refusing two overlapping hall bookings. `scripts/dev/test_postgres.py` runs the suite there.

The tests run on Python 3.12 and 3.13. One developer tool, the browser layout check, does not run on Python 3.11.

## Making it faster

Each pair was measured with the same tool on the same pages.

| What | Before | After |
|---|---|---|
| Database queries, 241 pages together | 21,337 | 6,634 |
| Database queries, the worst page | 1,819 | 140 |
| Typical page with 300 people on the site | 212 ms | 104 ms |
| Faculty list, page weight, with 16 large test photos | 68.7 MB | 0.56 MB |

The usual cause was a page that asked the database one question for each student. Now it asks one question for all of them, and tests count the queries so that it cannot creep back.

## The load test

A machine with 4 processors ran the whole production stack while simulated people clicked every 5 to 15 seconds.

| People at once | Pages a second | Typical page | 95 of 100 pages under |
|---|---|---|---|
| 100 | 9.9 | 60 ms | 0.14 s |
| 200 | 19.8 | 70 ms | 0.22 s |
| **250** | **24.7** | **94 ms** | **0.32 s** |
| 300 | 29.4 | 104 ms | 0.40 s |
| 350 | 34.0 | 151 ms | 0.95 s |
| 400 | 37.2 | 374 ms | 1.70 s |
| 500 | 34.3 | 3,033 ms | 8.89 s |

**How to read it:** the site is comfortable up to about 250 people on this machine. Past 350 it slows down quickly, but it did not fail.

**A larger site, by arithmetic only.** If 15,000 people each open a page every 30 seconds, that is 500 pages a second. At 0.1 processor-seconds a page, 50 processors would be busy. Doubled for safety, that is about 100. This was not tested.

## What the tests cannot tell

- Whether real people find it easy to use.
- How it behaves on a real iPhone or iPad. The phone sizes were tested in a desktop browser.
- How it sounds to someone who relies on a screen reader every day. Automatic tools find only some accessibility problems.
