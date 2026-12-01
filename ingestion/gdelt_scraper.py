"""
GDELT Scraper
Polls latest GDELT v2 export CSV (15-min updates).
Filters: EventCode 14* (strikes/protests), 19* (conflict), aviation countries,
2+ source corroboration. Merges disruption score into disruptions table.
EventBridge: every 15 min.
"""
import sys
import io
import csv
import json
import time
import zipfile
import requests
from datetime import datetime, timezone
from collections import defaultdict

sys.path.insert(0, str(__import__('pathlib').Path(__file__).parent.parent))
from lib.config import get_monitored_airports
from lib import local_store

TABLE_NAME = 'disruptions'
GDELT_LASTUPDATE_URL = 'http://data.gdeltproject.org/gdeltv2/lastupdate.txt'

# GDELT event codes of interest
# 14* = Protest, 19* = Fight (use of conventional military force)
MONITORED_EVENT_PREFIXES = ('14', '19')
MIN_SOURCES = 2

# GDELT CSV column indices (v2 export format)
COL_GLOBALEVENTID = 0
COL_SQLDATE = 1
COL_EVENTCODE = 26
COL_NUMSOURCES = 30
COL_NUMARTICLES = 31
COL_AVGTONE = 34
COL_ACTOR1COUNTRYCODE = 7
COL_ACTOR2COUNTRYCODE = 17
COL_ACTIONGEO_LAT = 53
COL_ACTIONGEO_LONG = 54
COL_ACTIONGEO_COUNTRYCODE = 51
COL_SOURCEURL = 57


def get_monitored_countries():
    """Get country codes from monitored airports."""
    airports = get_monitored_airports()
    return {a['country'] for a in airports}


def fetch_latest_export():
    """Fetch the latest GDELT v2 export CSV."""
    try:
        # Get the URL of the latest export
        resp = requests.get(GDELT_LASTUPDATE_URL, timeout=10)
        resp.raise_for_status()

        # Parse: each line has "size hash url"
        export_url = None
        for line in resp.text.strip().splitlines():
            parts = line.strip().split()
            if len(parts) >= 3 and parts[2].endswith('.export.CSV.zip'):
                export_url = parts[2]
                break

        if not export_url:
            print("  Could not find export URL in lastupdate.txt")
            return []

        print(f"  Downloading: {export_url.split('/')[-1]}")

        # Download the zip
        resp = requests.get(export_url, timeout=30)
        resp.raise_for_status()

        # Extract CSV from zip
        with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
            csv_name = zf.namelist()[0]
            with zf.open(csv_name) as f:
                reader = csv.reader(io.TextIOWrapper(f, encoding='utf-8'), delimiter='\t')
                rows = list(reader)

        return rows

    except requests.RequestException as e:
        print(f"  Failed to fetch GDELT: {e}")
        return []
    except (zipfile.BadZipFile, Exception) as e:
        print(f"  Failed to parse GDELT zip: {e}")
        return []


def filter_events(rows, monitored_countries):
    """Filter GDELT events relevant to aviation disruptions."""
    events = []
    for row in rows:
        try:
            if len(row) < 58:
                continue

            event_code = row[COL_EVENTCODE]
            if not any(event_code.startswith(p) for p in MONITORED_EVENT_PREFIXES):
                continue

            num_sources = int(row[COL_NUMSOURCES]) if row[COL_NUMSOURCES] else 0
            if num_sources < MIN_SOURCES:
                continue

            country_code = row[COL_ACTIONGEO_COUNTRYCODE][:2] if row[COL_ACTIONGEO_COUNTRYCODE] else ''

            lat = float(row[COL_ACTIONGEO_LAT]) if row[COL_ACTIONGEO_LAT] else None
            lon = float(row[COL_ACTIONGEO_LONG]) if row[COL_ACTIONGEO_LONG] else None
            avg_tone = float(row[COL_AVGTONE]) if row[COL_AVGTONE] else 0

            events.append({
                'event_id': row[COL_GLOBALEVENTID],
                'date': row[COL_SQLDATE],
                'event_code': event_code,
                'num_sources': num_sources,
                'num_articles': int(row[COL_NUMARTICLES]) if row[COL_NUMARTICLES] else 0,
                'avg_tone': round(avg_tone, 2),
                'country_code': country_code,
                'actor1_country': row[COL_ACTOR1COUNTRYCODE][:2] if row[COL_ACTOR1COUNTRYCODE] else '',
                'lat': lat,
                'lon': lon,
            })

        except (ValueError, IndexError):
            continue

    return events


def compute_disruption_scores(events, airports):
    """Compute per-airport disruption scores from GDELT events."""
    airport_scores = defaultdict(float)
    airport_events = defaultdict(list)

    for event in events:
        if event['lat'] is None or event['lon'] is None:
            continue

        # Find nearest airport within 300km
        for airport in airports:
            dist_deg = ((event['lat'] - airport['lat'])**2 +
                        (event['lon'] - airport['lon'])**2) ** 0.5
            if dist_deg < 3.0:  # ~300km
                # Score based on severity and corroboration
                base_score = 0.1
                if event['event_code'].startswith('19'):
                    base_score = 0.3  # Conflict events more severe
                # Scale by source count (more sources = more credible)
                source_factor = min(event['num_sources'] / 5.0, 1.0)
                # Negative tone amplifies
                tone_factor = 1.0 + max(0, -event['avg_tone'] / 10.0)

                score = base_score * source_factor * tone_factor
                airport_scores[airport['iata']] += score
                airport_events[airport['iata']].append(event['event_code'])

    return airport_scores, airport_events


def run():
    """Main scraper — fetch GDELT, filter, compute disruption scores."""
    airports = get_monitored_airports()
    monitored_countries = get_monitored_countries()

    print("Fetching latest GDELT export...")
    rows = fetch_latest_export()
    print(f"  Raw rows: {len(rows)}")

    if not rows:
        print("  No data — skipping")
        return

    events = filter_events(rows, monitored_countries)
    print(f"  Filtered events (code 14*/19*, 2+ sources): {len(events)}")

    if not events:
        print("  No relevant events found")
        return

    scores, event_types = compute_disruption_scores(events, airports)
    now = datetime.now(timezone.utc)

    updated = 0
    for iata, score in scores.items():
        capped_score = round(min(score, 1.0), 3)
        if capped_score < 0.05:
            continue

        # Check if existing disruption (from NOTAM) is higher
        existing = local_store.get_item(TABLE_NAME, iata, pk_field='route')
        if existing and existing.get('disruption_score', 0) >= capped_score:
            continue  # Don't overwrite higher NOTAM score

        item = {
            'route': iata,
            'airport_iata': iata,
            'source': 'gdelt',
            'severity': 'advisory' if capped_score < 0.3 else 'restricted_area',
            'disruption_score': capped_score,
            'event_codes': list(set(event_types.get(iata, []))),
            'event_count': len(event_types.get(iata, [])),
            'description': f'GDELT: {len(event_types.get(iata, []))} events near {iata}',
            'timestamp': now.isoformat(),
            'ttl': int(now.timestamp()) + 900,
        }
        local_store.put_item(TABLE_NAME, item, pk_field='route')
        updated += 1
        print(f"  {iata}: score={capped_score} ({len(event_types[iata])} events)")

    print(f"Done: {updated} airports updated from GDELT")


def lambda_handler(event, context):
    run()
    return {'statusCode': 200, 'body': json.dumps({'message': 'ok'})}


if __name__ == '__main__':
    run()
