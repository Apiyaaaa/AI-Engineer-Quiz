"""Exercise the HTTP boundary, including authentication and real FTS updates."""
import csv
import io
import json
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from keepstack import db, metadata, search
from keepstack.app import app
from keepstack.config import config
from tests.harbor import DESCRIPTION, make_catalog

LIST = "/api/assets"
EXPORT = "/api/assets/export.csv"
# Expected positions in the fixture, oldest first. Check against this independent
# sequence so that two equally wrong implementations cannot pass by agreeing.
OLDEST = [3, 1, *range(4, 14), 2]


@pytest.fixture
def client(tmp_path, monkeypatch):
    # Give both the fixture thread and FastAPI workers the same fresh database.
    monkeypatch.setattr(config, "db_path", tmp_path / "catalog.db")
    monkeypatch.setattr(config, "ocr_enabled", False)
    monkeypatch.setattr(db, "_local", threading.local())
    with TestClient(app) as http:
        login = http.post("/api/auth/login", json={
            "username": config.admin_user, "password": config.admin_password,
        })
        http.headers["Authorization"] = "Bearer " + login.json()["token"]
        yield http


@pytest.fixture
def catalog(client):
    cid, uuids = make_catalog()
    filters = dict(q="harbor", collection_id=cid, media_type="image",
                   tag=["Approved", "CAMPAIGN", "approved"], exclude_tag=["Internal", "draft"])
    return filters, uuids


