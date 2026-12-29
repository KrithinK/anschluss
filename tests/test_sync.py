"""Tests for the anonymous sync vault, /api/sync endpoints, and PWA assets."""
import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from app import main
from app.vault import Conflict, TooLarge, Vault, valid_key


def sample_payload():
    return {
        "trips": [
            {
                "id": "t1",
                "updatedAt": 1767000000000,
                "legs": [
                    {
                        "tripId": "T-107",
                        "name": "ICE 107",
                        "short": "107",
                        "rail": True,
                        "walk": 0,
                        "after": 0,
                        "from": {"name": "Köln Hbf", "lat": 50.943, "lon": 6.958, "stopId": "x", "sched": "2026-12-29T08:00:00Z"},
                        "to": {"name": "Mannheim Hbf", "lat": 49.479, "lon": 8.469, "stopId": "y", "sched": "2026-12-29T09:30:00Z"},
                    }
                ],
            }
        ],
        "places": [
            {"id": "8000207", "name": "Köln Hbf", "label": "Home", "addedAt": 1767000000000},
            {"id": "52.52500,13.36940", "name": "Invalidenstr. 1, Berlin", "kind": "address", "label": "Work", "addedAt": 1767000001000},
        ],
        "routes": [
            {
                "from": {"id": "8000207", "name": "Köln Hbf", "addedAt": 0},
                "to": {"id": "8011160", "name": "Berlin Hbf", "addedAt": 0},
                "addedAt": 1767000002000,
            }
        ],
        "recent": [],
        "prefs": {"ticket": "d", "network": "telekom", "theme": "dark", "sort": "safe", "updatedAt": 1767000003000},
        "removed": {"place:old": 1767000000000},
    }


def test_vault_roundtrip_conflict_and_hashed_key(tmp_path):
    db_path = tmp_path / "vault.sqlite3"
    v = Vault(db_path)
    try:
        created = v.create(sample_payload())
        key = created["key"]
        assert valid_key(key) and created["rev"] == 1

        # Raw sync key must never be stored in SQLite
        with sqlite3.connect(db_path) as conn:
            hashes = [row[0] for row in conn.execute("SELECT key_hash FROM vaults").fetchall()]
        assert len(hashes) == 1 and key not in hashes[0]

        got = v.get(key)
        assert got["rev"] == 1 and got["data"]["places"][0]["label"] == "Home"

        updated_data = sample_payload()
        updated_data["places"].append({"id": "8000261", "name": "München Hbf", "addedAt": 1767000005000})
        put1 = v.put(key, 1, updated_data)
        assert put1["rev"] == 2 and len(put1["data"]["places"]) == 3

        with pytest.raises(Conflict) as err:
            v.put(key, 1, sample_payload())
        assert err.value.rev == 2 and len(err.value.data["places"]) == 3

        forced = v.put(key, 1, sample_payload(), force=True)
        assert forced["rev"] == 3

        assert v.delete(key) is True
        assert v.delete(key) is False
        assert v.get(key) is None
    finally:
        v.close()


def test_vault_size_limit(tmp_path):
    v = Vault(tmp_path / "vault.sqlite3")
    try:
        with pytest.raises(TooLarge):
            v.create({"blob": "x" * 300_000})
    finally:
        v.close()


def test_sync_endpoints_and_pwa_assets(tmp_path, monkeypatch):
    v = Vault(tmp_path / "vault.sqlite3")
    monkeypatch.setitem(main.S, "v", v)
    c = TestClient(main.app)
    try:
        # Bad / missing keys
        assert c.get("/api/sync").status_code == 400
        assert c.get("/api/sync", headers={"X-Sync-Key": "short"}).status_code == 400
        assert c.get("/api/sync", headers={"X-Sync-Key": "a" * 32}).status_code == 404

        # Create
        r = c.post("/api/sync", json=sample_payload())
        assert r.status_code == 201 and r.headers["cache-control"] == "no-store"
        body = r.json()
        key = body["key"]
        assert body["rev"] == 1 and body["data"]["trips"][0]["legs"][0]["from"]["name"] == "Köln Hbf"

        # Read
        g = c.get("/api/sync", headers={"X-Sync-Key": key})
        assert g.status_code == 200 and g.headers["cache-control"] == "no-store"
        assert g.json()["data"]["routes"][0]["to"]["name"] == "Berlin Hbf"

        # Update
        p2 = sample_payload()
        p2["prefs"]["theme"] = "light"
        u = c.put("/api/sync", headers={"X-Sync-Key": key}, json={"rev": 1, "data": p2})
        assert u.status_code == 200 and u.json()["rev"] == 2

        # Conflict returns server snapshot
        cf = c.put("/api/sync", headers={"X-Sync-Key": key}, json={"rev": 1, "data": sample_payload()})
        assert cf.status_code == 409 and cf.json()["rev"] == 2 and cf.json()["data"]["prefs"]["theme"] == "light"

        # Delete
        d = c.delete("/api/sync", headers={"X-Sync-Key": key})
        assert d.status_code == 200 and d.json() == {"deleted": True}
        assert c.get("/api/sync", headers={"X-Sync-Key": key}).status_code == 404

        # PWA manifest and PNG icons (raster-only for Android WebAPK compatibility)
        m = c.get("/manifest.webmanifest")
        assert m.status_code == 200
        manifest = json.loads(m.text)
        srcs = {i["src"] for i in manifest["icons"]}
        assert {"/icon-192.png", "/icon-512.png", "/icon-maskable-192.png", "/icon-maskable-512.png"} <= srcs
        assert all(i.get("type") == "image/png" and i.get("sizes") != "any" for i in manifest["icons"])
        for path in ("/icon-192.png", "/icon-512.png", "/icon-maskable-192.png", "/icon-maskable-512.png", "/apple-touch-icon.png"):
            img = c.get(path)
            assert img.status_code == 200 and img.content[:8] == b"\x89PNG\r\n\x1a\n"
    finally:
        v.close()
