from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from collectors.osm_collector import (
    _build_query,
    _build_user_agent,
    _request_with_retry,
    geocode_place,
    resolve_boundary_mode,
)
from database.db_manager import init_db, load_records, save_records
from processors.data_cleaner import (
    _normalize_name,
    find_duplicates,
    records_to_dataframe,
    slugify_place,
)


class DataCleanerTests(unittest.TestCase):
    def test_records_to_dataframe_cleans_and_deduplicates(self):
        elements = [
            {
                "type": "node",
                "id": 101,
                "lat": 26.7271,
                "lon": 88.3953,
                "tags": {
                    "name": "  Hill Cart Cafe  ",
                    "shop": "bakery",
                    "amenity": "cafe",
                    "contact:phone": "+91 98000 00001",
                    "addr:street": "Hill Cart Road",
                    "addr:city": "Siliguri",
                },
            },
            # Duplicate (node, 101) with updated phone should win
            {
                "type": "node",
                "id": 101,
                "lat": 26.7271,
                "lon": 88.3953,
                "tags": {
                    "name": "Hill Cart Cafe",
                    "amenity": "cafe",
                    "phone": "+91 98000 00002",
                },
            },
            # Unnamed element must be dropped
            {
                "type": "way",
                "id": 202,
                "center": {"lat": 26.73, "lon": 88.40},
                "tags": {"name": "   ", "shop": "clothes"},
            },
        ]
        df = records_to_dataframe(elements)
        self.assertEqual(len(df), 1)
        row = df.iloc[0]
        self.assertEqual(row["business_name"], "Hill Cart Cafe")
        self.assertEqual(row["category"], "amenity: Cafe")
        self.assertEqual(row["phone"], "+91 98000 00002")

    def test_unicode_normalization_preserves_non_ascii_names(self):
        self.assertEqual(_normalize_name("শিলিগুড়ি ক্যাফে!"), "শিলিগুড়িক্যাফে")
        self.assertEqual(_normalize_name("Café Aroma (Main)"), "caféaromamain")

    def test_find_duplicates_flags_nearby_only(self):
        elements = [
            {
                "type": "node",
                "id": 1,
                "lat": 26.72710,
                "lon": 88.39530,
                "tags": {"name": "শিলিগুড়ি টি হাউস", "amenity": "cafe"},
            },
            {
                "type": "way",
                "id": 2,
                "center": {"lat": 26.72750, "lon": 88.39540},  # ~45m away
                "tags": {"name": "শিলিগুড়ি টি হাউস!", "shop": "beverages"},
            },
            {
                "type": "node",
                "id": 3,
                "lat": 26.74000,
                "lon": 88.41000,  # >2 km away
                "tags": {"name": "শিলিগুড়ি টি হাউস", "amenity": "cafe"},
            },
            {
                "type": "node",
                "id": 4,
                "tags": {"name": "শিলিগুড়ি টি হাউস", "amenity": "cafe"},  # no coords
            },
        ]
        df = records_to_dataframe(elements)
        dupes = find_duplicates(df)
        self.assertEqual(len(dupes), 1)
        self.assertEqual(dupes.iloc[0]["category_1"], "amenity: Cafe")
        self.assertEqual(dupes.iloc[0]["category_2"], "shop: Beverages")
        self.assertLessEqual(dupes.iloc[0]["distance_approx_m"], 250.0)

    def test_slugify_place(self):
        self.assertEqual(
            slugify_place("Siliguri, West Bengal, India"),
            "siliguri_west_bengal_india",
        )
        self.assertEqual(slugify_place("!!!"), "collection")


