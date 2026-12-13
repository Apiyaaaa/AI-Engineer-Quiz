# /// script
# dependencies = ["playwright>=1.50"]
# ///
"""Optional read-only Chrome check. Start Keepstack with tests.harbor data first."""
import csv
import os

from playwright.sync_api import expect, sync_playwright


def check_library(page):
    page.goto("http://127.0.0.1:" + os.getenv("KEEPSTACK_PORT", "8000"))
    page.get_by_role("button", name="Sign in").click()
    count = page.locator("#match-count")
    export = page.locator("#export")
    search = page.get_by_role("searchbox")
    cards = page.locator("#grid .card")
    expect(count).to_have_text("1–10 of 21 assets")

    search.fill("harbor")
    page.get_by_role("combobox", name="Collection", exact=True).select_option(label="Harbor launch")
    page.get_by_role("combobox", name="Media type").select_option("image")
    page.get_by_role("combobox", name="Include all tags").select_option("approved")
    page.get_by_role("combobox", name="Include all tags").select_option("campaign")
    page.get_by_role("combobox", name="Exclude any tag").select_option("internal")
    expect(count).to_have_text("1–10 of 14 assets")
    ids = [card.get_attribute("data-uuid") for card in cards.all()]
    page.get_by_role("button", name="Next").click()
    expect(count).to_have_text("11–14 of 14 assets")
    ids.extend(card.get_attribute("data-uuid") for card in cards.all())
    assert len(set(ids)) == 14
    with page.expect_download() as download:
        export.click()
    with download.value.path().open(encoding="utf-8-sig", newline="") as file:
        assert [row["uuid"] for row in csv.DictReader(file)] == ids

    page.get_by_role("combobox", name="Sort by").select_option("oldest")
    expect(count).to_have_text("1–10 of 14 assets")
    expect(cards.first).to_contain_text("Harbor 03")
    page.get_by_role("button", name="Clear filters").click()
    expect(count).to_have_text("1–10 of 21 assets")

    # Hold the old request until after the user has seen a newer result.
    held = []
    page.route("**/api/assets?*", lambda route: held.append(route), times=1)
    with page.expect_request("**/api/assets?q=harbor&*"):
        search.fill("harbor")
    search.fill("skyline")
    expect(export).to_be_disabled()
    expect(cards).to_have_count(1)
    held[0].fulfill(response=held[0].fetch())
    expect(cards.locator(".title")).to_have_text(["Skyline 19"])
    expect(search).to_be_focused()

    page.route("**/api/assets?*", lambda route: route.fulfill(status=503), times=1)
    search.fill("unknown")
    expect(page.locator("#load-error")).to_be_visible()
    expect(export).to_be_disabled()
    page.locator("#retry").click()
    expect(count).to_have_text("0 assets")
    page.route("**/api/assets/export.csv?*", lambda route: route.fulfill(status=503), times=1)
    export.click()
    expect(page.locator("#toast")).to_contain_text("CSV download failed")
    expect(export).to_be_enabled()


if __name__ == "__main__":
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome")
        for width in (1440, 390):
            page = browser.new_page(viewport={"width": width, "height": 900})
            page.set_default_timeout(6000)
            check_library(page)
            page.close()
            print(f"{width}px: passed")
        browser.close()
