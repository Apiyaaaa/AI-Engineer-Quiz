"""Optional Chrome tests. Each test edits a disposable catalog on an ephemeral port."""
import csv
import json
import socket
import threading
from contextlib import contextmanager

import pytest
import uvicorn
from playwright.sync_api import expect, sync_playwright

from keepstack import db
from keepstack.app import app
from keepstack.config import config
from tests.harbor import make_catalog


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as pw:
        chrome = pw.chromium.launch(channel="chrome")
        yield chrome
        chrome.close()


@pytest.fixture
def page(tmp_path, monkeypatch, browser):
    monkeypatch.setattr(config, "db_path", tmp_path / "catalog.db")
    monkeypatch.setattr(config, "ocr_enabled", False)
    monkeypatch.setattr(db, "_local", threading.local())
    db.init_db()
    make_catalog()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
        worker = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        worker.start()
        context = browser.new_context()
        tab = context.new_page()
        try:
            tab.goto(f"http://127.0.0.1:{sock.getsockname()[1]}")
            yield tab
        finally:
            context.close()
            server.should_exit = True
            worker.join(timeout=5)
            assert not worker.is_alive()


def login(page):
    page.get_by_role("button", name="Sign in").click()
    expect(page.locator("#match-count")).to_have_text("1–10 of 21 assets")


def download(page):
    with page.expect_download() as event:
        page.locator("#export").click()
    with event.value.path().open(encoding="utf-8-sig", newline="") as file:
        rows = csv.DictReader(file)
        assert "uuid" in rows.fieldnames
        return list(rows)


@contextmanager
def delay_first(page, pattern):
    """Get the real response now, deliver it only after the next user action."""
    held = []
    response = None

    def handle(route):
        if held:
            route.continue_()
        else:
            held.append(route)

    def capture():
        nonlocal response
        response = held[0].fetch()
        assert response.ok

    page.route(pattern, handle)
    yield capture
    held[0].fulfill(response=response)
    page.wait_for_load_state("networkidle")
    page.unroute(pattern, handle)


def test_late_options_do_not_clear_a_new_collection(page):
    with delay_first(page, "**/api/collections") as capture:
        login(page)
        capture()
        page.locator('[data-view="collections"]').click()
        page.locator(".collection-card").first.wait_for()
        page.on("dialog", lambda dialog: dialog.accept("Empty launch"))
        page.locator("#btn-new-collection").click()
        page.locator(".collection-card").filter(has_text="Empty launch").click()
        expect(page.locator("#match-count")).to_have_text("0 assets")
        selected = page.locator("#collection").input_value()
        assert selected
    page.get_by_role("searchbox").fill("harbor")
    expect(page.locator("#export")).to_be_enabled()
    assert page.locator("#collection").input_value() == selected
    expect(page.locator("#chips")).to_contain_text("Empty launch")
    assert download(page) == []
    page.locator("#collection").select_option("")
    assert len(download(page)) == 20


def test_invisible_keyword_cannot_hide_active_filters(page):
    login(page)
    page.get_by_role("searchbox").fill("\ufeff　 ")
    expect(page.locator("#active-filters")).to_be_hidden()
    assert len(download(page)) == 21


def test_failed_tag_options_leave_collections_usable(page):
    page.route("**/api/tags", lambda r: r.fulfill(status=503), times=1)
    login(page)
    expect(page.locator("#options-error")).to_be_visible()
    page.locator("#collection").select_option(label="Harbor launch", timeout=2500)
    expect(page.locator("#match-count")).to_have_text("1–10 of 20 assets")
    page.locator("#retry-options").click()
    page.locator("#include-tag").select_option("approved")
    expect(page.locator("#chips")).to_contain_text("Harbor launch")
    expect(page.locator("#options-error")).to_be_hidden()


