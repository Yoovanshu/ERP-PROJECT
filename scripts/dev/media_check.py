"""Check the video, gallery and banner slots in a real browser: no sideways scrolling, no console errors, nothing loaded from YouTube or Vimeo before a click,
and the photo viewer with the keyboard (open, arrows, Tab, Escape, focus back), in light and dark, on a wide screen and a phone.

Needs a running site, Playwright with a browser (requirements-dev.txt) and, to see anything beyond the empty slots, some slots filled (use a COPY of the database):

    .venv/bin/python manage.py runserver 127.0.0.1:8051 --noreload
    .venv/bin/python scripts/dev/media_check.py --base-url http://127.0.0.1:8051

Options:
    --pages /,/programmes/,/about/     public addresses to open (default: the home page, one page of a few sections and the search page)
    --widths 1440,390                  screen widths
    --shots FOLDER                     also save a screenshot of every page and viewer state there

What it checks, for each page, width and theme (the site's own switch, kept in the browser's localStorage as "fcb-theme"):
 1. the page does not scroll sideways (the document is not wider than the window);
 2. the browser console shows no error and no content security policy complaint;
 3. before any click there is no frame and no request to YouTube or Vimeo, and no `autoplay` in the page;
 4. if the page holds a photo gallery: Enter on the first thumbnail opens the viewer with focus on the close button, the arrows move ("2 of N"),
    Tab stays on the three buttons, Escape closes it and focus is back on the thumbnail.
It does not judge how the pictures look: look at the screenshots. It exits with 1 when anything failed, 0 when nothing did, 2 when it could not run.
"""
import argparse
import sys
from pathlib import Path

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    print("Playwright is not installed (pip install -r requirements-dev.txt).")
    sys.exit(2)

DEFAULT_PAGES = "/,/programmes/,/people/,/about/,/search/?q=a"


def check_viewer(page, problems, label):
    """Open the first gallery thumbnail with the keyboard and walk the viewer; add what went wrong to `problems`."""
    first = page.locator(".photo-gallery__link").first
    first.scroll_into_view_if_needed()
    first.focus()
    page.keyboard.press("Enter")
    page.wait_for_timeout(300)
    dialog = page.locator("dialog.lightbox[open]").first
    if dialog.count() == 0:
        problems.append(f"{label}: Enter on a thumbnail did not open the viewer")
        return
    if page.evaluate("document.activeElement.getAttribute('aria-label')") != "Close the photo viewer":
        problems.append(f"{label}: focus is not on the close button after opening")
    if page.locator(".lightbox__nav--next:visible").count():
        page.keyboard.press("ArrowRight")
        if not page.locator("[data-lightbox-count]").first.inner_text().startswith("2 of"):
            problems.append(f"{label}: ArrowRight did not move to the second photo")
    names = set()
    for _ in range(6):
        page.keyboard.press("Tab")
        names.add(page.evaluate("document.activeElement.getAttribute('aria-label')"))
    if not names <= {"Close the photo viewer", "Previous photo", "Next photo"}:
        problems.append(f"{label}: Tab left the viewer: {sorted(names)}")
    page.keyboard.press("Escape")
    page.wait_for_timeout(200)
    if page.locator("dialog.lightbox[open]").count() or "photo-gallery__link" not in page.evaluate("document.activeElement.className"):
        problems.append(f"{label}: Escape did not close the viewer and put focus back on the thumbnail")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--base-url", default="http://127.0.0.1:8051")
    parser.add_argument("--pages", default=DEFAULT_PAGES)
    parser.add_argument("--widths", default="1440,390")
    parser.add_argument("--shots", default="")
    options = parser.parse_args()
    shots = Path(options.shots) if options.shots else None
    if shots:
        shots.mkdir(parents=True, exist_ok=True)
    problems = []
    opened = 0
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        for width in [int(w) for w in options.widths.split(",")]:
            for theme in ("light", "dark"):
                mobile = width < 600
                context = browser.new_context(viewport={"width": width, "height": 844 if mobile else 900}, is_mobile=mobile, has_touch=mobile)
                context.add_init_script(f'try {{ localStorage.setItem("fcb-theme", "{theme}") }} catch (e) {{}}')
                for address in options.pages.split(","):
                    label = f"{address} at {width} px, {theme}"
                    page = context.new_page()
                    requests, console = [], []
                    page.on("request", lambda request, requests=requests: requests.append(request.url))
                    page.on("console", lambda m, console=console: console.append(m.text) if m.type == "error" else None)
                    page.on("pageerror", lambda e, console=console: console.append(str(e)))
                    page.goto(options.base_url + address)
                    page.wait_for_load_state("networkidle")
                    opened += 1
                    if page.evaluate("document.documentElement.scrollWidth - window.innerWidth") > 0:
                        problems.append(f"{label}: the page scrolls sideways")
                    for line in console:
                        problems.append(f"{label}: console: {line}")
                    early = [u for u in requests if "youtube" in u or "vimeo" in u or "googlevideo" in u]
                    if early or page.locator("iframe").count() or "autoplay" in page.content().lower():
                        problems.append(f"{label}: something from YouTube or Vimeo, a frame or autoplay before any click: {early}")
                    if shots:
                        page.screenshot(path=str(shots / f"{address.strip('/').replace('/', '-').replace('?', '-') or 'home'}-{theme}-{width}.png"))
                    if page.locator(".photo-gallery__link").count():
                        check_viewer(page, problems, label)
                        if shots:
                            page.screenshot(path=str(shots / f"viewer-closed-{theme}-{width}.png"))
                    page.close()
                context.close()
        browser.close()
    print(f"{opened} pages opened, {len(problems)} problem(s)")
    for line in problems:
        print("  " + line)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
