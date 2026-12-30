# Settings

| File | Used for |
|---|---|
| `settings/base.py` | Everything shared |
| `settings/dev.py` | A laptop. Emails are printed in the terminal |
| `settings/test.py` | The tests. Uploads go to a temporary folder |
| `settings/prod.py` | A server. HTTPS only, two-step sign-in for staff, and a refusal to start with unsafe values |
| `settings/standalone.py` | One computer with no server around it |
| `urls.py` | The address list. Each module's addresses are added by themselves |

- **Values that differ between machines come from the environment.** They are listed and explained in [.env.example](../.env.example).
- **Modules are found, not listed.** Any folder in `modules/` with an `apps.py` is part of the system.
- **No path is fixed.** The project folder can be moved or renamed.

A few numbers the department can change:

| Setting | Default | Meaning |
|---|---|---|
| `ATTENDANCE_MIN_PERCENT` | 75 | The attendance a student needs |
| `BOOKING_HOLD_HOURS` | 48 | How long a hall is held for a waiting request |
| `INTERNAL_MAX_MARKS` | 30 | What internal marks are scaled to |
| `RIGHTS_REQUEST_DAYS` | 30 | Days to answer a request about personal data |
