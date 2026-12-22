"""Build ui/static/ui/icons.svg from Lucide icons (ISC licence).

Only the icons listed in ICONS are included, so the sprite stays small.
To add an icon: find its name on https://lucide.dev, add it below, then run

    npm pack lucide-static && tar -xzf lucide-static-*.tgz
    python scripts/build_icons.py package/icons

Styling (stroke width, colour) comes from the .icon class in ui/css/base.css.
"""
import re
import sys
from pathlib import Path

ICONS = """
accessibility activity archive armchair arrow-down arrow-left arrow-right arrow-up arrow-up-right at-sign award
badge-check ban bell bell-ring blocks book-marked book-open bookmark briefcase briefcase-business building building-2
calculator calendar calendar-check calendar-clock calendar-days calendar-plus calendar-x camera chart-column chart-line
chart-pie check check-check chevron-down chevron-left chevron-right chevron-up circle-alert circle-check circle-dot
circle-help circle-play circle-x clipboard-check clipboard-list clock command copy door-open download droplet ellipsis
external-link eye eye-off file-badge file-check file-down file-spreadsheet file-text filter flag flower-2 folder
folder-open form-input gavel gauge git-branch globe graduation-cap grip-vertical handshake hash heart-pulse history
hourglass house id-card image inbox indian-rupee info key-round landmark laptop layers layout-dashboard layout-grid
leaf library library-big lightbulb link list list-checks list-ordered lock log-in log-out mail map-pin maximize-2
megaphone menu message-square messages-square mic microscope minus monitor moon move-right newspaper notebook-pen
panel-left pause pen-line pencil percent phone play plus presentation printer projector qr-code receipt refresh-cw
rotate-ccw route scale scan-line school scroll search send settings share-2 shield shield-check signature
sliders-horizontal snowflake sparkle sparkles sprout square-pen star sun table tag target ticket timer toggle-right
trending-up triangle-alert trophy undo-2 upload user-check user-cog user-plus user-round user-x users users-round
wallet wand-sparkles wifi x zap
""".split()

HEADER = (
    "<!-- Icons from Lucide (https://lucide.dev), ISC licence. Built by scripts/build_icons.py -->\n"
    '<svg xmlns="http://www.w3.org/2000/svg">\n'
)


def main(icon_dir):
    icon_dir = Path(icon_dir)
    out = [HEADER]
    for name in ICONS:
        raw = (icon_dir / f"{name}.svg").read_text(encoding="utf-8")
        inner = re.search(r"<svg[^>]*>(.*)</svg>", raw, re.S).group(1)
        inner = re.sub(r"<!--.*?-->", "", inner, flags=re.S)
        inner = " ".join(line.strip() for line in inner.splitlines() if line.strip())
        out.append(f'<symbol id="{name}" viewBox="0 0 24 24">{inner}</symbol>\n')
    out.append("</svg>\n")
    target = Path(__file__).resolve().parent.parent / "ui" / "static" / "ui" / "icons.svg"
    target.write_text("".join(out), encoding="utf-8")
    print(f"Wrote {len(ICONS)} icons to {target}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "package/icons")
