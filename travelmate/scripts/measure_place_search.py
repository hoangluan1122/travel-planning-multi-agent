"""Measure place search latency (p50/p95) through the real API route, cold and warm.

    uv run python scripts/measure_place_search.py --runs 5 --out latency.json

Each cold run builds a new app with an empty throwaway SQLite file and a new OpenDataProvider, so no
cache of any kind (process memory, database, HTTP) is shared with earlier runs: the time is the live
map/photo sources'. Warm runs repeat the same search on that app (process memory, else the database);
"restart" runs open a new app on the same database file (what a restarted server sees).

Real network (Photon/Nominatim/Overpass/Wikipedia, keyless). Never touches the product database.
"""

import argparse
import json
import math
import statistics
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from app.main import CachingProvider, Settings, create_app  # noqa: E402
from app.memory.store import Store  # noqa: E402
from app.tools.places.open_data_provider import OpenDataProvider  # noqa: E402

CITIES = ("Huế", "Đà Nẵng", "Đà Lạt")
GROUPS = {"attraction": "tham quan", "restaurant": "ăn uống", "hotel": "lưu trú"}


def app_on(db):
    store = Store(db)
    provider = CachingProvider(OpenDataProvider(), store, "open_data")
    settings = Settings(_env_file=None, travelmate_place_warmup=False)  # measure searches, not the warm-up
    return TestClient(create_app(settings, provider=provider, store=store))


def timed(client, city, group, limit):
    started = time.perf_counter()
    response = client.post("/api/v1/places/search", json={"destination": city, "category": group, "limit": limit})
    seconds = time.perf_counter() - started
    body = response.json() if response.status_code == 200 else {}
    return seconds, response.status_code, len(body.get("places", []))


def nearest_rank(values, q):
    ordered = sorted(values)
    return ordered[max(0, math.ceil(q * len(ordered)) - 1)]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--out", default="")
    args = parser.parse_args()
    rows = []
    for city in CITIES:
        for group in GROUPS:
            cold, warm, restart, counts = [], [], [], set()
            for _ in range(args.runs):
                with tempfile.TemporaryDirectory() as tmp:
                    db = Path(tmp) / "measure.sqlite3"
                    with app_on(db) as client:
                        seconds, status, count = timed(client, city, group, args.limit)
                        cold.append(seconds)
                        counts.add((status, count))
                        seconds, status, count = timed(client, city, group, args.limit)
                        warm.append(seconds)
                        counts.add((status, count))
                    with app_on(db) as client:
                        restart.append(timed(client, city, group, args.limit)[0])
            row = {"city": city, "group": GROUPS[group], "runs": args.runs, "results": sorted(counts)}
            for name, values in (("cold", cold), ("warm", warm), ("restart", restart)):
                row[name] = {"p50": round(statistics.median(values), 2), "p95": round(nearest_rank(values, 0.95), 2),
                             "all": [round(v, 2) for v in values]}
            rows.append(row)
            print(f"{city:8} {GROUPS[group]:9} cold p50 {row['cold']['p50']:5.2f} p95 {row['cold']['p95']:5.2f} | "
                  f"warm p50 {row['warm']['p50']:5.2f} p95 {row['warm']['p95']:5.2f} | "
                  f"restart p50 {row['restart']['p50']:5.2f} p95 {row['restart']['p95']:5.2f} | "
                  f"(status, places) {sorted(counts)}", flush=True)
    if args.out:
        Path(args.out).write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
