"""Render each dashboard page to a PNG for the README (headless Chromium via Playwright).

    python src/screenshot_dashboard.py   -> images/05_dashboard_overview.png ... 05_dashboard_categories.png
                                            images/05_dashboard_sp_rj.png (Overview with a slicer applied)

The CDN request for plotly.js is served from the copy bundled with the plotly Python package, so this
works offline. The dashboard only uses the long-stable plotly.js API (bar, scatter, heatmap, react).

Screenshots are presentation only. If no Playwright browser is installed the step is skipped with a
message and the committed PNGs are kept. Set REQUIRE_SCREENSHOTS=1 to make that an error instead.
Any JavaScript error on the page is always an error.
"""
import os
import sys
from pathlib import Path

import plotly
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
HTML = ROOT / "dashboard" / "olist_ops_dashboard.html"
LOCAL_PLOTLY = Path(plotly.__file__).parent / "package_data" / "plotly.min.js"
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
    page = browser.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.route("https://cdn.plot.ly/**", lambda r: r.fulfill(path=str(LOCAL_PLOTLY),
                                                             content_type="application/javascript"))
    page.goto(HTML.as_uri())
    page.wait_for_function("window.Plotly !== undefined")
    for pid, name in PAGES:
        page.evaluate(f"show('{pid}')")
        page.wait_for_timeout(800)
        out = ROOT / "images" / f"{name}.png"
        page.locator(f"#{pid}").screenshot(path=str(out))
        print(f"saved {out.relative_to(ROOT)}")
    # the slicers at work: the SP -> RJ lane
    page.evaluate("show('p1')")
    page.select_option("#f-ss", label="SP")
    page.select_option("#f-cs", label="RJ")
    page.wait_for_timeout(800)
    print("SP -> RJ cards:", page.locator("#p1 .cards").inner_text().replace("\n", " | "))
    page.locator("#p1 .cards").screenshot(path=str(ROOT / "images" / "05_dashboard_sp_rj.png"))
    print("saved images/05_dashboard_sp_rj.png")
    browser.close()
    if errors:
        sys.exit("JavaScript errors on the dashboard:\n" + "\n".join(errors))
