from difflib import SequenceMatcher
import os
import re
import time

import requests

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
NOMINATIM_LOOKUP_URL = "https://nominatim.openstreetmap.org/lookup"
PHOTON_URL = "https://photon.komoot.io/api/"
OVERPASS_URL = "https://overpass-api.de/api/interpreter"
DEFAULT_CONTACT_EMAIL = os.getenv("LBC_CONTACT_EMAIL", "sumitg9@gmail.com")
USER_AGENT = os.getenv(
    "LBC_USER_AGENT",
    f"LocalBusinessCollector/1.0 (local research tool; contact: {DEFAULT_CONTACT_EMAIL})",
)
RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}
PHOTON_OSM_TYPE_MAP = {"N": "node", "W": "way", "R": "relation"}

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


def _build_user_agent(contact_email=None):
    cleaned = (contact_email or "").strip()
    if cleaned and cleaned != DEFAULT_CONTACT_EMAIL:
        return f"LocalBusinessCollector/1.0 (local research tool; contact: {cleaned})"
    return USER_AGENT


def _request_with_retry(
    url,
    *,
    params=None,
    data=None,
    timeout=90,
    attempts=3,
    user_agent=None,
):
    headers = {
        "User-Agent": user_agent or USER_AGENT,
        "Accept": "application/json",
    }
    last_error = None
    for attempt in range(attempts):
        response = None
        try:
            if data is not None:
                response = requests.post(url, data=data, headers=headers, timeout=timeout)
            else:
                response = requests.get(url, params=params, headers=headers, timeout=timeout)
            if response.status_code == 403:
                raise RuntimeError(
                    "Nominatim/Overpass rejected the request with 403 Forbidden. "
                    "Ensure a valid contact email (not an example.org placeholder) is set in the sidebar or LBC_USER_AGENT."
                )
            response.raise_for_status()
            return response
        except requests.HTTPError as exc:
            last_error = exc
            status = exc.response.status_code if exc.response is not None else None
            if status not in RETRYABLE_STATUS_CODES or attempt >= attempts - 1:
                break
            time.sleep(_retry_delay_seconds(attempt, response=response))
        except requests.RequestException as exc:
            last_error = exc
            if attempt < attempts - 1:
                time.sleep(_retry_delay_seconds(attempt, response=response))
    raise RuntimeError(f"Public map service request failed: {last_error}")


def _nominatim_item_to_location(item, fallback_name, resolved_via=None):
    # Nominatim boundingbox order: south, north, west, east
    south, north, west, east = [float(x) for x in item["boundingbox"]]
    osm_id_raw = item.get("osm_id")
    location = {
        "display_name": item.get("display_name", fallback_name),
        "south": south,
        "west": west,
        "north": north,
        "east": east,
        "lat": float(item["lat"]),
        "lon": float(item["lon"]),
        "osm_type": item.get("osm_type"),
        "osm_id": int(osm_id_raw) if osm_id_raw is not None else None,
    }
    if resolved_via:
        location["resolved_via"] = resolved_via
    return location


def _score_photon_feature(feature, primary_query, context_tokens):
    props = feature.get("properties", {})
    name = str(props.get("name") or "").strip()
    if not name:
        return None

    place_type = str(props.get("type") or "").lower()
    primary_lower = primary_query.lower()
    # Avoid matching an entire state/country when the user asked for a city/locality typo.
    if place_type in ("state", "country") and name.lower() != primary_lower:
        return None

    similarity = SequenceMatcher(None, primary_lower, name.lower()).ratio()
    if similarity < 0.45:
        return None

    type_weights = {
        "city": 30,
        "locality": 28,
        "district": 25,
        "county": 20,
        "street": 10,
        "house": -15,
    }
    score = similarity * 50 + type_weights.get(place_type, 5)

    haystack = " ".join(
        str(props.get(k) or "").lower()
        for k in ("state", "county", "district", "city", "country")
    )
    for token in context_tokens:
        if token in haystack:
            score += 25

    if props.get("osm_type") in ("R", "W"):
        score += 5
    return score


