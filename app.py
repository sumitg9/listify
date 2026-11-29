from datetime import datetime, timezone
import io
import json
from pathlib import Path

import pandas as pd
import streamlit as st

from collectors.osm_collector import (
    CATEGORY_TAGS,
    DEFAULT_CONTACT_EMAIL,
    collect_businesses,
    geocode_place,
    resolve_boundary_mode,
)
from database.db_manager import DB_PATH, init_db, load_records, save_records
from processors.data_cleaner import (
    find_duplicates,
    records_to_dataframe,
    slugify_place,
)

APP_DIR = Path(__file__).resolve().parent
EXPORT_DIR = APP_DIR / "exports"
EXPORT_DIR.mkdir(exist_ok=True)

DEFAULT_CATEGORIES = [
    "Restaurants & Cafes",
    "Grocery & Convenience",
    "Clothing & Fashion",
    "Healthcare",
    "Education",
    "Hotels & Guest Houses",
    "Automobile Services",
    "Home & Repair Services",
    "Professional Offices",
    "Shopping & Retail",
]


def _build_excel_bytes(df, raw_records, place_searched, boundary_mode):
    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        df.drop(columns=["raw_tags"], errors="ignore").to_excel(
            writer, sheet_name="Businesses", index=False
        )
        pd.DataFrame([
            {
                "osm_type": r.get("type"),
                "osm_id": r.get("id"),
                "raw_tags": json.dumps(r.get("tags", {}), ensure_ascii=False),
            }
            for r in raw_records
        ]).to_excel(writer, sheet_name="Raw_Tags", index=False)
        pd.DataFrame([{
            "place_searched": place_searched,
            "boundary_mode": boundary_mode,
            "source": "OpenStreetMap",
            "exported_at_utc": datetime.now(timezone.utc).isoformat(),
            "attribution": "© OpenStreetMap contributors",
            "license": "Open Database License (ODbL)",
        }]).to_excel(writer, sheet_name="Metadata", index=False)
    return buffer.getvalue()


st.set_page_config(page_title="Local Business Collector", page_icon="🏪", layout="wide")

st.title("🏪 Local Business Data Collector")
st.caption("Version 1.0 · OpenStreetMap discovery pilot · Windows desktop")

with st.sidebar:
    st.header("Collection settings")
    place = st.text_input("City / locality", value="Siliguri, West Bengal, India")
    categories = st.multiselect(
        "Business categories",
        options=list(CATEGORY_TAGS.keys()),
        default=DEFAULT_CATEGORIES,
    )
    boundary_label = st.radio(
        "Search boundary",
        options=[
            "Administrative area (fallback to bounding box)",
            "Bounding box",
        ],
        index=0,
        help="Administrative area uses the exact OSM boundary when Nominatim resolves a relation or way.",
    )
    boundary_mode = "area" if boundary_label.startswith("Administrative") else "bbox"
    contact_email = st.text_input(
        "Contact email (OSM policy)",
        value=DEFAULT_CONTACT_EMAIL,
        help="Nominatim requires a valid contact email in the User-Agent header (never an example.org placeholder).",
    )
    st.markdown("---")
    st.caption("A single area query is made for the selected categories. Please avoid repeated rapid requests to public services.")

init_db()

tab_collect, tab_saved, tab_help = st.tabs(
    ["🔎 Collect businesses", "🗃️ Saved records", "ℹ️ Help & limitations"]
)