@pytest.mark.parametrize("delayed", ["open", "save", "continue typing"])
def test_delayed_detail_never_replaces_a_newer_draft(page, delayed):
    login(page)
    cards = page.locator("#grid .card")
    uid = cards.first.get_attribute("data-uuid")
    title = page.locator("#e-title")
    cards.first.click()
    expect(title).to_have_value("Harbor 02")
    if delayed == "open":
        page.locator("#drawer-close").click()
    with delay_first(page, f"**/api/assets/{uid}") as capture:
        with page.expect_request(f"**/api/assets/{uid}"):
            if delayed == "open":
                cards.first.click()
            else:
                title.fill("Saved first title")
                page.locator("#d-save").click()
        capture()
        if delayed != "continue typing":
            page.locator("#drawer-close").click()
            cards.nth(1).click()
            expect(title).to_have_value("Harbor 22")
        title.fill("Newer draft")
    assert title.input_value() == "Newer draft"
    expect(title).to_be_focused()


def test_title_edit_preserves_multiline_description(page):
    login(page)
    card = page.locator("#grid .card").first
    uid = card.get_attribute("data-uuid")
    card.click()
    description = '\n港口, "西码头"\n第二行'
    page.locator("#e-description").fill(description)
    for edit in ("description", "title"):
        if edit == "title":
            card.click()
            page.locator("#e-title").fill("Renamed harbor")
        with page.expect_response(lambda r: r.request.method == "PATCH"):
            page.locator("#d-save").click()
        expect(page.locator("#e-description")).to_be_visible()
        page.locator("#drawer-close").click()
        row = next(r for r in download(page) if r["uuid"] == uid)
        assert row["description"] == description


def test_save_failure_keeps_the_draft_for_retry(page):
    login(page)
    card = page.locator("#grid .card").first
    card.click()
    page.locator("#e-title").fill("Retry me")
    page.route("**/api/assets/" + card.get_attribute("data-uuid"), lambda r: r.fulfill(status=503), times=1)
    page.locator("#d-save").click()
    expect(page.locator("#toast")).to_contain_text("Could not confirm save", timeout=2000)
    expect(page.locator("#e-title")).to_have_value("Retry me")
    page.locator("#d-save").click()
    expect(page.locator(".detail-title")).to_have_text("Retry me")


def test_saving_one_field_does_not_revert_another_edit(page):
    login(page)
    card = page.locator("#grid .card").first
    uid = card.get_attribute("data-uuid")
    card.click()
    page.locator("#e-title").fill("Edited title")
    # A second editor updates only the description while this form is open.
    other = page.context.new_page()
    other.goto(page.url)
    other.locator(f'.card[data-uuid="{uid}"]').click()
    other.locator("#e-description").fill("Updated elsewhere")
    other.locator("#d-save").click()
    expect(other.locator("#toast")).to_contain_text("Saved")
    other.close()
    page.locator("#d-save").click()
    expect(page.locator("#toast")).to_contain_text("Saved")
    page.locator("#drawer-close").click()
    row = next(r for r in download(page) if r["uuid"] == uid)
    assert (row["title"], row["description"]) == ("Edited title", "Updated elsewhere")


@pytest.mark.parametrize("name", [".", "..", "2026/春季活动", "R&D + #1?"])
def test_tag_name_round_trip(page, name):
    login(page)
    card = page.locator("#grid .card").first
    uid = card.get_attribute("data-uuid")
    card.click()
    page.locator("#e-title").fill("Unsaved title")
    page.locator("#tag-add").fill(name)
    page.locator("#tag-form button").click()
    remove = page.get_by_role("button", name="Remove tag " + name.lower(), exact=True)
    expect(remove).to_be_visible()
    remove.click()
    expect(remove).to_have_count(0, timeout=2500)
    expect(page.locator("#e-title")).to_have_value("Unsaved title")
    page.locator("#drawer-close").click()
    row = next(r for r in download(page) if r["uuid"] == uid)
    assert json.loads(row["tags"]) == ["approved", "campaign"]


def test_finished_download_cannot_reenable_export_after_a_failed_search(page):
    login(page)
    search = page.get_by_role("searchbox")
    search.fill("harbor")
    expect(page.locator("#match-count")).to_have_text("1–10 of 20 assets")
    page.route("**/api/assets?q=skyline&*", lambda r: r.fulfill(status=503), times=1)
    with page.expect_download() as first:
        with delay_first(page, "**/api/assets/export.csv?*") as capture:
            with page.expect_request("**/api/assets/export.csv?*"):
                page.locator("#export").click()
            capture()
            search.fill("skyline")
            expect(page.locator("#load-error")).to_be_visible()
    with first.value.path().open(encoding="utf-8-sig", newline="") as file:
        assert len(list(csv.DictReader(file))) == 20
    expect(page.locator("#export")).to_be_disabled()
    page.locator("#retry").click()
    assert [row["title"] for row in download(page)] == ["Skyline 19"]


