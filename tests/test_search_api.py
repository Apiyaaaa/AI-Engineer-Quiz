"""Exercise the HTTP boundary, including authentication and real FTS updates."""
import threading

import pytest
from fastapi.testclient import TestClient

from keepstack import db
from keepstack.app import app
from keepstack.config import config
from tests.harbor import make_catalog

LIST = "/api/assets"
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


@pytest.mark.parametrize("sort", ["oldest", "newest"])
def test_tied_pages(client, catalog, sort):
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


def test_page_bounds(client):
    for params in ({"limit": 0}, {"limit": -1}, {"limit": 201}, {"offset": -1},
                   {"offset": 2**63}, {"limit": "abc"}):
        assert client.get(LIST, params=params).status_code == 422