with tab_collect:
    st.markdown(
        "Search OpenStreetMap for named business and point-of-interest records in the selected area. "
        "Each run geocodes the place and then runs a single Overpass query for the selected categories."
    )
    if st.button("Collect businesses", type="primary", disabled=(not place.strip() or not categories)):
        try:
            with st.spinner(f"Finding the location: {place}"):
                location = geocode_place(place.strip(), contact_email=contact_email)
            effective_mode = resolve_boundary_mode(location, boundary_mode)
            mode_note = (
                f"OSM {location.get('osm_type')} area"
                if effective_mode == "area"
                else "bounding box"
            )
            fallback_note = (
                " (matched via typo-tolerant fallback)"
                if location.get("resolved_via")
                else ""
            )
            st.success(
                f"Location found{fallback_note}: {location['display_name']} "
                f"(querying {mode_note}; bounding box: {location['south']:.4f}, {location['west']:.4f}, "
                f"{location['north']:.4f}, {location['east']:.4f})"
            )
            with st.spinner("Querying OpenStreetMap. This may take a little while..."):
                raw_records = collect_businesses(
                    location,
                    categories,
                    boundary_mode=boundary_mode,
                    contact_email=contact_email,
                )
            st.session_state["last_raw"] = raw_records
            df = records_to_dataframe(raw_records)
            if df.empty:
                st.session_state.pop("last_df", None)
                st.warning(
                    "No named records were returned for this area and category selection. "
                    "Try switching to Bounding box mode, a broader locality, or different categories."
                )
            else:
                stats = save_records(raw_records, place.strip())
                st.session_state["last_df"] = df
                st.session_state["last_place"] = place.strip()
                st.session_state["last_boundary_mode"] = effective_mode
                st.session_state["last_stats"] = stats
                st.success(
                    f"Received {len(df):,} unique OSM objects. "
                    f"Saved {stats['inserted']:,} new and updated {stats['updated']:,} existing records "
                    f"in the local SQLite database."
                )
        except Exception as exc:
            st.error(f"Collection failed: {exc}")
            st.info("Check your internet connection and try again later. Public geocoding and Overpass services can be busy or rate-limited.")

    if "last_df" in st.session_state:
        df = st.session_state["last_df"]
        st.subheader("Latest collection")
        c1, c2, c3 = st.columns(3)
        c1.metric("Unique OSM records", f"{len(df):,}")
        c2.metric("With phone number", f"{int(df['phone'].fillna('').ne('').sum()):,}")
        c3.metric("With website", f"{int(df['website'].fillna('').ne('').sum()):,}")
        st.dataframe(
            df.drop(columns=["raw_tags"], errors="ignore"),
            use_container_width=True,
            hide_index=True,
        )

        dupes = find_duplicates(df)
        if not dupes.empty:
            st.warning(
                f"{len(dupes)} possible duplicate pairs found by matching normalized names "
                f"and nearby coordinates (<= 250 m). Review before merging."
            )
            st.dataframe(dupes, use_container_width=True, hide_index=True)
        else:
            st.info("No obvious same-name / nearby-coordinate duplicate pairs detected within this collection.")

        st.markdown("#### Export")
        place_searched = st.session_state.get("last_place", "")
        slug = slugify_place(place_searched)
        xlsx_filename = f"{slug}_business_collection.xlsx"
        csv_filename = f"{slug}_businesses.csv"

        xlsx_bytes = _build_excel_bytes(
            df,
            st.session_state.get("last_raw", []),
            place_searched,
            st.session_state.get("last_boundary_mode", "area"),
        )
        csv_data = (
            df.drop(columns=["raw_tags"], errors="ignore")
            .to_csv(index=False)
            .encode("utf-8-sig")
        )

        col_xlsx, col_csv, col_disk = st.columns(3)
        col_xlsx.download_button(
            "⬇️ Download Excel workbook",
            data=xlsx_bytes,
            file_name=xlsx_filename,
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        col_csv.download_button(
            "⬇️ Download CSV",
            data=csv_data,
            file_name=csv_filename,
            mime="text/csv",
        )
        if col_disk.button("💾 Save copies to exports/"):
            (EXPORT_DIR / xlsx_filename).write_bytes(xlsx_bytes)
            (EXPORT_DIR / csv_filename).write_bytes(csv_data)
            st.success(f"Saved `{xlsx_filename}` and `{csv_filename}` to `{EXPORT_DIR}`.")
    else:
        st.caption("Run your first collection to see results and export files.")

with tab_saved:
    st.subheader("Locally saved source records")
    saved = load_records()
    if saved.empty:
        st.info("No records saved yet. Run a collection first.")
    else:
        search_filter = st.text_input(
            "Filter saved records",
            placeholder="Search by name, category, address, locality, or search area...",
        ).strip()
        display_df = saved
        if search_filter:
            pattern = search_filter.lower()
            cols = ["business_name", "category", "address", "locality", "city", "search_area"]
            mask = pd.Series(False, index=saved.index)
            for col in cols:
                mask = mask | saved[col].fillna("").astype(str).str.lower().str.contains(pattern, regex=False)
            display_df = saved[mask]

        m1, m2 = st.columns(2)
        m1.metric("Saved unique OSM objects", f"{len(saved):,}")
        m2.metric("Matching current filter", f"{len(display_df):,}")

        st.dataframe(
            display_df.drop(columns=["raw_tags"], errors="ignore"),
            use_container_width=True,
            hide_index=True,
        )
        csv_saved = (
            display_df.drop(columns=["raw_tags"], errors="ignore")
            .to_csv(index=False)
            .encode("utf-8-sig")
        )
        download_label = (
            "Download filtered records (CSV)" if search_filter else "Download all saved records (CSV)"
        )
        st.download_button(
            download_label,
            csv_saved,
            "filtered_saved_businesses.csv" if search_filter else "all_saved_businesses.csv",
            "text/csv",
        )

with tab_help:
    st.subheader("Important usage notes")
    st.markdown("""
- **Data source:** OpenStreetMap only in Version 1. This tool does not scrape Google Maps.
- **Coverage:** Results depend on what OSM contributors have mapped. A missing business in the results does not mean it does not exist.
- **No automatic verification:** Imported records are candidates, not verified business listings. Confirm accuracy and publication eligibility before publishing.
- **Licensing:** OpenStreetMap data is © OpenStreetMap contributors and is available under the Open Database License (ODbL). Provide attribution. If you publicly use or distribute a database derived from OSM, review ODbL obligations, including share-alike requirements.
- **Public service etiquette:** Nominatim and Overpass are shared services. Use this for occasional, small-area research; do not run frequent bulk jobs or parallel requests. For larger recurring imports, use a suitable provider or downloadable regional extracts.
- **Privacy and contact fields:** Only fields present in OSM are included. Do not infer or invent phone numbers, emails, opening hours or business status.
- **Storage:** Records are saved on this computer in `businesses.db` (SQLite). Back up this file.
""")
    st.code("streamlit run app.py", language="powershell")
    st.write(f"Local database: `{DB_PATH}`")
