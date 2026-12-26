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
