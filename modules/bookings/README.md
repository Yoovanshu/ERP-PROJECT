# Hall bookings

Student office bearers and faculty find a free hall and ask for it. The hall is held while the request is being approved, so two groups can never both get the same slot.
This replaces paper forms and signatures carried between offices.

## Who does what

| Person | What they can do |
|---|---|
| Student office bearer | Books for their own student body |
| Faculty | Book a hall |
| Faculty advisor | First approval, for the bodies they advise |
| Office staff | Final approval, all requests, student bodies and their members |
| The Dean | Reads and can decide where the chain says so |
| Anyone | Public list of student bodies and approved public events |

The full rule for every role is in the [permission matrix](../../docs/security/permission-matrix.md).

## How it works

- **Search first.** Only halls that are free, big enough and have the right equipment are offered, with time left before and after.
- **A request is a hold.** It blocks the slot for 48 hours (a setting), then lapses by itself if nobody decides.
- **Nobody approves their own request,** and a decided request cannot be decided again.
- **Two people clicking at once cannot both win.** The request is read again under a lock before a decision counts.

## Where to look

| File | What is in it |
|---|---|
| `services.py` | Rules, search, request, confirm, cancel, expire |
| `reports.py` | What it adds to Reports |

**Builds on:** [core](../../core/README.md), [academics](../academics/README.md), [people](../people/README.md), [spaces](../spaces/README.md), [timetable](../timetable/README.md).

**Events:** Publishes `booking.requested`, `booking.approved`, `booking.rejected`, `booking.returned`, `booking.cancelled` and `booking.expired`.

**Demo data:** Eight invented student bodies and requests in every state.

**Tests:** `python -m pytest modules/bookings`
