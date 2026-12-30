# Starting data

| File | What is in it | Real or invented |
|---|---|---|
| `academics.json` | 5 programmes, 6 specialisations, 194 courses and the programme structure | From the department's published syllabi |
| `people.json` | 37 faculty and 12 staff for the directory | Invented names and example email addresses |

```bash
python manage.py seed_reference   # these two files
python manage.py seed_demo        # invented students, classes, marks, fees and requests on top
```

Both can be run again safely. `scripts/start.sh` does this on the first run.

The demo accounts have a public password, so never load `seed_demo` on a real server.
