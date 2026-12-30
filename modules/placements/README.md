# Placements

Placement figures for each programme and season, on a public page with charts. It holds totals only: students placed, median and highest packages, sectors and recruiters.
No individual offer is stored.

## Who does what

| Person | What they can do |
|---|---|
| Office staff | Draft the figures |
| A second person | Another member of the office, or the Dean, publishes them |
| Anyone | The public page |

The full rule for every role is in the [permission matrix](../../docs/security/permission-matrix.md).

## How it works

- **The person who typed the figures cannot publish them.**
- **Changing a published season sends it back to draft.**
- **The numbers are checked against each other.** Nobody can enter more students placed than took part, or a highest package below the median.

## Where to look

| File | What is in it |
|---|---|
| `services.py` | Checks, saving, publishing |

**Builds on:** [core](../../core/README.md), [academics](../academics/README.md).

**Events:** Publishes `placements.published`.

**Demo data:** Illustrative figures and invented recruiters. The public page says so.

**Tests:** `python -m pytest modules/placements`
