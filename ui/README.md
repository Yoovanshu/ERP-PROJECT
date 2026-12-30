# Design system

The look of the whole site, written by hand. There is no CSS framework and no build step.

| Folder | What is in it |
|---|---|
| `static/ui/css/base.css` | The design tokens: every colour, size and shadow has a name here |
| `static/ui/css/components.css` | Buttons, tables, forms, cards, dialogs |
| `static/ui/css/portal.css`, `public.css`, `auth.css` | Layout of the portals, the website and the sign-in pages |
| `static/ui/js/` | Small scripts: menus, dialogs, passkeys, the sign-out warning |
| `static/ui/vendor/` | HTMX and Alpine.js, kept in the project so that nothing loads from another site |
| `templates/ui/components/` | Parts used on many pages, such as a form field or a page header |
| `templatetags/ui_tags.py` | Charts drawn on the server |

## Rules

- **Colours come from tokens.** No page names a colour itself, so the light and dark themes always match.
- **Colour is never the only signal.** A status also has a word.
- **Text contrast is at least 4.5 to 1** (WCAG 2.1, level AA).
- **It works at 390 px wide,** and nothing scrolls sideways.
- **Movement can be turned off.** The site follows the "Reduce motion" setting.

## Charts without a chart library

Bars, columns, rings and small line charts are template tags that draw HTML and SVG on the server:

```django
{% donut segments label="85%" sub="present" %}
```

They load with the page, print cleanly and need no JavaScript.
