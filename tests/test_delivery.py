import base64
import json

from fastapi.testclient import TestClient

from app import main


def test_files_are_compressed_and_always_complete():
    """On a weak connection browsers resume downloads; plain and compressed pieces must never be mixed."""
    c = TestClient(main.app)
    r = c.get("/vendor/maplibre-gl.js", headers={"Range": "bytes=1000-", "If-Range": '"x"'})
    assert r.status_code == 200 and r.headers["content-encoding"] == "gzip"
    assert r.content == (main.Path(main.__file__).parent / "static/vendor/maplibre-gl.js").read_bytes()


def test_browsers_always_ask_for_the_newest_page():
    c = TestClient(main.app)
    for f in ("/", "/app.js?v=2", "/parts.js?v=2", "/map.js?v=2", "/style.css?v=2", "/sw.js"):
        r = c.get(f)
        assert r.status_code == 200 and r.headers["cache-control"] == "no-cache", f
        again = c.get(f, headers={"If-None-Match": r.headers["etag"]})
        assert again.status_code == 304 and again.headers["cache-control"] == "no-cache", f
    assert "cache-control" not in c.get("/vendor/maplibre-gl.js").headers


def test_share_preview_renders_route_open_graph_and_redirects():
    legs = [
        ["id1", "RB17 (84122)", "084122", 1, 0, ["Regensburg Hbf", 49.01, 12.1, None, "2026-12-31T07:53:00Z"], ["Ingolstadt Hbf", 48.74, 11.43, None, "2026-12-31T08:53:00Z"], 0, 0, 0],
        ["id2", "RE55 (3218)", "003218", 1, 5, ["Ingolstadt Hbf", 48.74, 11.43, None, "2026-12-31T09:10:00Z"], ["Freiburg (Breisgau) Hbf", 47.99, 7.84, None, "2026-12-31T15:18:00Z"], 0, 0, 0],
    ]
    packed = base64.urlsafe_b64encode(json.dumps(legs).encode()).decode().rstrip("=")
    c = TestClient(main.app)
    r = c.get(f"/t/{packed}")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-cache"
    assert 'property="og:title" content="Regensburg Hbf → Freiburg (Breisgau) Hbf"' in r.text
    assert "08:53 – 16:18" in r.text and "RB17 → RE55" in r.text
    assert f"/#/trip/{packed}" in r.text
    bad = c.get("/t/not-valid-base64!!!")
    assert bad.status_code == 200 and "/#/" in bad.text and 'property="og:title" content="Anschluss"' in bad.text
