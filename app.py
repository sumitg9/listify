import json
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import streamlit as st

from collectors.osm_collector import collect_businesses, geocode_place
from processors.data_cleaner import records_to_dataframe, find_duplicates
from database.db_manager import init_db, save_records, load_records, DB_PATH

APP_DIR = Path(__file__).resolve().parent
EXPORT_DIR = APP_DIR / "exports"
EXPORT_DIR.mkdir(exist_ok=True)

st.set_page_config(page_title="Local Business Collector", page_icon="🏪", layout="wide")

st.title("🏪 Local Business Data Collector")
st.caption("Version 1.0 · OpenStreetMap discovery pilot · Windows desktop")

with st.sidebar:
    st.header("Collection settings")
    place = st.text_input("City / locality", value="Siliguri, West Bengal, India")
    categories = st.multiselect(
        "Business categories",
        options=[
            "Restaurants & Cafes", "Grocery & Convenience", "Clothing & Fashion",
            "Healthcare", "Education", "Hotels & Guest Houses",
            "Automobile Services", "Home & Repair Services",
            "Professional Offices", "Shopping & Retail", "Beauty & Fitness",
            "Travel & Tourism"
        ],
        default=[
            "Restaurants & Cafes", "Grocery & Convenience", "Clothing & Fashion",
            "Healthcare", "Education", "Hotels & Guest Houses",
            "Automobile Services", "Home & Repair Services",
            "Professional Offices", "Shopping & Retail"
        ],
    )
    st.markdown("---")
    st.caption("A single area query is made for the selected categories. Please avoid repeated rapid requests to public services.")

init_db()

tab_collect, tab_saved, tab_help = st.tabs(["🔎 Collect businesses", "🗃️ Saved records", "ℹ️ Help & limitations"])

with tab_collect:
    st.markdown(
        "Search OpenStreetMap for named business and point-of-interest records in the selected area. "
        "The first run geocodes the place and then queries the resulting bounding box."
    )
    if st.button("Collect businesses", type="primary", disabled=(not place.strip() or not categories)):
        try:
            with st.spinner(f"Finding the location: {place}"):
                location = geocode_place(place.strip())
            st.success(
                f"Location found: {location['display_name']} "
                f"(bounding box: {location['south']:.4f}, {location['west']:.4f}, "
                f"{location['north']:.4f}, {location['east']:.4f})"
            )
            with st.spinner("Querying OpenStreetMap. This may take a little while..."):
                raw_records = collect_businesses(location, categories)
            st.session_state["last_raw"] = raw_records
            df = records_to_dataframe(raw_records)
            if df.empty:
                st.warning("No named records were returned for this area and category selection. Try a broader locality or different categories.")
            else:
                inserted = save_records(raw_records, place.strip())
                st.session_state["last_df"] = df
                st.session_state["last_place"] = place.strip()
                st.session_state["last_count"] = inserted
                st.success(f"Received {len(df):,} unique OSM objects. Saved {inserted:,} new source records to the local SQLite database.")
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
            hide_index=True
        )

        dupes = find_duplicates(df)
        if not dupes.empty:
            st.warning(f"{len(dupes)} possible duplicate pairs found by matching normalized names and nearby coordinates. Review before merging.")
            st.dataframe(dupes, use_container_width=True, hide_index=True)
        else:
            st.info("No obvious same-name / nearby-coordinate duplicate pairs detected within this collection.")

        st.markdown("#### Export")
        xlsx_buffer = __import__("io").BytesIO()
        with pd.ExcelWriter(xlsx_buffer, engine="openpyxl") as writer:
            df.drop(columns=["raw_tags"], errors="ignore").to_excel(writer, sheet_name="Businesses", index=False)
            pd.DataFrame([
                {"osm_type": r.get("osm_type"), "osm_id": r.get("osm_id"), "raw_tags": json.dumps(r.get("tags", {}), ensure_ascii=False)}
                for r in st.session_state.get("last_raw", [])
            ]).to_excel(writer, sheet_name="Raw_Tags", index=False)
            pd.DataFrame([{
                "place_searched": st.session_state.get("last_place", ""),
                "source": "OpenStreetMap",
                "exported_at_utc": datetime.now(timezone.utc).isoformat(),
                "attribution": "© OpenStreetMap contributors",
                "license": "Open Database License (ODbL)"
            }]).to_excel(writer, sheet_name="Metadata", index=False)
        st.download_button(
            "⬇️ Download Excel workbook",
            data=xlsx_buffer.getvalue(),
            file_name="siliguri_business_collection.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        csv_data = df.drop(columns=["raw_tags"], errors="ignore").to_csv(index=False).encode("utf-8-sig")
        st.download_button("⬇️ Download CSV", data=csv_data, file_name="businesses.csv", mime="text/csv")
    else:
        st.caption("Run your first collection to see results and export files.")

with tab_saved:
    st.subheader("Locally saved source records")
    saved = load_records()
    if saved.empty:
        st.info("No records saved yet. Run a collection first.")
    else:
        st.metric("Saved unique OSM objects", f"{len(saved):,}")
        st.dataframe(saved.drop(columns=["raw_tags"], errors="ignore"), use_container_width=True, hide_index=True)
        csv_saved = saved.drop(columns=["raw_tags"], errors="ignore").to_csv(index=False).encode("utf-8-sig")
        st.download_button("Download all saved records (CSV)", csv_saved, "all_saved_businesses.csv", "text/csv")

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
