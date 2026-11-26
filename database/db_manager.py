import json
import sqlite3
from pathlib import Path

import pandas as pd

DB_PATH = Path(__file__).resolve().parents[1] / "businesses.db"

def _connect():
    return sqlite3.connect(DB_PATH)

def init_db():
    with _connect() as conn:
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

def save_records(elements, search_area):
    inserted = 0
    with _connect() as conn:
        for el in elements:
            tags = el.get("tags", {})
            if "lat" in el and "lon" in el:
                lat, lon = el["lat"], el["lon"]
            else:
                center = el.get("center", {})
                lat, lon = center.get("lat"), center.get("lon")
            def first(*keys):
                for key in keys:
                    if tags.get(key):
                        return str(tags[key]).strip()
                return ""
            category = "Other"
            for key in ("amenity", "shop", "office", "craft", "healthcare", "tourism", "leisure"):
                if tags.get(key):
                    category = f"{key}: {str(tags[key]).replace('_', ' ').title()}"
                    break
            addr = [
                first("addr:housenumber"), first("addr:street"),
                first("addr:suburb", "addr:neighbourhood"),
                first("addr:city", "addr:town", "addr:village"), first("addr:postcode")
            ]
            address = ", ".join(x for x in addr if x)
            cur = conn.execute("""
            INSERT OR IGNORE INTO osm_business_records
            (osm_type, osm_id, business_name, category, address, locality, city, postcode,
             phone, email, website, opening_hours, latitude, longitude, source_url,
             collected_at_utc, search_area, raw_tags)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'), ?, ?)
            """, (
                el.get("type", ""), str(el.get("id", "")), first("name"), category, address,
                first("addr:suburb", "addr:neighbourhood"),
                first("addr:city", "addr:town", "addr:village"), first("addr:postcode"),
                first("contact:phone", "phone"), first("contact:email", "email"),
                first("contact:website", "website"), first("opening_hours"),
                lat, lon, f"https://www.openstreetmap.org/{el.get('type','')}/{el.get('id','')}",
                search_area, json.dumps(tags, ensure_ascii=False)
            ))
            inserted += cur.rowcount
        conn.commit()
    return inserted

def load_records():
    with _connect() as conn:
        return pd.read_sql_query("""
            SELECT business_name, category, address, locality, city, postcode, phone, email,
                   website, opening_hours, latitude, longitude, osm_type, osm_id, source_url,
                   collected_at_utc, search_area, raw_tags
            FROM osm_business_records
            ORDER BY business_name COLLATE NOCASE
        """, conn)