def list_page(client, **params):
    response = client.get(LIST, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def export_rows(client, **params):
    response = client.get(EXPORT, params=params)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment" in response.headers["content-disposition"]
    rows = csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"), newline=""))
    assert rows.fieldnames == ["uuid", "title", "description", "filename", "media_type", "tags", "created_at"]
    return list(rows)


def test_intersection_and_tag_boundaries(client, catalog):
    filters, ids = catalog
    matches = list_page(client, **filters)
    assert matches["total"] == 13
    assert [a["uuid"] for a in matches["items"]] == [ids[i - 1] for i in reversed(OLDEST)]
    assert list_page(client, **dict(filters, exclude_tag=["APPROVED"]))["total"] == 0
    assert list_page(client, **dict(filters, tag=["unknown"]))["total"] == 0
    assert list_page(client, tag='海报, "春季"')["items"][0]["uuid"] == ids[0]
    excluded = list_page(client, exclude_tag=["internal", "DRAFT", "draft"])
    assert excluded["total"] == 19
    assert ids[-1] in {a["uuid"] for a in excluded["items"]}  # no tags
    assert list_page(client, **dict(filters, exclude_tag=["internal"]))["total"] == 14
    assert list_page(client, **dict(filters, media_type="document"))["items"][0]["uuid"] == ids[20]


def test_fts_and_collection(client, catalog):
    filters, ids = catalog
    cid = filters["collection_id"]
    assert list_page(client, collection_id=cid)["total"] == 20
    assert list_page(client, q="   \t")["total"] == 21
    assert list_page(client, q=' *"harb?! ')["total"] == 20
    assert list_page(client, q='*-"()')["total"] == 0
    assert list_page(client, q="西码头")["items"][0]["uuid"] == ids[0]
    assert list_page(client, status="deleted")["total"] == 21


def test_collection_uuid_pins_list_and_csv_to_the_selected_collection(client, catalog):
    filters, ids = catalog
    original = client.get("/api/collections").json()["collections"][0]
    chosen = dict(filters, collection_uuid=original["uuid"])
    del chosen["collection_id"]
    assert list_page(client, **chosen) == list_page(client, **filters)
    assert export_rows(client, **chosen) == export_rows(client, **filters)

    client.delete(f"/api/collections/{original['id']}").raise_for_status()
    new = client.post("/api/collections", json={"name": original["name"]}).json()
    assert new["id"] == original["id"] and new["uuid"] != original["uuid"]
    client.post(f"/api/collections/{new['id']}/assets", json={"uuids": [ids[17]]}).raise_for_status()
    assert list_page(client, **chosen)["total"] == 0
    assert export_rows(client, **chosen) == []
    assert export_rows(client, **filters, collection_uuid=original["uuid"]) == []
    # Numeric callers still address the current collection at this ID.
    assert [item["uuid"] for item in list_page(client, **filters)["items"]] == [ids[17]]
    assert [r["uuid"] for r in export_rows(client, **filters)] == [ids[17]]


@pytest.mark.parametrize("sort", ["oldest", "newest"])
def test_tied_pages_match_full_export(client, catalog, sort):
    filters, ids = catalog
    filters["sort"] = sort
    expected = [ids[i - 1] for i in OLDEST]
    if sort == "newest":
        expected.reverse()
    actual = []
    for offset, size in [(0, 5), (5, 5), (10, 3), (15, 0)]:
        page = list_page(client, **filters, limit=5, offset=offset)
        assert page["total"] == len(expected)
        assert len(page["items"]) == size
        actual.extend(a["uuid"] for a in page["items"])
    assert actual == expected
    exported = export_rows(client, **filters, limit=5, offset=5)
    assert [row["uuid"] for row in exported] == actual
    first = next(row for row in exported if row["uuid"] == ids[0])
    assert first["description"] == DESCRIPTION
    assert json.loads(first["tags"]) == ["approved", "campaign", '海报, "春季"']


def test_export_requires_login_and_keeps_header_on_empty_results(client):
    assert export_rows(client, q="nothing") == []
    client.headers.pop("Authorization")
    assert client.get(EXPORT).status_code == 401


def test_export_is_not_capped_by_max_page_size(client):
    conn = db.get_conn()
    conn.executemany(
        """INSERT INTO assets (uuid, filename, storage_key, sha256, created_at, updated_at)
           VALUES (?, 'sample.txt', 'sample', 'sample', '2026-01-01', '2026-01-01')""",
        [(str(i),) for i in range(405)],
    )
    conn.commit()
    rows = export_rows(client, sort="oldest")
    assert [r["uuid"] for r in rows] == [str(i) for i in range(405)]
    assert json.loads(rows[-1]["tags"]) == []


def test_page_bounds(client):
    for params in ({"limit": 0}, {"limit": -1}, {"limit": 201}, {"offset": -1},
                   {"offset": 2**63}, {"limit": "abc"}):
        assert client.get(LIST, params=params).status_code == 422


def test_edits_are_visible_in_search_and_export(client):
    upload = client.post(LIST, files={"files": ("notes.txt", b"sample", "text/plain")})
    uuid = upload.json()["created"][0]["uuid"]
    url = f"{LIST}/{uuid}"

    def check(present, **filters):
        expected = [uuid] if present else []
        assert [row["uuid"] for row in list_page(client, **filters)["items"]] == expected
        rows = export_rows(client, **filters)
        assert [row["uuid"] for row in rows] == expected
        return rows

    assert client.patch(url, json={"title": "Shipyard", "description": "Barge"}).is_success
    check(True, q="shipyard")
    check(True, q="barge")
    new = {"title": '码头, "Harbor"', "description": DESCRIPTION}
    assert client.patch(url, json=new).is_success
    check(False, q="shipyard")
    check(False, q="barge")
    assert check(True, q="harbor")[0]["title"] == new["title"]
    assert check(True, q="西码头")[0]["description"] == DESCRIPTION

    assert client.post(f"{url}/tags", json={"name": "Launch/NY"}).is_success
    check(True, q="launch")
    assert json.loads(check(True, tag="launch/ny")[0]["tags"]) == ["launch/ny"]
    check(False, exclude_tag="launch/ny")
    assert client.delete(f"{url}/tags/launch%2Fny").is_success
    check(False, q="launch")
    check(False, tag="launch/ny")
    assert json.loads(check(True, exclude_tag="launch/ny")[0]["tags"]) == []


def test_overlapping_edits_publish_complete_search_results(client, monkeypatch):
    # Hold the first index build after it has read the title and tags.
    uid = client.post(LIST, files={"files": ("notes.txt", b"notes")}).json()["created"][0]["uuid"]
    path = f"{LIST}/{uid}"
    client.patch(path, json={"title": "Shipyard"}).raise_for_status()
    reading, resume = threading.Event(), threading.Event()
    original = metadata.metadata_text

    def pause_once(data):
        if not reading.is_set():
            reading.set()
            resume.wait(timeout=5)
        return original(data)

    monkeypatch.setattr(metadata, "metadata_text", pause_once)
    with ThreadPoolExecutor(max_workers=2) as pool:
        title = pool.submit(client.patch, path, json={"title": "Bayfront"})
        try:
            assert reading.wait(timeout=5)
            # A reader must still see the complete previous version.
            during = export_rows(client, q="shipyard")
            tag = pool.submit(client.post, path + "/tags", json={"name": "shoreteam"})
        finally:
            resume.set()
        title.result(timeout=5).raise_for_status()
        tag.result(timeout=5).raise_for_status()

    assert [r["title"] for r in during] == ["Shipyard"]
    for filters in ({"tag": "shoreteam"}, {"q": "shoreteam"}, {"q": "bayfront"}):
        assert [a["uuid"] for a in list_page(client, **filters)["items"]] == [uid]
        assert [r["uuid"] for r in export_rows(client, **filters)] == [uid]
    assert not export_rows(client, q="shipyard")


def test_failed_index_write_rolls_back_tag_change(client):
    uid = client.post(LIST, files={"files": ("notes.txt", b"notes")}).json()["created"][0]["uuid"]
    path = f"{LIST}/{uid}"
    # Break only this test's disposable search index, leaving the catalog readable.
    db.get_conn().execute("DROP TABLE asset_fts")
    with pytest.raises(sqlite3.OperationalError, match="asset_fts"):
        client.post(path + "/tags", json={"name": "internal"})
    assert client.get(path).json()["tags"] == []


def test_combined_membership_tracks_tag_edits(client, catalog):
    filters, ids = catalog
    # Harbor 16 starts with "campaigning", not the required "campaign".
    uid = ids[15]
    tags = f"{LIST}/{uid}/tags"
    expected = [ids[i - 1] for i in reversed(OLDEST)]

    def verify(matches):
        page = list_page(client, **filters)
        assert page["total"] == len(matches)
        assert [a["uuid"] for a in page["items"]] == matches
        assert [r["uuid"] for r in export_rows(client, **filters)] == matches

    added = [expected[0], uid, *expected[1:]]  # after Harbor 02, before the other ties
    verify(expected)
    client.post(tags, json={"name": " Campaign "}).raise_for_status()
    verify(added)
    client.post(tags, json={"name": "Internal"}).raise_for_status()
    verify(expected)
    client.delete(tags, params={"name": "internal"}).raise_for_status()
    verify(added)
    client.delete(tags, params={"name": "approved"}).raise_for_status()
    verify(expected)


def test_removing_a_word_from_one_field_keeps_other_fts_sources(client):
    upload = client.post(LIST, files={"files": ("harbor_01.txt", b"notes")})
    uid = upload.json()["created"][0]["uuid"]
    path = f"{LIST}/{uid}"
    field = client.post("/api/custom-fields", json={"key": "site", "label": "Site"}).json()["id"]
    client.put(f"{path}/custom/{field}", json={"value": "Northgate"}).raise_for_status()
    client.patch(path, json={"title": "Harbor", "alt_text": "Windlass"}).raise_for_status()
    client.patch(path, json={"title": ""}).raise_for_status()
    # Each prefix now occurs only in the filename, alt text or custom field.
    terms = " harb?! wind north "
    assert [a["uuid"] for a in list_page(client, q=terms)["items"]] == [uid]
    assert [r["uuid"] for r in export_rows(client, q=terms)] == [uid]
    client.put(f"{path}/custom/{field}", json={"value": "South"}).raise_for_status()
    assert list_page(client, q=terms)["total"] == 0
    assert export_rows(client, q=terms) == []


@pytest.mark.parametrize("size", [250, 450])
def test_slow_export_does_not_pin_later_queries(client, size):
    # One worker can start another request while a previous download is paused.
    with db.transaction() as conn:
        conn.execute("INSERT INTO tags (id, name) VALUES (1, 'approved')")
        conn.executemany(
            """INSERT INTO assets (id, uuid, filename, storage_key, sha256, created_at, updated_at)
               VALUES (?, ?, 'sample.txt', 'sample', 'sample', '2026-01-01', '2026-01-01')""",
            [(i, str(i)) for i in range(1, size + 1)],
        )
        conn.execute("INSERT INTO asset_tags (asset_id, tag_id) SELECT id, 1 FROM assets")

    def parse(text):
        return list(csv.DictReader(io.StringIO(text.lstrip("\ufeff"), newline="")))

    filters = dict(tag=["approved"], sort="oldest")
    slow = search.export_csv(**filters)
    header, first = next(slow), next(slow)
    assert len(parse(header + first)) == 200
    # The HTTP write runs on another connection and finishes before both new reads.
    client.delete(f"{LIST}/205/tags", params={"name": "approved"}).raise_for_status()
    current = search.search(**filters, offset=204, limit=1)
    fresh = parse("".join(search.export_csv(**filters)))
    original = parse(header + first + "".join(slow))

    assert (current["total"], current["items"][0]["uuid"]) == (size - 1, "206")
    assert len(fresh) == size - 1 and all(row["uuid"] != "205" for row in fresh)
    assert len(original) == size
    assert all("approved" in json.loads(row["tags"]) for row in original)
