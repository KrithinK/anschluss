import os
from pathlib import Path

# The big files can live outside this checkout, so that several checkouts share them.
DATA = Path(os.environ.get("ANSCHLUSS_DATA") or Path(__file__).resolve().parent.parent / "data")
