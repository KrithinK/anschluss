from fastapi.testclient import TestClient

from app import main


def test_files_are_compressed_and_always_complete():
    """On a weak connection browsers resume downloads; plain and compressed pieces must never be mixed."""
    c = TestClient(main.app)
    r = c.get("/vendor/maplibre-gl.js", headers={"Range": "bytes=1000-", "If-Range": '"x"'})
    assert r.status_code == 200 and r.headers["content-encoding"] == "gzip"
    assert r.content == (main.Path(main.__file__).parent / "static/vendor/maplibre-gl.js").read_bytes()
