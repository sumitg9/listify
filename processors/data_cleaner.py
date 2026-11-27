from collections import defaultdict
from datetime import datetime, timezone
import json
import math
import re
import unicodedata

import pandas as pd

CATEGORY_KEYS = (
    "amenity",
    "shop",
    "office",
    "craft",
    "healthcare",
    "tourism",
    "leisure",
)

RECORD_COLUMNS = [
    "business_name",
    "category",
    "address",
    "locality",
    "city",
    "postcode",
    "phone",
    "email",
    "website",
    "opening_hours",
    "latitude",
    "longitude",
    "osm_type",
    "osm_id",
    "source",
    "source_url",
    "collected_at_utc",
    "raw_tags",
]


def _first(tags, *keys):
    for key in keys:
        value = tags.get(key)
        if value:
            return str(value).strip()
    return ""


def _category(tags):
    for key in CATEGORY_KEYS:
        value = tags.get(key)
        if value:
            return f"{key}: {str(value).replace('_', ' ').title()}"
    return "Other"


def _address(tags):
    parts = [
        _first(tags, "addr:housenumber"),
        _first(tags, "addr:street"),
        _first(tags, "addr:suburb", "addr:neighbourhood"),
        _first(tags, "addr:city", "addr:town", "addr:village"),
        _first(tags, "addr:postcode"),
    ]
    return ", ".join(p for p in parts if p)


def extract_coords(element):
    """Return (lat, lon) from a node element or a way/relation center."""
    if "lat" in element and "lon" in element:
        return element.get("lat"), element.get("lon")
    center = element.get("center", {})
    return center.get("lat"), center.get("lon")


def normalize_element(element, collected_at=None):
    """Normalize a raw Overpass element into a flat record dict, or None if unnamed."""
    tags = element.get("tags", {}) or {}
    business_name = _first(tags, "name")
    if not business_name:
        return None

    osm_type = str(element.get("type", "") or "").strip()
    osm_id = str(element.get("id", "") or "").strip()
    lat, lon = extract_coords(element)
    timestamp = collected_at or datetime.now(timezone.utc).isoformat()

    return {
        "business_name": business_name,
        "category": _category(tags),
        "address": _address(tags),
        "locality": _first(tags, "addr:suburb", "addr:neighbourhood"),
        "city": _first(tags, "addr:city", "addr:town", "addr:village"),
        "postcode": _first(tags, "addr:postcode"),
        "phone": _first(tags, "contact:phone", "phone"),
        "email": _first(tags, "contact:email", "email"),
        "website": _first(tags, "contact:website", "website"),
        "opening_hours": _first(tags, "opening_hours"),
        "latitude": lat,
        "longitude": lon,
        "osm_type": osm_type,
        "osm_id": osm_id,
        "source": "OpenStreetMap",
        "source_url": f"https://www.openstreetmap.org/{osm_type}/{osm_id}",
        "collected_at_utc": timestamp,
        "raw_tags": json.dumps(tags, ensure_ascii=False),
    }


def normalize_records(elements, collected_at=None):
    """Normalize and deduplicate Overpass elements by (osm_type, osm_id)."""
    timestamp = collected_at or datetime.now(timezone.utc).isoformat()
    deduped = {}
    for element in elements:
        record = normalize_element(element, collected_at=timestamp)
        if record is None:
            continue
        key = (record["osm_type"], record["osm_id"])
        deduped[key] = record
    return list(deduped.values())


def records_to_dataframe(elements):
    """Convert raw Overpass elements into a cleaned, deduplicated DataFrame."""
    records = normalize_records(elements)
    if not records:
        return pd.DataFrame(columns=RECORD_COLUMNS)
    return pd.DataFrame(records, columns=RECORD_COLUMNS)


def _normalize_name(name):
    normalized = unicodedata.normalize("NFKC", str(name)).casefold()
    # Keep Unicode letters, numbers, and combining marks (important for Indic scripts).
    return "".join(
        ch for ch in normalized if unicodedata.category(ch)[0] in ("L", "N", "M")
    )


def _approx_distance_m(lat1, lon1, lat2, lon2):
    x = math.radians(lon2 - lon1) * math.cos(math.radians((lat1 + lat2) / 2))
    y = math.radians(lat2 - lat1)
    return 6371000 * math.sqrt(x * x + y * y)


def find_duplicates(df, max_distance_m=250.0):
    """Flag nearby records sharing a normalized name without merging them."""
    columns = [
        "business_1",
        "business_2",
        "category_1",
        "category_2",
        "distance_approx_m",
    ]
    if df.empty or len(df) < 2:
        return pd.DataFrame(columns=columns)

    data = df.reset_index(drop=True)
    buckets = defaultdict(list)
    for idx, row in data.iterrows():
        norm_name = _normalize_name(row["business_name"])
        lat, lon = row["latitude"], row["longitude"]
        if not norm_name or pd.isna(lat) or pd.isna(lon):
            continue
        buckets[norm_name].append((idx, float(lat), float(lon)))

    rows = []
    for indices in buckets.values():
        if len(indices) < 2:
            continue
        for pos in range(len(indices)):
            i, lat_i, lon_i = indices[pos]
            for pos2 in range(pos + 1, len(indices)):
                j, lat_j, lon_j = indices[pos2]
                distance = _approx_distance_m(lat_i, lon_i, lat_j, lon_j)
                if distance <= max_distance_m:
                    rows.append({
                        "business_1": data.iloc[i]["business_name"],
                        "business_2": data.iloc[j]["business_name"],
                        "category_1": data.iloc[i]["category"],
                        "category_2": data.iloc[j]["category"],
                        "distance_approx_m": round(distance, 1),
                    })
    return pd.DataFrame(rows, columns=columns)


def slugify_place(place, fallback="collection"):
    """Create a filesystem-safe slug from a place name for export filenames."""
    normalized = unicodedata.normalize("NFKD", str(place or ""))
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "_", ascii_text).strip("_")
    return slug or fallback
