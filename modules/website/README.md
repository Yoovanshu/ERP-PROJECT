# Public website

The public pages: home, about, admissions, events and research. Editors change them at `/cms/` with Wagtail, without a developer.
Programmes, faculty, notices and placements are not typed twice. They come straight from their own modules.

## Who does what

| Person | What they can do |
|---|---|
| Website editor | Pages, events, admissions, videos, brand and media |
| Anyone | Reads the site and searches it |

The full rule for every role is in the [permission matrix](../../docs/security/permission-matrix.md).

## How it works

- **One search box** covers the pages and every module's public records.
- **The brand can be changed without code:** logos, two colours, fonts, pictures, a video and a gallery. Every colour is checked for contrast when it is saved.
- **An empty slot never breaks a page.** Visitors see a default or nothing at all. Editors see a note saying what belongs there.
- **Pictures are resized** and served as WebP, loaded only when needed.
- **A YouTube or Vimeo video loads only after a click,** so opening a page contacts neither.
- **An editor's rights follow their role.** When the role ends, so does access to the editor.

## Where to look

| File | What is in it |
|---|---|
| `models.py`, `blocks.py` | The page types and content blocks |
| `selectors.py` | What the home page shows |
| `brand_models.py`, `brand_services.py` | Brand and media |
| `brand_contrast.py` | The contrast check (WCAG 2.2, level AA) |
| `editors.py` | Who may edit |

**Builds on:** [core](../../core/README.md), [academics](../academics/README.md), [people](../people/README.md).

**Events:** Listens to `role.changed`.

**Demo data:** Demo pages, events and admissions. The brand slots use the shipped defaults.

**Tests:** `python -m pytest modules/website`
