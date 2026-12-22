"""A very small, safe renderer for the privacy notice text.

The notice is written in plain text with a few marks, so the data protection officer can publish a new version from a simple form without learning
HTML. Everything is escaped first, so no tag or script in the text ever reaches the page. Supported:

    # Heading, ## Heading, ### Heading        (the highest level used is shown as h2, the next as h3: the page title is the h1, and no level is skipped)
    - a bullet        1. a numbered step        | a | table | row |  (the second row |---|---| marks the first as the header)
    **bold**    [link text](https://address or /path or mailto:someone)    a blank line between paragraphs

    render("## Your rights\n\n- See your data\n- **Ask** us")   ->  safe HTML
"""
import re

from django.utils.html import escape
from django.utils.safestring import mark_safe

HEADING = re.compile(r"^(#{1,3}) +(.+)$")
BULLET = re.compile(r"^[-*] +(.+)$")
NUMBERED = re.compile(r"^\d+[.)] +(.+)$")
SEPARATOR = re.compile(r"^:?-{2,}:?$")
BOLD = re.compile(r"\*\*(.+?)\*\*")
LINK = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
SAFE_ADDRESS = ("https://", "http://", "mailto:", "/", "#")


def _link(match):
    text, address = match.group(1), match.group(2)
    if not address.startswith(SAFE_ADDRESS):
        return match.group(0)
    return f'<a href="{address}">{text}</a>'  # `address` was escaped with the rest of the text, so it cannot close the attribute


def inline(text):
    """One line of text as HTML: escaped, then bold and links. Returns a plain string that is safe to place inside a tag."""
    return LINK.sub(_link, BOLD.sub(r"<strong>\1</strong>", escape(text)))


def _cells(line):
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _table(rows):
    cells = [_cells(row) for row in rows]
    header = cells[0] if len(cells) > 1 and all(SEPARATOR.match(c) for c in cells[1]) else None
    body = cells[2:] if header is not None else cells
    html = ['<div class="table-wrap"><table class="table">']
    if header is not None:
        html.append("<thead><tr>" + "".join(f"<th scope=\"col\">{inline(c)}</th>" for c in header) + "</tr></thead>")
    html.append("<tbody>" + "".join("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in row) + "</tr>" for row in body) + "</tbody></table></div>")
    return "".join(html)


def render(text):
    """The text as safe HTML (see the module docstring). Unknown marks are shown as the plain text they are."""
    lines = (text or "").replace("\r\n", "\n").split("\n")
    top = min([len(found.group(1)) for found in map(HEADING.match, lines) if found] or [1])  # the highest level the text uses becomes h2
    out, i = [], 0
    while i < len(lines):
        line = lines[i].rstrip()
        i += 1
        if not line.strip() or line.lstrip().startswith("<!--"):
            continue
        heading = HEADING.match(line)
        if heading:
            level = len(heading.group(1)) - top + 2
            out.append(f"<h{level}>{inline(heading.group(2))}</h{level}>")
        elif line.startswith("|"):
            rows = [line]
            while i < len(lines) and lines[i].startswith("|"):
                rows.append(lines[i])
                i += 1
            out.append(_table(rows))
        elif BULLET.match(line) or NUMBERED.match(line):
            pattern, tag = (BULLET, "ul") if BULLET.match(line) else (NUMBERED, "ol")
            items = [pattern.match(line).group(1)]
            while i < len(lines) and pattern.match(lines[i].rstrip()):
                items.append(pattern.match(lines[i].rstrip()).group(1))
                i += 1
            out.append(f"<{tag}>" + "".join(f"<li>{inline(item)}</li>" for item in items) + f"</{tag}>")
        else:
            paragraph = [line.strip()]
            while i < len(lines) and lines[i].strip() and not (HEADING.match(lines[i]) or lines[i].startswith("|") or BULLET.match(lines[i])
                                                              or NUMBERED.match(lines[i]) or lines[i].lstrip().startswith("<!--")):
                paragraph.append(lines[i].strip())
                i += 1
            out.append(f"<p>{inline(' '.join(paragraph))}</p>")
    # Every piece above was built from escaped text plus tags written here, so the result is safe.
    return mark_safe("\n".join(out))  # nosec B308 B703
