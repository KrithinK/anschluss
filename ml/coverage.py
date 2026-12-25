"""Pack the regulator's mobile coverage table into one small grid for the app.

Download 202607_MobilfunkMonitoring.zip from https://gigabitgrundbuch.bund.de (Downloads) first:
  python -m ml.coverage path/to/202607_MobilfunkMonitoring.zip
"""
import sys
import zipfile
from pathlib import Path

import numpy as np
import pyarrow.csv as pc
import pyarrow.compute as C

OUT = Path(__file__).resolve().parent.parent / "models/coverage.npz"


def main(path):
    z = zipfile.ZipFile(path)
    name = next(n for n in z.namelist() if n.endswith(".csv"))
    with z.open(name) as f:
        t = pc.read_csv(f)
    m = C.extract_regex(t["id"], r"^100mN(?P<n>\d+)E(?P<e>\d+)$").combine_chunks()
    n, e = m.field("n").cast("int32").to_numpy(zero_copy_only=False), m.field("e").cast("int32").to_numpy(zero_copy_only=False)
    lte, nr = t["lte"].to_numpy(), t["nr_gesamt"].to_numpy()
    grid = np.full((n.max() - n.min() + 1, e.max() - e.min() + 1), 255, np.uint8)
    # 2 bits: networks with 4G or 5G (at most 3 cover the country), bit 3: any 5G
    grid[n - n.min(), e - e.min()] = np.minimum(np.maximum(lte, nr), 3) | ((nr > 0) << 2)
    np.savez_compressed(OUT, grid=grid, e0=e.min(), n0=n.min(), stand=name[:6])
    v = grid[grid != 255] & 3
    print(grid.shape, f"{OUT.stat().st_size/1e6:.1f} MB", {i: f"{(v == i).mean():.1%}" for i in range(4)})


if __name__ == "__main__":
    main(sys.argv[1])
