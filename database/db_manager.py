from contextlib import contextmanager
from pathlib import Path
import sqlite3

import pandas as pd

from processors.data_cleaner import normalize_records

DB_PATH = Path(__file__).resolve().parents[1] / "businesses.db"


@contextmanager
def _connect(db_path=None):
    conn = sqlite3.connect(db_path or DB_PATH)
    try:
        yield conn
    finally:
        conn.close()


def init_db(db_path=None):
    """Create the osm_business_records table if it does not already exist."""
    with _connect(db_path) as conn:
        conn.execute("""
        CREATE TABLE IF NOT EXISTS osm_business_records (
            osm_type TEXT NOT NULL,
            osm_id TEXT NOT NULL,
            business_name TEXT,
            category TEXT,
            address TEXT,
            locality TEXT,
            city TEXT,
            postcode TEXT,
            phone TEXT,
            email TEXT,
            website TEXT,
            opening_hours TEXT,
            latitude REAL,
            longitude REAL,
            source_url TEXT,
            collected_at_utc TEXT,
            search_area TEXT,
            raw_tags TEXT,
            PRIMARY KEY (osm_type, osm_id)
        )
        """)
        conn.commit()


def save_records(elements, search_area, db_path=None):
    """Upsert normalized OSM records and return inserted/updated counts."""
    records = normalize_records(elements)
    if not records:
        return {"inserted": 0, "updated": 0}

    inserted = 0
    updated = 0
    with _connect(db_path) as conn:
        existing_keys = set(
            conn.execute("SELECT osm_type, osm_id FROM osm_business_records").fetchall()
        )
        for rec in records:
            key = (rec["osm_type"], rec["osm_id"])
            if key in existing_keys:
                updated += 1
            else:
                inserted += 1
                existing_keys.add(key)

            conn.execute("""
            INSERT INTO osm_business_records (
                osm_type, osm_id, business_name, category, address, locality, city,
                postcode, phone, email, website, opening_hours, latitude, longitude,
                source_url, collected_at_utc, search_area, raw_tags
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(osm_type, osm_id) DO UPDATE SET
                business_name = excluded.business_name,
                category = excluded.category,
                address = excluded.address,
                locality = excluded.locality,
                city = excluded.city,
                postcode = excluded.postcode,
                phone = excluded.phone,
                email = excluded.email,
                website = excluded.website,
                opening_hours = excluded.opening_hours,
                latitude = excluded.latitude,
                longitude = excluded.longitude,
                source_url = excluded.source_url,
                collected_at_utc = excluded.collected_at_utc,
                search_area = excluded.search_area,
                raw_tags = excluded.raw_tags
            """, (
                rec["osm_type"],
                rec["osm_id"],
                rec["business_name"],
                rec["category"],
                rec["address"],
                rec["locality"],
                rec["city"],
                rec["postcode"],
                rec["phone"],
                rec["email"],
                rec["website"],
                rec["opening_hours"],
                rec["latitude"],
                rec["longitude"],
                rec["source_url"],
                rec["collected_at_utc"],
                search_area,
                rec["raw_tags"],
            ))
        conn.commit()

    return {"inserted": inserted, "updated": updated}


def load_records(db_path=None):
    """Load all persisted OSM business records sorted case-insensitively by name."""
    with _connect(db_path) as conn:
        return pd.read_sql_query("""
            SELECT business_name, category, address, locality, city, postcode, phone, email,
                   website, opening_hours, latitude, longitude, osm_type, osm_id, source_url,
                   collected_at_utc, search_area, raw_tags
            FROM osm_business_records
            ORDER BY business_name COLLATE NOCASE
        """, conn)
