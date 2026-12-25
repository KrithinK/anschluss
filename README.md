# Anschluss

Delay odds for German train trips, plus live tracking of a saved trip. Open and non-commercial.

## Run it

```bash
uv sync
CONTACT="https://your-repo-url" uv run uvicorn app.main:app --port 8000
```

Open http://localhost:8000. `CONTACT` is sent to Transitous with each request; their
[usage policy](https://transitous.org/api/) requires a way to reach you and published source code.

Tests: `uv run pytest`

## How it works

- `app/transit.py` gets trips and live times from Transitous. Friends following the same train share one request.
- `app/predictor.py` turns the two models into probabilities:
  - before the trip: from past delays of that train, line and station
  - during the trip: from the current delay as well
- `app/main.py` is the web server, `app/static/` the website. Saved trips stay in the browser.

## Retrain

1. Put piebro's monthly files into `data/stops/` (`monthly_processed_data`) and `data/change/` (`monthly_processed_data_change`).
2. `uv run python -m ml.prepare` drops delays that were never confirmed after the event, a big problem in that dataset from mid-2026.
   It also reads station coordinates from `data/raw/stations_source.parquet`, one of piebro's hourly raw files.
3. `uv run python -m ml.train tables`, then `trip` and `live`. Adjust `SPLIT` in `ml/train.py` for a new month.
4. `uv run python -m ml.evaluate` checks the odds on the last week, which training never sees.

## Known limits

- Trained on one month (Nov 2026), so no holiday, season or new-timetable effects.
- Cancellations are shown once announced, but not predicted.
- Alerts only work while the page is open. Background push needs HTTPS hosting and a server-side trip store.

## Data

Past delays: Deutsche Bahn, CC BY 4.0, via [piebro/deutsche-bahn-data](https://github.com/piebro/deutsche-bahn-data).
Trips and live data: [Transitous sources](https://transitous.org/sources/), OpenStreetMap contributors.

## License

Code: [MIT](LICENSE). The files in `models/` are derived from Deutsche Bahn data (CC BY 4.0), so keep the attribution above.
