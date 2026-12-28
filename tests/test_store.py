from concurrent.futures import ThreadPoolExecutor

import duckdb
import numpy as np

from app import store
from app.predictor import Predictor


def test_big_grids_stay_on_disk_and_are_rebuilt_when_the_file_changes(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "CACHE", tmp_path / "cache")
    file = tmp_path / "map.npz"
    for seed in (1, 2):
        big = np.random.default_rng(seed).integers(0, 9, (3000, 2000 + seed), dtype=np.uint8)
        np.savez_compressed(file, big=big, e0=seed)
        got = store.grids(file)
        assert isinstance(got["big"], np.memmap) and (got["big"] == big).all() and int(got["e0"]) == seed
        assert len(list((tmp_path / "cache").iterdir())) == 1  # the old one is gone
        del got  # Windows cannot delete a file that is still open


def test_delay_tables_match_the_bundled_files():
    db = store.delays()
    for k in store.TABLES:
        f = f"'{store.MODELS}/hist_{k}.parquet'"
        assert db.execute(f"select count(*), sum(n) from hist_{k}").fetchone() == duckdb.execute(f"select count(*), sum(n) from {f}").fetchone()
    cols = "num, line, eva, is_dep, m, l, n, stop_no"
    for row in duckdb.execute(f"select {cols} from '{store.MODELS}/hist_train.parquet' using sample 200 rows (reservoir, 1)").fetchall():
        assert db.execute(f"select {cols} from hist_train where num=? and line=? and eva=? and is_dep=?", row[:4]).fetchall() == [row]


def test_many_requests_at_once_get_their_own_answers():
    P = Predictor()
    rows = P.db.execute("select line, eva, is_dep, m, l, n, c from hist_line limit 300").fetchall()

    def ask(k):
        some = [rows[(i * 7 + k * 13) % len(rows)] for i in range(1500)]
        return all(P._hist("line", line=r[0], eva=r[1], is_dep=r[2]) == r[3:] for r in some)
    with ThreadPoolExecutor(12) as pool:
        assert all(pool.map(ask, range(12)))
