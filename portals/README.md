# Portals

The frame around every page after sign-in: sidebar, top bar, home page and quick search (Cmd or Ctrl and K).

| Portal | For |
|---|---|
| Student | Students |
| Faculty | Teachers, coordinators, committee members |
| Office | Office staff and the Dean |
| Administrator | The person who runs accounts and settings. It opens no student record |

Someone with more than one role can switch between portals.

## How it works

The portals hold no rules and know nothing about fees or attendance. For each page they ask the switched-on modules three things:

1. What goes in this person's sidebar?
2. Which cards go on their home page?
3. What matches this search?

A new feature therefore shows up without a change here. If one module fails to answer, it is skipped and the page still opens.

On a phone the sidebar becomes a drawer. The Escape key closes it, and the page behind it cannot be reached by keyboard while it is open.

| File | What is in it |
|---|---|
| `views.py` | The four home pages and the search |
| `templates/portals/base_portal.html` | The frame |
| `templates/portals/dashboard.html` | The grid of cards |
| `module.py` | The "Home" entry in each sidebar |
