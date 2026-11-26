# Local Business Data Collector – Version 1

A Windows-friendly Streamlit utility that discovers named business / POI objects from OpenStreetMap using Nominatim and Overpass.

## Requirements
- Windows 10/11
- Python 3.10 or newer (Python 3.12 recommended)
- Internet connection

## Install and run

Open PowerShell in this folder:

```powershell
py -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
streamlit run app.py
```

If PowerShell blocks activation, use Command Prompt:

```bat
py -m venv venv
venv\Scripts\activate.bat
python -m pip install --upgrade pip
pip install -r requirements.txt
streamlit run app.py
```

The browser will open the local app, usually at `http://localhost:8501`.

## How to use
1. Keep the default location `Siliguri, West Bengal, India`, or enter a more specific locality.
2. Select business categories.
3. Click **Collect businesses**.
4. Review the results and possible duplicate candidates.
5. Download Excel or CSV.
6. Records are also saved in `businesses.db` in this project folder. The Saved records tab shows the local database.

## What Version 1 collects
Only data present in OpenStreetMap for selected categories:
- Name
- OSM category tags
- Address components when mapped
- Phone, email, website and opening hours when mapped
- Coordinates
- OSM object type and ID
- Source URL and collection timestamp

Missing information stays blank. The application does not verify whether a business is currently operating.

## Important service and licensing notes
- This is a small-area, occasional research tool. Nominatim and Overpass are shared public services; do not use rapid repeated requests, parallel collection, or large-scale unattended harvesting.
- For regular / large-scale production collection, use regional OSM extracts or a provider whose service terms support your use case.
- OpenStreetMap data is © OpenStreetMap contributors and licensed under ODbL. Attribute OpenStreetMap. If you publicly use or distribute a database derived from OSM, review ODbL share-alike obligations. Keep source records and provenance.
- Do not combine restricted Google Places content into this independent database. Google Places must be used separately under its current terms and display/attribution requirements.
- Review each source's licensing and privacy requirements before publishing records commercially.
- Replace the example contact in `collectors/osm_collector.py` USER_AGENT with a real contact email before use.

## Troubleshooting
- `py is not recognized`: install Python from python.org and select **Add Python to PATH**.
- `streamlit is not recognized`: activate the virtual environment and run `python -m pip install -r requirements.txt`.
- Overpass timeout / 429 / 503: wait and retry later, or search a smaller locality / fewer categories.
- Nominatim cannot find a locality: try a more specific place name such as `Sevoke Road, Siliguri, India`.

## Project structure
- `app.py`: Streamlit interface
- `collectors/`: geocoding and OSM collection
- `processors/`: normalization and duplicate candidates
- `database/`: SQLite persistence
- `businesses.db`: created automatically after first run
- `exports/`: reserved for later export enhancements
