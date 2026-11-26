import json
import re
from datetime import datetime, timezone

import pandas as pd

def _first(tags, *keys):
    for key in keys:
        value = tags.get(key)
        if value:
            return str(value).strip()
    return ""

def _category(tags):
    for key, value in tags.items():
        if key in ("amenity", "shop", "office", "craft", "healthcare", "tourism", "leisure"):
            return f"{key}: {value.replace('_', ' ').title()}"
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

def records_to_dataframe(elements):
    rows = []
    collected_at = datetime.now(timezone.utc).isoformat()
    for el in elements:
        tags = el.get("tags", {})
        lat, lon = _coords(el)
        rows.append({
            "business_name": _first(tags, "name"),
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
            "osm_type": el.get("type", ""),
            "osm_id": el.get("id", ""),
            "source": "OpenStreetMap",
            "source_url": f"https://www.openstreetmap.org/{el.get('type','')}/{el.get('id','')}",
            "collected_at_utc": collected_at,
            "raw_tags": json.dumps(tags, ensure_ascii=False),
        })
    df = pd.DataFrame(rows)
    if not df.empty:
        df["business_name"] = df["business_name"].fillna("").astype(str).str.strip()
        df = df[df["business_name"] != ""]
        df = df.drop_duplicates(subset=["osm_type", "osm_id"]).reset_index(drop=True)
    return df

def _coords(element):
    if "lat" in element and "lon" in element:
        return element.get("lat"), element.get("lon")
    center = element.get("center", {})
    return center.get("lat"), center.get("lon")

def _normalize_name(name):
    return re.sub(r"[^a-z0-9]+", "", str(name).lower())

def find_duplicates(df):
    if df.empty or len(df) < 2:
        return pd.DataFrame(columns=["business_1", "business_2", "distance_approx_m"])
    rows = []
    data = df.reset_index(drop=True)
    # Lightweight same-name and nearby check; intentionally flags candidates, never merges.
    for i in range(len(data)):
        name_i = _normalize_name(data.iloc[i]["business_name"])
        lat_i, lon_i = data.iloc[i]["latitude"], data.iloc[i]["longitude"]
        if not name_i or pd.isna(lat_i) or pd.isna(lon_i):
            continue
        for j in range(i + 1, len(data)):
            name_j = _normalize_name(data.iloc[j]["business_name"])
            lat_j, lon_j = data.iloc[j]["latitude"], data.iloc[j]["longitude"]
            if name_i != name_j or pd.isna(lat_j) or pd.isna(lon_j):
                continue
            # Equirectangular approximation, suitable only for flagging nearby candidates.
            import math
            x = math.radians(float(lon_j) - float(lon_i)) * math.cos(math.radians((float(lat_i)+float(lat_j))/2))
            y = math.radians(float(lat_j) - float(lat_i))
            distance = 6371000 * math.sqrt(x*x + y*y)
            if distance <= 250:
                rows.append({
                    "business_1": data.iloc[i]["business_name"],
                    "business_2": data.iloc[j]["business_name"],
                    "distance_approx_m": round(distance, 1),
                })
    return pd.DataFrame(rows)
