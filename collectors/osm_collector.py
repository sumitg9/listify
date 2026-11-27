import os
import re
import time

import requests

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
OVERPASS_URL = "https://overpass-api.de/api/interpreter"
USER_AGENT = os.getenv(
    "LBC_USER_AGENT",
    "LocalBusinessCollector/1.0 (local research tool; contact: maintainer@example.org)",
)

CATEGORY_TAGS = {
    "Restaurants & Cafes": {
        "amenity": ["restaurant", "cafe", "fast_food", "food_court", "ice_cream"],
    },
    "Grocery & Convenience": {
        "shop": ["supermarket", "convenience", "greengrocer", "butcher", "bakery", "beverages"],
    },
    "Clothing & Fashion": {
        "shop": ["clothes", "fashion", "shoes", "jewelry", "tailor", "fabric"],
    },
    "Healthcare": {
        "amenity": ["hospital", "clinic", "doctors", "dentist", "pharmacy"],
        "healthcare": ["doctor", "dentist", "clinic", "hospital", "pharmacy"],
    },
    "Education": {
        "amenity": ["school", "college", "university", "kindergarten", "language_school", "music_school"],
    },
    "Hotels & Guest Houses": {
        "tourism": ["hotel", "guest_house", "hostel", "motel", "apartment"],
    },
    "Automobile Services": {
        "shop": ["car", "car_repair", "car_parts", "motorcycle", "tyres"],
        "amenity": ["fuel"],
    },
    "Home & Repair Services": {
        "craft": ["electrician", "plumber", "carpenter", "painter", "roofer", "glaziery"],
        "shop": ["hardware", "doityourself", "locksmith"],
    },
    "Professional Offices": {
        "office": ["company", "lawyer", "accountant", "architect", "consulting", "estate_agent", "insurance"],
    },
    "Shopping & Retail": {
        "shop": ["electronics", "mobile_phone", "department_store", "variety_store", "furniture", "computer", "optician"],
    },
    "Beauty & Fitness": {
        "shop": ["beauty", "hairdresser", "cosmetics"],
        "leisure": ["fitness_centre", "sports_centre"],
    },
    "Travel & Tourism": {
        "tourism": ["travel_agency", "information", "attraction"],
        "office": ["travel_agent"],
    },
}


def _retry_delay_seconds(attempt, response=None):
    if response is not None:
        retry_after = response.headers.get("Retry-After", "").strip()
        if retry_after.isdigit():
            return min(int(retry_after), 30)
    return 3 * (attempt + 1)


def _request_with_retry(url, *, params=None, data=None, timeout=90, attempts=3):
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    last_error = None
    for attempt in range(attempts):
        response = None
        try:
            if data is not None:
                response = requests.post(url, data=data, headers=headers, timeout=timeout)
            else:
                response = requests.get(url, params=params, headers=headers, timeout=timeout)
            response.raise_for_status()
            return response
        except requests.RequestException as exc:
            last_error = exc
            if attempt < attempts - 1:
                time.sleep(_retry_delay_seconds(attempt, response=response))
    raise RuntimeError(f"Public map service request failed after {attempts} attempts: {last_error}")


def geocode_place(place):
    """Resolve a place once using Nominatim and return its bounding box and OSM identity."""
    response = _request_with_retry(
        NOMINATIM_URL,
        params={"q": place, "format": "jsonv2", "limit": 1, "addressdetails": 1},
        timeout=30,
    )
    results = response.json()
    if not results:
        raise ValueError(f"Could not find '{place}'. Try a more specific place name.")
    item = results[0]
    # Nominatim boundingbox order: south, north, west, east
    south, north, west, east = [float(x) for x in item["boundingbox"]]
    osm_id_raw = item.get("osm_id")
    return {
        "display_name": item.get("display_name", place),
        "south": south,
        "west": west,
        "north": north,
        "east": east,
        "lat": float(item["lat"]),
        "lon": float(item["lon"]),
        "osm_type": item.get("osm_type"),
        "osm_id": int(osm_id_raw) if osm_id_raw is not None else None,
    }


def _overpass_area_id(location):
    """Convert a Nominatim relation/way into an Overpass area ID, if supported."""
    osm_type = location.get("osm_type")
    osm_id = location.get("osm_id")
    if osm_id is None:
        return None
    if osm_type == "relation":
        return 3600000000 + int(osm_id)
    if osm_type == "way":
        return 2400000000 + int(osm_id)
    return None


def resolve_boundary_mode(location, boundary_mode="area"):
    """Return the effective Overpass boundary mode ('area' or 'bbox') for a location."""
    if boundary_mode == "area" and _overpass_area_id(location) is not None:
        return "area"
    return "bbox"


def _build_query(location, selected_categories, boundary_mode="area"):
    effective_mode = resolve_boundary_mode(location, boundary_mode)
    area_id = _overpass_area_id(location) if effective_mode == "area" else None
    filter_scope = (
        "(area.searchArea)"
        if area_id is not None
        else f'({location["south"]},{location["west"]},{location["north"]},{location["east"]})'
    )

    selectors = set()
    for category in selected_categories:
        for key, values in CATEGORY_TAGS.get(category, {}).items():
            # Only named objects; use regex-escaped values.
            pattern = "|".join(re.escape(v) for v in values)
            selectors.add(f'nwr["name"]["{key}"~"^({pattern})$"]{filter_scope};')
    if not selectors:
        raise ValueError("No supported OSM tags found for the selected categories.")

    prefix = f"area({area_id})->.searchArea;" if area_id is not None else ""
    return f"[out:json][timeout:90];{prefix}(" + "".join(sorted(selectors)) + ");out center tags;"


def collect_businesses(location, selected_categories, boundary_mode="area"):
    """Query Overpass for named OSM objects in the selected categories and area."""
    query = _build_query(location, selected_categories, boundary_mode=boundary_mode)
    response = _request_with_retry(OVERPASS_URL, data={"data": query}, timeout=120)
    payload = response.json()
    elements = payload.get("elements", [])
    # Keep one copy per OSM object.
    unique = {}
    for element in elements:
        key = (element.get("type"), element.get("id"))
        unique[key] = element
    return list(unique.values())