def test_restore_initial_value_after_save_reply_is_lost(page):
    login(page)
    card = page.locator("#grid .card").first
    uid = card.get_attribute("data-uuid")
    card.click()
    title = page.locator("#e-title")
    original = title.input_value()
    title.fill("Unconfirmed title")
    submitted = []

    def lose_first_reply(route):
        if route.request.method != "PATCH":
            return route.continue_()
        submitted.append(route.request.post_data_json)
        if len(submitted) == 1:
            assert route.fetch().json()["asset"]["title"] == "Unconfirmed title"
            return route.abort()
        route.continue_()

    page.route("**/api/assets/" + uid, lose_first_reply)
    page.locator("#d-save").click()
    expect(page.locator("#toast")).to_contain_text("Could not")
    title.fill(original)
    page.locator("#d-save").click()
    expect(page.locator("#d-save")).to_be_enabled()
    page.locator("#drawer-close").click()
    row = next(r for r in download(page) if r["uuid"] == uid)
    assert row["title"] == original
    assert submitted == [{"title": "Unconfirmed title"}, {"title": original}]


def delete_demo_collection(page):
    auth = page.request.post(page.url + "api/auth/login", data={
        "username": config.admin_user, "password": config.admin_password,
    }).json()
    headers = {"Authorization": "Bearer " + auth["token"]}
    url = page.url + "api/collections"
    original, = page.request.get(url, headers=headers).json()["collections"]
    assert page.request.delete(f"{url}/{original['id']}", headers=headers).ok
    return headers, original


def test_removed_collection_does_not_silently_broaden_export(page):
    login(page)
    collection = page.locator("#collection")
    collection.select_option(label="Harbor launch")
    selected = collection.input_value()
    expect(page.locator("#match-count")).to_have_text("1–10 of 20 assets")
    page.locator("#grid .card").first.click()
    page.locator("#tag-add").fill("reviewed")

    # Another editor deletes the selected collection while the drawer is open.
    delete_demo_collection(page)
    with delay_first(page, "**/api/collections") as capture:
        page.locator("#tag-form button").click()
        expect(page.locator("#match-count")).to_have_text("0 assets")
        capture()
        page.locator("#drawer-close").click()

    assert download(page) == []
    page.locator("#sort").select_option("oldest")
    assert download(page) == []
    assert collection.input_value() == selected
    expect(page.locator("#chips")).to_contain_text("Harbor launch (unavailable)")
    page.locator("#chips button").click()
    assert len(download(page)) == 21


def test_recreated_collection_requires_explicit_selection(page):
    login(page)
    page.locator("#collection").select_option(label="Harbor launch")
    expect(page.locator("#match-count")).to_have_text("1–10 of 20 assets")
    headers, old = delete_demo_collection(page)
    url = page.url + "api/collections"
    new = page.request.post(url, headers=headers, data={"name": old["name"]}).json()
    assert new["id"] == old["id"] and new["uuid"] != old["uuid"]
    items = page.request.get(page.url + "api/assets", headers=headers).json()["items"]
    outsider = next(item["uuid"] for item in items if item["title"] == "Harbor 18")
    assert page.request.post(f"{url}/{new['id']}/assets", headers=headers,
                             data={"uuids": [outsider]}).ok

    # Download from the previously visible page, then query again before options refresh.
    assert download(page) == []
    page.locator("#sort").select_option("oldest")
    expect(page.locator("#match-count")).to_have_text("0 assets")
    assert download(page) == []

    # After options refresh, the old chip stays distinct even for the same display name.
    page.locator('[data-view="collections"]').click()
    expect(page.locator("#chips")).to_contain_text("Harbor launch (unavailable)")
    page.locator(".collection-card").filter(has_text="Harbor launch").click()
    expect(page.locator("#match-count")).to_have_text("1 asset")
    assert [r["uuid"] for r in download(page)] == [outsider]
