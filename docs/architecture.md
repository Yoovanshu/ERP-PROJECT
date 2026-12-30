# Architecture

One Django application, split into modules that do not depend on each other more than they have to.

## The layers

```mermaid
flowchart TB
    B[Browser] --> P[portals and website<br/>pages people see]
    P --> M[modules<br/>18 features]
    M --> C[core<br/>accounts, roles, approvals, audit log, files]
    M -. events .-> M
    C --> D[(PostgreSQL)]
    C --> R[(Redis)]
    U[ui<br/>design system] --> P
```

| Layer | Its job |
|---|---|
| `ui/` | Colours, buttons, tables, charts. Knows nothing about students or fees |
| `portals/` | The frame: sidebar, search, home page. Asks the modules what to show |
| `modules/` | The features. Each owns its tables, rules and pages |
| `core/` | What every feature needs: who you are, what you may do, what was done |

## What a module looks like

| File | What goes there |
|---|---|
| `module.py` | What the feature offers the rest of the system: menu entries, home page cards, numbers, scheduled jobs |
| `models.py` | The tables |
| `services.py` | The rules. Everything that changes data goes through here |
| `selectors.py` | Read-only queries |
| `views.py` | Pages. They call services and stay thin |
| `rules.py` or `access.py` | Who may do what |
| `personal.py` | What personal data the module holds, and what erasing a person means here |
| `handlers.py` | Reactions to events, and who may open the module's private files |
| `tests/` | Tests |

The benefit is that a rule has one home. If "nobody approves their own request" lived in a page, a second page could forget it.

## How modules work together

**A module may import** `core`, `academics`, `people`, and the modules it names in `depends_on`.

**For anything else it uses events.** One module announces that something happened, and any other may react:

```python
# in the ethics module
events.publish("ethics.cleared", application_id=application.id, ...)

# in the Service Desk, which issues the clearance letter
@events.subscribe("ethics.cleared")
def ethics_clearance_letter(...):
    ...
```

Events are sent after the database has saved the change. A reaction that fails cannot undo the action that caused it.

**For pages that gather things,** each module fills in hooks. The sidebar, the home page, search and Reports ask every module what it has, so a new feature appears without editing any of them. A module that is switched off disappears the same way.

## One click, step by step

A faculty advisor approves a hall booking:

```mermaid
sequenceDiagram
    participant A as Advisor
    participant V as bookings page
    participant E as approval engine (core)
    participant H as halls (spaces)
    participant L as audit log
    A->>V: Approve
    V->>E: May this person decide this request?
    E->>E: Lock the request and read it again
    E->>L: Write who decided what
    alt More approvals needed
        E-->>A: Passed to the office
    else Last approval
        E->>H: Turn the hold into a booking
        H-->>A: Approved, and the organisers are told
    end
```

The lock matters. Two people can press Approve and Reject in the same second, and only one of them counts.

## In production

```mermaid
flowchart LR
    I[Internet] --> C[Caddy<br/>HTTPS]
    C --> W[Web app]
    W --> PB[PgBouncer] --> PG[(PostgreSQL)]
    W --> RD[(Redis)]
    K[Worker<br/>emails, PDFs] --> PB
    J[Jobs<br/>every 5 minutes] --> PB
```

- **The web app keeps nothing of its own,** so more copies can run side by side.
- **PgBouncer** shares a small number of database connections among many visitors.
- **Redis** holds the cache and the counts of failed sign-ins, so that every copy sees the same count.
- **The worker** sends email and makes PDFs, so a slow mail server never slows a page.
- **The database network has no route to the internet.** Caddy cannot reach the database at all.

More in [Running it on a server](deployment.md).

## Rules the whole project follows

1. **Nothing that matters is deleted.** People leave, documents are withdrawn, requests are cancelled. The records stay.
2. **Every sensitive action is logged,** with who, when, and the values before and after.
3. **Addresses cannot be guessed.** Records use random ids, and each page still checks that the person may see the record.
4. **Private files have their own rule for each kind.** There is no "staff can open everything".
