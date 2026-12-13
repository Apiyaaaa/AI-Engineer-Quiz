"""Optional Chrome tests. Each test edits a disposable catalog on an ephemeral port."""
import csv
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
        tab = browser.new_page()
        try:
            tab.goto(f"http://127.0.0.1:{sock.getsockname()[1]}")
            yield tab
        finally:
            tab.close()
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

    def handle(route):
        if held:
            route.continue_()
        else:
            held.append((route, route.fetch()))

    page.route(pattern, handle)
    yield
    route, response = held[0]
    assert response.ok
    route.fulfill(response=response)
    page.wait_for_load_state("networkidle")
    page.unroute(pattern, handle)


def test_late_options_do_not_clear_a_new_collection(page):
    with delay_first(page, "**/api/collections"):
        login(page)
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
