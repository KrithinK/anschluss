# Anschluss

Delay odds for German train trips, plus live tracking of a saved trip. Open and non-commercial.

## Run it

```bash
uv sync
CONTACT="https://your-repo-url" uv run uvicorn app.main:app --port 8000
```

Open http://localhost:8000. `CONTACT` is sent to Transitous with each request; their
[usage policy](https://transitous.org/api/) requires a way to reach you and published source code.

For the "last seven days" charts, usual platforms and crowding notices, run this once (about 2.5 GB of downloads, 5 to 10 minutes):

```bash
uv run python -m ml.recent
```

After that the server fetches new days by itself, about 170 MB a day. Set `HISTORY_UPDATE=0` to switch that off.

For a more honest signal rating, run this once (about 350 MB of downloads, a few minutes) and again every few months:

```bash
uv run python -m ml.signal
```

Optional, for official live platforms, platform changes and "very full today" notices: create a free account at the
[DB API Marketplace](https://developers.deutschebahn.com/db-api-marketplace/), add an application, subscribe it to
"Timetables" and put the two values into a file named `.env` next to this README (it is never committed):

```
DB_CLIENT_ID=...
DB_API_KEY=...
```

Live platforms, expected crowding (1st and 2nd class) and live times also come from bahn.de's own web API. That source needs no key and is on by default. It is unofficial and can block automated requests; set `BAHN_DE=0` to switch it off, and the app falls back to Transitous and the other sources when it does not answer.

Tests: `uv run pytest`

## Put it on a server

Needs Docker and about 700 MB of free memory; 1 GB of swap helps. These steps assume a Caddy in Docker already serves another site there.

1. `git clone` this repo on the server. In a file named `.env` in that folder, set `CONTACT=https://your-repo-url` and
   `PROXY_NETWORK=` to the network Caddy is in (`docker network ls`, usually `<folder>_default`).
2. `mkdir data && sudo chown 1000:1000 data`. To skip the first big download, copy `data/recent/` and `data/signal.npz` over from your own computer.
3. `docker compose up -d --build`
4. Add a block to that Caddy's `Caddyfile` and restart Caddy. Any hostname that points to the server works;
   without a domain, `anschluss.<ip-with-dashes>.sslip.io` does too.

```
anschluss.example.org {
	encode zstd gzip
	reverse_proxy anschluss:8000
}
```

The first start unpacks the bundled tables into `data/cache/` (about 450 MB) and takes a little longer.

## What it shows

- Search by station, in German or English and with typing mistakes, or by address from door to door
- With changes: the odds to catch them. Direct trains: how late you will probably arrive. Then live updates once a minute, estimated in between
- At every change: arrive with an earlier train, or leave with a later one, with the new odds next to the old
- The last seven days of each train at the station where you get off
- The platform. If none is announced yet, the one this train usually has
- When the train is at your platform. If it starts there: the incoming train it is probably made from
- Which part of the train to board for a short walk, also if the train changes direction on the way
- How good the mobile signal is likely to be along the route, on a map and over time, for your own network (Telekom, Vodafone, O2, 1&1) or all together
- A ticket filter: any ticket, DB ticket, or Deutschland-Ticket (regional trains plus the IC and ICE sections open to it)
- Notices about very busy trains and missing coaches in the last week
- Expected crowding in 1st and 2nd class from bahn.de, and a side-by-side comparison of platforms and crowding from Transitous, DB Timetables and bahn.de

## How it works

- `app/transit.py` gets trips and live times from Transitous. Friends following the same train share one request.
- `app/predictor.py` turns three models into probabilities:
  - before the trip: from past delays of that train, line and station, the weather forecast, public holidays and school holidays
  - during the trip: from past delays and the current delay
  - the chance of a cancellation: from past cancellations and the weather forecast
- `app/weather.py` gets the forecast from [Bright Sky](https://brightsky.dev) (no key). Only rounded coordinates of stations are sent. Without an answer the odds are made without weather; `WEATHER=0` switches it off.
- `app/store.py` unpacks the delay tables and map grids to disk once, so the server needs little memory
- `app/names.py` finds stations, `/api/places` finds addresses (through Transitous)
- `app/history.py` answers "how was this train last week" and "which platform does it usually have" from `data/recent/`.
  In a test on 830,000 stops, the platforms of the days before matched the next day's plan 99% of the time.
- `app/boards.py` reads DB's Timetables API, if there is a key
- `app/bahnde.py` reads bahn.de's own journey API for live times, platforms, notices and occupancy. It needs no key, caches answers for about a minute and pauses when bahn.de declines requests. When Transitous' live feed lags, these times and delays win in the live view.
- `app/food.py` finds bakeries, takeaways, cafés and shops near a stop in OpenStreetMap and reads their opening hours. The walk there and back comes from Transitous.
- `app/boarding.py` compares the walk to the next train with the platform outline from OpenStreetMap.
  Maps of 140 busy stations are bundled; others are looked up once, which can take a minute.
- `app/coverage.py` rates the signal. It starts with the regulator's 100 m coverage grid and lowers the rating at the edge of covered areas, where phones
  really lost signal, where speed tests were slow (both from `ml/signal.py`) and in tunnels. For one network it reads the regulator's own map squares, only those the route passes, and keeps them for 45 days in `data/coverage_tiles/`
- `app/tickets.py` decides which ticket covers a train. The open IC and ICE sections come from [bahn.de](https://www.bahn.de/service/individuelle-reise/fahrrad/nahverkehrsfreigabe) (December 2026) and change with the timetable
- `app/main.py` is the web server, `app/static/` the website. Saved trips stay in the browser.

## Retrain

Needs about 80 GB of disk space for all years. `ANSCHLUSS_DATA` moves the data folder somewhere else.

1. Download the yearly archives of Bahn-Vorhersage (2021 to 2025, one `.tar` each), then `uv run python -m ml.clean <files>`
2. `uv run python -m ml.piebro 2026-01 2026-11` downloads and converts the newer months. Delays that were never confirmed after the event are dropped.
3. `uv run python -m ml.outside` gets the measured weather and the holidays
4. `uv run python -m ml.dataset` builds the training rows. Strikes and days on which the collector was down are left out.
5. `uv run python -m ml.final train` writes the models into `data/bv/models/`. `week` and `test` compare them with the ones in `models/` on a last week that training never sees. Adjust the dates at the top of the file.
6. If they are better, copy them into `models/` and run `uv run python -m ml.final tables` for the delay history

`ml/compare.py` holds the tests of which inputs help. On Windows, `lightgbm` may need `sklearn` imported first: `uv run pytest -p sklearn`.

## Refresh the bundled maps

- `uv run python -m ml.platforms 150` adds platform maps of busy stations
- `uv run python -m ml.signal --tunnels` also refreshes the railway tunnels
- `uv run python -m ml.coverage <zip>` packs a new coverage table (published every quarter, see the file header)

## Known limits

- Trained on September 2021 to November 2026. The delay history in `models/` ends on 30 November 2026, so trains that are new in the December timetable are rough guesses until it is refreshed.
- On the last week of November 2026 the new models beat those trained on one month only slightly (1.7% lower loss before the trip, 2.4% during it). Weather made no difference in that calm week; in earlier tests it mainly helped with cancellations on stormy or snowy days.
- The chance of a cancellation is rough: it mostly reflects how often that train and line were cancelled lately, and strikes are not foreseen.
- Boarding advice assumes a typical train length and that the train stops mid-platform.
- Incoming trains are inferred from the platform and time, not from an official link.
- Crowding combines DB's notices in the last week, notice codes from the Timetables API (with a key), and bahn.de's expected occupancy levels. The bahn.de endpoint is unofficial and can block automated requests; without it the last week and notice codes remain.
- The platform shown prefers bahn.de when it answers, then the Timetables API, then the usual platform from the last week. Other sources stay visible in “Compare sources”.
- The signal rating is an estimate. Nobody publishes measurements taken inside trains, and some tunnels do have aerials.
- A usual platform is a guess from the last days. It does not know today's changes.
- Buses, trams and the U-Bahn have no delay history here and count as on time.
- The ticket filter goes by train type and section. It does not know supplements, saver fares bound to one train, or every local exception. Steam and mountain railways are left out.
- Alerts only work while the page is open. Background push needs HTTPS hosting and a server-side trip store.

## Data

Past delays: Deutsche Bahn, CC BY 4.0, via [piebro/deutsche-bahn-data](https://github.com/piebro/deutsche-bahn-data).
Weather: Deutscher Wetterdienst, forecasts via [Bright Sky](https://brightsky.dev). Holidays: [OpenHolidays](https://www.openholidaysapi.org).
Trips and live data: [Transitous sources](https://transitous.org/sources/), OpenStreetMap contributors.
Live platforms, notices, live times and expected occupancy: Deutsche Bahn, via bahn.de's own web API (unofficial, no key).
Platform maps and tunnels (`models/platforms.json.gz`, `models/tunnels.npz`): © OpenStreetMap contributors, [ODbL](https://opendatacommons.org/licenses/odbl/).
Mobile coverage (`models/coverage.npz`): © Bundesnetzagentur, as of June 2026; grid © GeoBasis-DE / BKG (2025).
Phone measurements: Bundesnetzagentur, [Breitbandmessung](https://www.breitbandmessung.de/datenportal/downloads). Not included here, because its terms do not clearly allow passing them on; `ml/signal.py` fetches them for your own use.
Map: [OpenFreeMap](https://openfreemap.org). Bundled in `app/static`: [MapLibre GL JS](https://maplibre.org) (BSD), [Archivo](https://github.com/Omnibus-Type/Archivo) (OFL).

## License

Code: [MIT](LICENSE). The files in `models/` are derived from Deutsche Bahn data (CC BY 4.0), so keep the attribution above.
