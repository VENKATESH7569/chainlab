"""Render the dashboard with a real lookup, for the README.

Needs a running `chainlab serve` and at least one reachable node. Playwright is
not a project dependency; this is a documentation tool.

    python -m chainlab serve --port 8099 &
    python scripts/screenshot_dashboard.py http://127.0.0.1:8099 docs/dashboard.png <address>
"""

from __future__ import annotations

import sys

from playwright.sync_api import sync_playwright


def main() -> int:
    base = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8099"
    target = sys.argv[2] if len(sys.argv) > 2 else "docs/dashboard.png"
    address = sys.argv[3] if len(sys.argv) > 3 else None

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 1000})
        page.goto(base, wait_until="networkidle")
        page.wait_for_selector(".card h3", timeout=15000)
        if address:
            page.select_option("#chain-select", "bitcoin")
            page.select_option("#kind-select", "balance")
            page.fill("#query-input", address)
            page.click("button[type=submit]")
            page.wait_for_function(
                "() => document.getElementById('result').textContent.includes('amount')",
                timeout=15000,
            )
            page.click("#index-status")
            page.wait_for_function(
                "() => document.getElementById('index-result').textContent.includes('blocks')",
                timeout=15000,
            )
        page.wait_for_timeout(500)
        page.screenshot(path=target, full_page=True)
        browser.close()
    print(f"wrote {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
