"""Render each dashboard page to a PNG for the README (headless Chromium via Playwright).

    python src/screenshot_dashboard.py   -> images/05_dashboard_overview.png ... 05_dashboard_categories.png
                                            images/05_dashboard_sp_rj.png (Overview with a slicer applied)

The page is self-contained (d3 and fonts inlined), so this works offline.

Screenshots are presentation only. If no Playwright browser is installed the step is skipped with a
message and the committed PNGs are kept. Set REQUIRE_SCREENSHOTS=1 to make that an error instead.
Any JavaScript error on the page is always an error.
"""
import os
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
HTML = ROOT / "dashboard" / "olist_ops_dashboard.html"
PAGES = [("p1", "05_dashboard_overview"), ("p2", "05_dashboard_routes"),
         ("p3", "05_dashboard_sellers"), ("p4", "05_dashboard_categories")]

with sync_playwright() as p:
    try:
        browser = p.chromium.launch()
    except Exception as exc:  # browser binary not installed
        if os.environ.get("REQUIRE_SCREENSHOTS") == "1":
            raise
        print(f"skipped dashboard screenshots: no Playwright browser ({type(exc).__name__})")
        sys.exit(0)
    page = browser.new_page(viewport={"width": 1280, "height": 900}, device_scale_factor=1)
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.on("request", lambda r: errors.append("external request: " + r.url)
            if not r.url.startswith(("file:", "data:", "blob:")) else None)
    page.goto(HTML.as_uri())
    page.wait_for_function("window.dashboardReady === true")
    page.evaluate("document.fonts.ready")
    page.add_style_tag(content=".bar{position:static!important}")   # keep the sticky filter bar out of section shots

    def shot(sel: str, out: Path) -> None:
        page.locator(sel).scroll_into_view_if_needed()
        b = page.locator(sel).bounding_box()
        top = page.evaluate("window.scrollY")       # bounding_box is viewport-relative; full-page clips are not
        page.screenshot(path=str(out), full_page=True,
                        clip={"x": max(0, b["x"] - 20), "y": b["y"] + top, "width": b["width"] + 40, "height": b["height"]})
    for pid, name in PAGES:
        page.wait_for_timeout(300)
        out = ROOT / "images" / f"{name}.png"
        shot(f"#{pid}", out)
        print(f"saved {out.relative_to(ROOT)}")
    # the slicers at work: the SP -> RJ lane
    page.evaluate("setFilter({ss: 'SP', cs: 'RJ'})")
    page.wait_for_timeout(500)
    print("SP -> RJ:", page.locator("#kpis").inner_text().replace("\n", " | "))
    shot("#p1", ROOT / "images" / "05_dashboard_sp_rj.png")
    print("saved images/05_dashboard_sp_rj.png")
    browser.close()
    if errors:
        sys.exit("JavaScript errors on the dashboard:\n" + "\n".join(errors))