def _photon_feature_to_location(feature, fallback_name):
    props = feature.get("properties", {})
    coords = feature.get("geometry", {}).get("coordinates") or [0.0, 0.0]
    lon, lat = float(coords[0]), float(coords[1])
    extent = props.get("extent")
    if isinstance(extent, list) and len(extent) == 4:
        # Photon extent order: [west, north, east, south]
        west, north, east, south = [float(x) for x in extent]
    else:
        south, west, north, east = lat - 0.02, lon - 0.02, lat + 0.02, lon + 0.02

    display_parts = [
        props.get("name"),
        props.get("county"),
        props.get("state"),
        props.get("country"),
    ]
    display_name = ", ".join(str(p) for p in display_parts if p) or fallback_name
    osm_id_raw = props.get("osm_id")
    return {
        "display_name": display_name,
        "south": south,
        "west": west,
        "north": north,
        "east": east,
        "lat": lat,
        "lon": lon,
        "osm_type": PHOTON_OSM_TYPE_MAP.get(props.get("osm_type")),
        "osm_id": int(osm_id_raw) if osm_id_raw is not None else None,
        "resolved_via": "photon_fallback",
    }


def _fallback_geocode_photon(place, email, user_agent):
    parts = [p.strip() for p in place.split(",") if p.strip()]
    if not parts:
        return None
    primary = parts[0]
    context_tokens = [p.lower() for p in parts[1:]]

    response = _request_with_retry(
        PHOTON_URL,
        params={"q": primary, "limit": 8},
        timeout=20,
        attempts=2,
        user_agent=user_agent,
    )
    features = response.json().get("features", [])
    scored = []
    for feature in features:
        score = _score_photon_feature(feature, primary, context_tokens)
        if score is not None:
            scored.append((score, feature))
    if not scored:
        return None

    scored.sort(key=lambda item: item[0], reverse=True)
    best_feature = scored[0][1]
    props = best_feature.get("properties", {})

    canonical_query = ", ".join(
        str(p)
        for p in (props.get("name"), props.get("state"), props.get("country"))
        if p
    )
    if canonical_query:
        nom_params = {"q": canonical_query, "format": "jsonv2", "limit": 1, "addressdetails": 1}
        if email:
            nom_params["email"] = email
        nom_resp = _request_with_retry(
            NOMINATIM_URL,
            params=nom_params,
            timeout=30,
            attempts=2,
            user_agent=user_agent,
        )
        nom_results = nom_resp.json()
        if nom_results:
            return _nominatim_item_to_location(
                nom_results[0], place, resolved_via="photon_fallback"
            )

    osm_letter = props.get("osm_type")
    osm_id_raw = props.get("osm_id")
    if osm_letter in PHOTON_OSM_TYPE_MAP and osm_id_raw is not None:
        lookup_params = {"osm_ids": f"{osm_letter}{osm_id_raw}", "format": "jsonv2"}
        if email:
            lookup_params["email"] = email
        lookup_resp = _request_with_retry(
            NOMINATIM_LOOKUP_URL,
            params=lookup_params,
            timeout=30,
            attempts=2,
            user_agent=user_agent,
        )
        lookup_results = lookup_resp.json()
        if lookup_results:
            return _nominatim_item_to_location(
                lookup_results[0], place, resolved_via="photon_fallback"
            )

    return _photon_feature_to_location(best_feature, place)


def geocode_place(place, contact_email=None):
    """Resolve a place using Nominatim, with a typo-tolerant Photon fallback."""
    email = (contact_email or DEFAULT_CONTACT_EMAIL).strip()
    user_agent = _build_user_agent(email)
    params = {"q": place, "format": "jsonv2", "limit": 1, "addressdetails": 1}
    if email:
        params["email"] = email
    response = _request_with_retry(
        NOMINATIM_URL,
        params=params,
        timeout=30,
        user_agent=user_agent,
    )
    results = response.json()
    if results:
        return _nominatim_item_to_location(results[0], place)

    try:
        fallback = _fallback_geocode_photon(place, email, user_agent)
        if fallback is not None:
            return fallback
    except RuntimeError:
        pass

    raise ValueError(f"Could not find '{place}'. Check spelling or try a more specific place name.")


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


def collect_businesses(location, selected_categories, boundary_mode="area", contact_email=None):
    """Query Overpass for named OSM objects in the selected categories and area."""
    query = _build_query(location, selected_categories, boundary_mode=boundary_mode)
    response = _request_with_retry(
        OVERPASS_URL,
        data={"data": query},
        timeout=120,
        user_agent=_build_user_agent(contact_email),
    )
    payload = response.json()
    elements = payload.get("elements", [])
    # Keep one copy per OSM object.
    unique = {}
    for element in elements:
        key = (element.get("type"), element.get("id"))
        unique[key] = element
    return list(unique.values())
