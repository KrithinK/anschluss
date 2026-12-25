"""Turn piebro's monthly files into clean training data.

A stop counts only if the feed was fetched AFTER the event. Otherwise the stored
delay is an old forecast, not the outcome (a big problem from mid-2026 on).
"""
import json
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parent.parent
D = ROOT / "data"


def main():
    c = duckdb.connect()
    c.execute(f"set memory_limit='9GB'; set preserve_insertion_order=false; set temp_directory='{D}/tmp'; set TimeZone='UTC'")
    c.execute(f"""create temp table last_seen as
      select id, max(timezone('Europe/Berlin', snapshot_timestamp::timestamp at time zone 'UTC')) seen
      from read_parquet('{D}/change/*.parquet') group by 1""")
    c.execute(f"""create temp table s as
      select distinct on (p.id) train_line_ride_id || '-' || split_part(p.id,'-',-2) ride, ltrim(p.eva,'0') eva, train_line_station_num stop_no,
        ltrim(train_number,'0') num,
        case when train_type in ('ICE','IC','EC','ECE','RJ','RJX','NJ','EN','TGV','FLX') or line_number is null then upper(train_type)
             when regexp_matches(line_number,'^[A-Za-z]') then upper(replace(line_number,' ',''))
             else upper(train_type) || line_number end line,
        arrival_planned_time ap, departure_planned_time dp,
        case when not arrival_is_canceled and seen >= arrival_change_time then date_diff('minute',ap,arrival_change_time) end ya,
        case when not departure_is_canceled and seen >= departure_change_time then date_diff('minute',dp,departure_change_time) end yd
      from read_parquet('{D}/stops/*.parquet') p join last_seen using(id)
      where train_type <> 'Bus' and not is_additional_stop""")
    c.execute(f"""copy (
      select ride, eva, stop_no, num, line, 0::tinyint is_dep, ap t, ya::int y from s where ya between -20 and 300
      union all
      select ride, eva, stop_no, num, line, 1::tinyint, dp, yd::int from s where yd between -20 and 300
      ) to '{D}/events.parquet' (format parquet)""")
    print(c.execute(f"select count(*) n, count(distinct eva) stations, min(t), max(t), round(avg(y),2) mean, round(avg((y>=6)::int),3) late from '{D}/events.parquet'").df().to_string())
    print(c.execute(f"select extract(hour from t) h, count(*) n, round(avg(y),2) mean, round(avg((y=0)::int),2) zero from '{D}/events.parquet' group by 1 order by 1").df().T.to_string())

    # Station coordinates (DB StaDa, CC BY 4.0) to match the journey planner's stops
    out = {}
    rows = c.execute(f"select response_data from read_parquet('{D}/raw/stations_source.parquet') where api_name='station-data/v2/stations'").fetchall()
    for (txt,) in rows:
        for st in json.loads(txt).get("result", []) if txt else []:
            for e in st.get("evaNumbers", []):
                g = (e.get("geographicCoordinates") or {}).get("coordinates")
                if g:
                    out[str(e["number"])] = {"name": st["name"], "lat": g[1], "lon": g[0], "ifopt": st.get("ifopt")}
    known = {r[0] for r in c.execute(f"select distinct eva from '{D}/events.parquet'").fetchall()}
    out = {k: v for k, v in out.items() if k in known}
    (ROOT / "models/stations.json").write_text(json.dumps(out, ensure_ascii=False))
    print("stations with coordinates:", len(out), "of", len(known))


if __name__ == "__main__":
    main()
