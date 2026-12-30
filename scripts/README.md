# Scripts

## Everyday

| Script | What it does |
|---|---|
| `start.sh` | Prepares everything on the first run, then starts the site at http://127.0.0.1:8000 |
| `setup.sh` | Repairs the Python environment, for example after the folder was moved |

## Checking the site (`dev/`)

| Script | What it does |
|---|---|
| `smoke.py` | Opens every page as every kind of person |
| `browser_check.py` | Drives a real browser: layout at three widths in two themes, sign-in, passkeys, privacy requests and more |
| `a11y_check.py` | Runs the axe accessibility checker over the pages |
| `keyboard_check.py` | Uses the site with the keyboard only |
| `csp_check.py` | Finds anything the browser's security policy blocks |
| `media_check.py` | Checks videos, galleries and banners |
| `query_report.py` | Counts the database queries of each page |
| `test_postgres.py` | Runs the test suite on PostgreSQL, several parts at once |
| `security_scan.sh` | Looks for known weaknesses in the packages |

The browser scripts need Playwright: `pip install -r requirements-dev.txt`, then `python -m playwright install chromium`.

## Load test (`load/`)

| File | What it does |
|---|---|
| `locustfile.py` | The simulated students, teachers, office staff and visitors |
| `compose.load.yaml` | Changes to the production stack for a test. Never for a real server |
| `sample_stack.py` | Records processor and memory use during the run |
| `analyse.py` | Turns a run into the tables on the [testing page](../docs/testing.md#the-load-test) |
