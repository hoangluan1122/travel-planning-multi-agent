"""Places from Overture Maps, read from a local SQLite extract (no network at request time).

Overture publishes every place of the world each month (mostly Meta business pages, plus Microsoft,
Foursquare and others) under CDLA-Permissive-2.0. scripts/import_overture_places.py keeps the
Vietnamese part that a traveller needs (food, stays, sights), drops junk and duplicates with the
functions below, and writes app/data/overture/places_vn.sqlite. GeoPlaceService asks this store first
for food and stays (it has far more cafés and restaurants than OpenStreetMap) and falls back to it
for sights when OpenStreetMap does not answer. No file, no Overture: the app works as before.
"""

# Địa điểm từ Overture Maps, đọc từ một file SQLite có sẵn trên máy chủ (không gọi mạng khi tìm).
# File được trích mỗi tháng bằng scripts/import_overture_places.py: chỉ phần Việt Nam, chỉ quán ăn,
# chỗ ở, điểm tham quan, đã bỏ rác và bản trùng bằng các hàm trong file này.

import math
import re
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from app.core.models import Place
from app.tools.places.osm_places import distance_m, normalized, safe_web_url

DEFAULT_PATH = Path(__file__).resolve().parents[2] / "data" / "overture" / "places_vn.sqlite"
ATTRIBUTION = "© Overture Maps Foundation, CDLA-Permissive-2.0 (overturemaps.org)"
SOURCE_URL = "https://docs.overturemaps.org/guides/places/"

# Overture basic_category -> (our category, our type). Types match FOOD_TYPES / STAY_TYPES / PHOTO_KINDS.
KINDS = {
    "restaurant": ("restaurant", "restaurant"),
    "casual_eatery": ("restaurant", "restaurant"),
    "food_and_drink": ("restaurant", "restaurant"),
    "fast_food_restaurant": ("restaurant", "fast_food"),
    "food_truck_stand": ("restaurant", "fast_food"),
    "food_court": ("restaurant", "food_court"),
    "cafe": ("restaurant", "cafe"),
    "coffee_shop": ("restaurant", "cafe"),
    "non_alcoholic_beverage_venue": ("restaurant", "cafe"),
    "smoothie_juice_bar": ("restaurant", "cafe"),
    "bakery": ("restaurant", "bakery"),
    "bar": ("restaurant", "bar"),
    "hotel": ("hotel", "hotel"),
    "lodging": ("hotel", "lodging"),
    "private_lodging": ("hotel", "guest_house"),
    "bed_and_breakfast": ("hotel", "guest_house"),
    "hostel": ("hotel", "hostel"),
    "motel": ("hotel", "motel"),
    "resort": ("hotel", "resort"),
    "campground": ("hotel", "camp_site"),
    "buddhist_place_of_worship": ("heritage", "temple"),
    "historic_site": ("attraction", "monument"),
    "museum": ("attraction", "museum"),
    "art_gallery": ("attraction", "gallery"),
    "amusement_park": ("attraction", "theme_park"),
    "zoo": ("attraction", "zoo"),
    "aquarium": ("attraction", "aquarium"),
    "park": ("attraction", "park"),
    "beach": ("attraction", "beach"),
    "landmark_and_historical_building": ("attraction", "monument"),
}
# Pages of businesses are noisier than map data: a sight must be surer than a café.
MIN_CONFIDENCE = {"restaurant": 0.6, "hotel": 0.6, "heritage": 0.7, "attraction": 0.7}
PHONE_IN_NAME = re.compile(r"\d[\d .-]{5,}\d")
MAX_NAME = 70
SAME_PLACE_M = 150
# Keywords the planner and the place agent search by, matched to Overture's English taxonomy as well
# as to names. shortcut: a few common Vietnamese food words; add more when searches miss.
KEYWORD_TAXONOMY = {
    "hai san": "seafood", "chay": "vegetarian", "thuan chay": "vegan", "lau": "hot_pot", "nuong": "barbecue",
    "ca phe": "coffee", "cafe": "coffee", "banh mi": "sandwich", "pho": "noodle", "bun": "noodle", "che": "dessert",
    "kem": "ice_cream", "bia": "beer", "chua": "buddhist", "bao tang": "museum", "bien": "beach",
}


def plain(text):
    """Lower case, no Vietnamese accents, single spaces."""
    return " ".join(normalized(text or "").replace("_", " ").split())


def clean_name(name):
    """The name if it reads like a place name, else None (phone numbers, adverts, fragments)."""
    name = " ".join((name or "").split())
    letters = sum(ch.isalpha() for ch in name)
    if letters < 3 or len(name) > MAX_NAME or PHONE_IN_NAME.search(name):
        return None
    return name


