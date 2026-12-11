"""Extract Vietnam's places from an Overture Maps release into app/data/overture/places_vn.sqlite.

Run from travelmate/ (DuckDB is only needed here, not by the app):
    uv run --with duckdb python scripts/import_overture_places.py            # latest release
    uv run --with duckdb python scripts/import_overture_places.py 2026-11-18.0 --out places.sqlite

It reads Overture's public S3 bucket (no account, no key), keeps food, stays and sights in Vietnam,
drops junk and duplicates (app/tools/places/overture_places.py), and prints what it kept.
"""

# Trích địa điểm Việt Nam từ một bản phát hành Overture Maps thành file SQLite cho app.

import argparse
import json
import sys
import time
import urllib.request
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.tools.places.overture_places import DEFAULT_PATH, KINDS, dedupe, keep, write_store  # noqa: E402

CATALOG = "https://stac.overturemaps.org/catalog.json"
BUCKET = "s3://overturemaps-us-west-2/release/{release}/theme=places/type=place/*"
VIETNAM = (102.1, 8.2, 109.5, 23.4)  # lon/lat box; rows outside Vietnam are dropped by their address country


def latest_release():
    with urllib.request.urlopen(CATALOG, timeout=30) as response:
        return json.load(response)["latest"]


def extract(release):
    import duckdb

    con = duckdb.connect()
    con.execute("INSTALL httpfs; LOAD httpfs; SET s3_region='us-west-2';")
    west, south, east, north = VIETNAM
    kinds = ", ".join(f"'{k}'" for k in KINDS)
    cursor = con.execute(f"""
        SELECT id, names.primary AS name, basic_category, taxonomy.primary AS taxonomy, confidence,
               operating_status, (bbox.ymin + bbox.ymax) / 2 AS lat, (bbox.xmin + bbox.xmax) / 2 AS lon,
               websites, phones, addresses[1].freeform AS address, addresses[1].country AS country,
               list_max(list_transform(sources, lambda s: s.update_time)) AS updated
        FROM read_parquet('{BUCKET.format(release=release)}', hive_partitioning=1)
        WHERE bbox.xmin BETWEEN {west} AND {east} AND bbox.ymin BETWEEN {south} AND {north}
          AND basic_category IN ({kinds})
    """)
    columns = [d[0] for d in cursor.description]
    while batch := cursor.fetchmany(50_000):
        yield from (dict(zip(columns, values, strict=True)) for values in batch)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("release", nargs="?", help="Overture release, e.g. 2026-11-18.0 (default: latest)")
    parser.add_argument("--out", default=str(DEFAULT_PATH))
    args = parser.parse_args()
    release = args.release or latest_release()
    started = time.monotonic()
    raw = 0
    kept = []
    for row in extract(release):
        raw += 1
        if (clean := keep(row)) is not None:
            kept.append(clean)
    rows = dedupe(kept)
    write_store(rows, args.out, release)
    size = Path(args.out).stat().st_size / 1e6
    print(f"Overture {release}: {raw} rows in the box, {len(kept)} kept, {len(rows)} after duplicates; "
          f"{size:.1f} MB in {time.monotonic() - started:.0f} s -> {args.out}")
    for (category, kind), n in sorted(Counter((r["category"], r["type"]) for r in rows).items()):
        print(f"  {category:10} {kind:12} {n}")


if __name__ == "__main__":
    main()