class CollectorTests(unittest.TestCase):
    def test_build_query_uses_area_for_relation_and_way(self):
        loc_rel = {
            "south": 26.6,
            "west": 88.3,
            "north": 26.8,
            "east": 88.5,
            "osm_type": "relation",
            "osm_id": 12345,
        }
        q_rel = _build_query(loc_rel, ["Restaurants & Cafes"], boundary_mode="area")
        self.assertIn("area(3600012345)->.searchArea;", q_rel)
        self.assertIn("(area.searchArea);", q_rel)

        loc_way = {**loc_rel, "osm_type": "way", "osm_id": 500}
        q_way = _build_query(loc_way, ["Restaurants & Cafes"], boundary_mode="area")
        self.assertIn("area(2400000500)->.searchArea;", q_way)

    def test_build_query_falls_back_to_bbox_for_node_or_bbox_mode(self):
        loc_node = {
            "south": 26.6,
            "west": 88.3,
            "north": 26.8,
            "east": 88.5,
            "osm_type": "node",
            "osm_id": 999,
        }
        self.assertEqual(resolve_boundary_mode(loc_node, "area"), "bbox")
        q_node = _build_query(loc_node, ["Restaurants & Cafes"], boundary_mode="area")
        self.assertNotIn("area(", q_node)
        self.assertIn("(26.6,88.3,26.8,88.5);", q_node)

        loc_rel = {**loc_node, "osm_type": "relation", "osm_id": 12345}
        q_bbox = _build_query(loc_rel, ["Restaurants & Cafes"], boundary_mode="bbox")
        self.assertNotIn("area(", q_bbox)
        self.assertIn("(26.6,88.3,26.8,88.5);", q_bbox)

    def test_build_query_rejects_unknown_categories(self):
        loc = {"south": 1.0, "west": 1.0, "north": 2.0, "east": 2.0}
        with self.assertRaises(ValueError):
            _build_query(loc, ["Nonexistent Category"])

    def test_build_user_agent_uses_custom_contact(self):
        ua = _build_user_agent("team@mydomain.in")
        self.assertIn("team@mydomain.in", ua)
        self.assertNotIn("example.org", _build_user_agent())

    def test_request_with_retry_stops_immediately_on_403(self):
        mock_resp = MagicMock()
        mock_resp.status_code = 403
        with patch("collectors.osm_collector.requests.get", return_value=mock_resp) as mock_get:
            with self.assertRaises(RuntimeError) as ctx:
                _request_with_retry("https://nominatim.openstreetmap.org/search", attempts=3)
            self.assertEqual(mock_get.call_count, 1)
            self.assertIn("403 Forbidden", str(ctx.exception))

    def test_geocode_place_uses_photon_fallback_on_typo(self):
        nom_empty = MagicMock()
        nom_empty.json.return_value = []

        photon_resp = MagicMock()
        photon_resp.json.return_value = {
            "features": [
                {
                    "properties": {
                        "name": "West Bengal",
                        "country": "India",
                        "type": "state",
                        "osm_type": "R",
                        "osm_id": 1960177,
                    },
                    "geometry": {"coordinates": [87.68, 22.99]},
                },
                {
                    "properties": {
                        "name": "Jalpaiguri",
                        "state": "West Bengal",
                        "country": "India",
                        "type": "city",
                        "osm_type": "R",
                        "osm_id": 556150,
                    },
                    "geometry": {"coordinates": [88.72, 26.52]},
                },
            ]
        }

        nom_resolved = MagicMock()
        nom_resolved.json.return_value = [
            {
                "display_name": "Jalpaiguri, West Bengal, India",
                "boundingbox": ["26.48", "26.56", "88.68", "88.76"],
                "lat": "26.52",
                "lon": "88.72",
                "osm_type": "relation",
                "osm_id": 556150,
            }
        ]

        with patch(
            "collectors.osm_collector._request_with_retry",
            side_effect=[nom_empty, photon_resp, nom_resolved],
        ) as mock_req:
            loc = geocode_place("jalpiguri, west bengal")
            self.assertEqual(loc["display_name"], "Jalpaiguri, West Bengal, India")
            self.assertEqual(loc["osm_type"], "relation")
            self.assertEqual(loc["osm_id"], 556150)
            self.assertEqual(loc["resolved_via"], "photon_fallback")
            self.assertEqual(mock_req.call_count, 3)

    def test_geocode_place_rejects_state_only_fallback_and_raises(self):
        nom_empty = MagicMock()
        nom_empty.json.return_value = []

        photon_state_only = MagicMock()
        photon_state_only.json.return_value = {
            "features": [
                {
                    "properties": {
                        "name": "West Bengal",
                        "country": "India",
                        "type": "state",
                        "osm_type": "R",
                        "osm_id": 1960177,
                    },
                    "geometry": {"coordinates": [87.68, 22.99]},
                }
            ]
        }

        with patch(
            "collectors.osm_collector._request_with_retry",
            side_effect=[nom_empty, photon_state_only],
        ):
            with self.assertRaises(ValueError):
                geocode_place("zzzzzzzz, west bengal")


class DbManagerTests(unittest.TestCase):
    def test_save_records_upserts_and_skips_unnamed(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_file = Path(tmpdir) / "test.db"
            init_db(db_path=db_file)

            initial = [
                {
                    "type": "node",
                    "id": 10,
                    "lat": 26.72,
                    "lon": 88.39,
                    "tags": {
                        "name": "Sevoke Bakery",
                        "shop": "bakery",
                        "phone": "111",
                    },
                },
                {
                    "type": "node",
                    "id": 11,
                    "lat": 26.73,
                    "lon": 88.40,
                    "tags": {"name": "   ", "shop": "bakery"},
                },
            ]
            stats_1 = save_records(initial, "Siliguri", db_path=db_file)
            self.assertEqual(stats_1, {"inserted": 1, "updated": 0})

            updated = [
                {
                    "type": "node",
                    "id": 10,
                    "lat": 26.72,
                    "lon": 88.39,
                    "tags": {
                        "name": "Sevoke Bakery & Cafe",
                        "amenity": "cafe",
                        "shop": "bakery",
                        "phone": "222",
                    },
                },
                {
                    "type": "way",
                    "id": 20,
                    "center": {"lat": 26.74, "lon": 88.41},
                    "tags": {"name": "Matigara Clinic", "amenity": "clinic"},
                },
            ]
            stats_2 = save_records(updated, "Siliguri Metro", db_path=db_file)
            self.assertEqual(stats_2, {"inserted": 1, "updated": 1})

            df = load_records(db_path=db_file)
            self.assertEqual(len(df), 2)
            sevoke = df[df["osm_id"] == "10"].iloc[0]
            self.assertEqual(sevoke["business_name"], "Sevoke Bakery & Cafe")
            self.assertEqual(sevoke["category"], "amenity: Cafe")
            self.assertEqual(sevoke["phone"], "222")
            self.assertEqual(sevoke["search_area"], "Siliguri Metro")


if __name__ == "__main__":
    unittest.main()