def keep(row):
    """A raw Overture row as a store row, or None. row: dict with the columns the import script selects."""
    kind = KINDS.get(row.get("basic_category") or "")
    if kind is None or (row.get("country") or "VN") != "VN":
        return None
    if row.get("operating_status") in {"permanently_closed", "temporarily_closed"}:
        return None
    category, place_type = kind
    name = clean_name(row.get("name"))
    confidence = row.get("confidence") or 0
    if name is None or confidence < MIN_CONFIDENCE[category]:
        return None
    try:
        website = safe_web_url((row.get("websites") or [None])[0])
    except ValueError:
        website = None
    return {
        "id": row["id"], "name": name, "lat": float(row["lat"]), "lon": float(row["lon"]),
        "category": category, "type": place_type, "detail": row.get("taxonomy") or "",
        "confidence": round(float(confidence), 3), "address": (row.get("address") or "").strip()[:300],
        "website": website, "phone": ((row.get("phones") or [None])[0] or None),
        "updated": (row.get("updated") or "")[:10],
    }


def dedupe(rows):
    """One row per place: the same plain name within SAME_PLACE_M keeps its most confident copy."""
    kept, cells = [], {}
    for row in sorted(rows, key=lambda r: -r["confidence"]):
        key = (row["category"], plain(row["name"]))
        cell = (round(row["lat"] * 200), round(row["lon"] * 200))  # ~550 m cells; neighbours checked too
        near = (other for dy in (-1, 0, 1) for dx in (-1, 0, 1)
                for other in cells.get((key, (cell[0] + dy, cell[1] + dx)), []))
        if any(distance_m((row["lat"], row["lon"]), (o["lat"], o["lon"])) <= SAME_PLACE_M for o in near):
            continue
        cells.setdefault((key, cell), []).append(row)
        kept.append(row)
    return kept


SCHEMA = """
CREATE TABLE places (id TEXT PRIMARY KEY, name TEXT NOT NULL, lat REAL NOT NULL, lon REAL NOT NULL,
  category TEXT NOT NULL, type TEXT NOT NULL, detail TEXT, confidence REAL NOT NULL, address TEXT,
  website TEXT, phone TEXT, updated TEXT);
CREATE INDEX places_lat ON places (lat, lon);
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
COLUMNS = ("id", "name", "lat", "lon", "category", "type", "detail", "confidence", "address", "website",
           "phone", "updated")


def write_store(rows, path, release):
    """Write cleaned rows to a new SQLite file at path (replaced if it exists)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    db = sqlite3.connect(path)
    try:
        with db:
            db.executescript(SCHEMA)
            db.executemany(f"INSERT INTO places VALUES ({','.join('?' * len(COLUMNS))})",
                           ([row[c] for c in COLUMNS] for row in rows))
            db.executemany("INSERT INTO meta VALUES (?, ?)", [
                ("release", release), ("built_at", datetime.now(UTC).isoformat()), ("rows", str(len(rows)))])
        db.execute("VACUUM")
    finally:
        db.close()


class OvertureStore:
    """Read-only access to the extract. OvertureStore.load() is None when the file is missing."""

    def __init__(self, path):
        self.path = Path(path)
        self.db = sqlite3.connect(f"file:{self.path.as_posix()}?mode=ro", uri=True, check_same_thread=False)
        self.release = dict(self.db.execute("SELECT key, value FROM meta")).get("release", "")

    @classmethod
    def load(cls, path=DEFAULT_PATH):
        try:
            return cls(path) if Path(path).is_file() else None
        except sqlite3.Error:
            return None

    def nearby(self, location, category, radius_m, keyword="", limit=50):
        """[(Place, distance m, phone)] of a category within radius_m: surest first, then nearest."""
        dy = radius_m / 111_320
        dx = dy / max(0.1, math.cos(math.radians(location.latitude)))
        rows = self.db.execute(
            f"SELECT {','.join(COLUMNS)} FROM places WHERE category = ? AND lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?",
            (category, location.latitude - dy, location.latitude + dy, location.longitude - dx,
             location.longitude + dx),
        ).fetchall()
        wanted = plain(keyword)
        found = []
        for values in rows:
            row = dict(zip(COLUMNS, values, strict=True))
            distance = distance_m((location.latitude, location.longitude), (row["lat"], row["lon"]))
            if distance > radius_m or (wanted and not self.matches(wanted, row)):
                continue
            found.append((row, distance))
        found.sort(key=lambda item: (-round(item[0]["confidence"], 1), item[1], item[0]["id"]))
        return [(self.place(row), distance, row["phone"]) for row, distance in found[:limit]]

    @staticmethod
    def matches(wanted, row):
        """Keyword in the name, or a known keyword whose English taxonomy word is in the category."""
        if wanted in plain(row["name"]):
            return True
        taxonomy = KEYWORD_TAXONOMY.get(wanted)
        return bool(taxonomy) and taxonomy in (row["detail"] or "")

    def place(self, row):
        stamp = datetime.fromisoformat(row["updated"]).replace(tzinfo=UTC) if row["updated"] else None
        fields = ["name", "latitude", "longitude", "types"] + (["address"] if row["address"] else []) \
            + (["website_url"] if row["website"] else [])
        return Place(
            id=f"overture:{row['id']}", name=row["name"], address=row["address"] or "",
            latitude=row["lat"], longitude=row["lon"], source="overture", source_url=SOURCE_URL,
            attribution=ATTRIBUTION, fetched_at=stamp, types=[row["type"]], coordinate_kind="point",
            website_url=row["website"],
            field_sources={field: f"overture:{self.release}" for field in fields},
        )
