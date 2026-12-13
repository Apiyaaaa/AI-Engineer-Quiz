"""Reproducible search exercise for an empty catalog: python -m tests.harbor."""
import io

from keepstack import ingest
from keepstack.db import get_conn, init_db
from keepstack.seed import _make_image

PUBLIC = ("approved", "campaign")
DESCRIPTION = '港口, "西码头"\n第二行'


def make_catalog():
    """Return the collection ID and UUIDs in insertion order, not search order."""
    conn = get_conn()
    if conn.execute("SELECT 1 FROM assets LIMIT 1").fetchone():
        raise ValueError("Use a fresh KEEPSTACK_DATA_DIR for the Harbor demo")
    cid = conn.execute(
        "INSERT INTO collections (uuid, name, created_at) VALUES (?, ?, ?)",
        ("harbor-demo", "Harbor launch", "2026-05-01T00:00:00Z"),
    ).lastrowid
    conn.commit()
    uuids = []

    def add(*, tags=PUBLIC, day=2, title="Harbor", member=True, status="active", document=False):
        n = len(uuids) + 1
        label = f"{title} {n:02d}"
        data = label.encode() if document else _make_image(n, label)
        filename = "notes.txt" if document else f"asset_{n:02d}.jpg"
        asset = ingest.ingest_stream(io.BytesIO(data), filename, title=label, run_ai=False)
        aid = asset["id"]
        uuids.append(asset["uuid"])
        conn.execute("UPDATE assets SET created_at = ?, status = ?, description = ? WHERE id = ?",
                     (f"2026-05-{day:02d}T12:00:00Z", status, DESCRIPTION if n == 1 else None, aid))
        if member:
            conn.execute("INSERT INTO collection_assets (collection_id, asset_id) VALUES (?, ?)", (cid, aid))
        ingest._set_tags(conn, aid, [(tag, 1.0) for tag in tags], "manual")
        conn.commit()
        ingest.reindex_fts(aid)

    # Two dates out of insertion order, eleven ties spanning the page boundary.
    add(tags=(*PUBLIC, '海报, "春季"'))
    add(day=3)
    add(day=1)
    for _ in range(10):
        add()
    add(tags=(*PUBLIC, "internal"))
    add(tags=(*PUBLIC, "draft"))
    add(tags=("approved", "campaigning"))
    add(tags=("campaign",))
    add(member=False)
    add(title="Skyline")
    add(status="deleted")
    add(document=True)
    add(tags=())
    return cid, uuids


if __name__ == "__main__":
    init_db()
    collection, assets = make_catalog()
    print(f"Created {len(assets)} assets and Harbor launch (collection {collection}).")
