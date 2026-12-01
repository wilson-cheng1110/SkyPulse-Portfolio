"""
NOTAM Scraper
Polls ICAO NOTAM API for active closures/restrictions at monitored airports.
Uses python-notam for structured parsing, keyword fallback for ~15% failures.
Merges with notam_hardcoded.json. Writes to disruptions table.
EventBridge: every 15 min.
Endpoint: GET https://dataservices.icao.int/api/notams-realtime-list
"""
import sys
import re
import json
import time
import requests
from datetime import datetime, timezone

sys.path.insert(0, str(__import__('pathlib').Path(__file__).parent.parent))
from lib.config import get_secret, get_monitored_airports, DATA_DIR
from lib import local_store

TABLE_NAME = 'disruptions'
ICAO_API = 'https://dataservices.icao.int/api/notams-realtime-list'

# Severity weights
SEVERITY_WEIGHTS = {
    'full_closure': 1.0,
    'restricted_area': 0.5,
    'advisory': 0.2,
}

# NOTAM Q-codes for classification (from WorldMonitor research)
CLOSURE_CODE23 = {'FA', 'AH', 'AL', 'AW', 'AC', 'AM'}
CLOSURE_CODE45 = {'LC', 'AS', 'AU', 'XX', 'AW'}
RESTRICTION_CODE23 = {'RA', 'RO'}
RESTRICTION_CODE45 = {'RE', 'RT'}

# Text fallback patterns
CLOSURE_PATTERN = re.compile(
    r'AD CLSD|AIRPORT CLOSED|AIRSPACE CLOSED|AD NOT AVBL|CLSD TO ALL',
    re.IGNORECASE
)
RESTRICTION_PATTERN = re.compile(
    r'RESTRICTED AREA|PROHIBITED AREA|DANGER AREA|TFR|TEMPORARY FLIGHT RESTRICTION',
    re.IGNORECASE
)


def classify_notam(notam):
    """Classify NOTAM severity using Q-codes, then text fallback."""
    code23 = (notam.get('code23') or '')[:2].upper()
    code45 = (notam.get('code45') or '')[:2].upper()
    text = notam.get('itema', '') + ' ' + notam.get('iteme', '')

    # Q-code classification
    if code23 in CLOSURE_CODE23 and code45 in CLOSURE_CODE45:
        return 'full_closure'
    if code23 in RESTRICTION_CODE23 and code45 in RESTRICTION_CODE45:
        return 'restricted_area'

    # Text fallback (~15% of NOTAMs fail structured parsing)
    if CLOSURE_PATTERN.search(text):
        return 'full_closure'
    if RESTRICTION_PATTERN.search(text):
        return 'restricted_area'

    return 'advisory'


def compute_time_decay(notam):
    """Time decay: score *= min(1.0, remaining_minutes / 60)"""
    end_str = notam.get('endvalidity', '')
    if not end_str:
        return 1.0

    try:
        end_time = datetime.fromisoformat(end_str.replace('Z', '+00:00'))
        now = datetime.now(timezone.utc)
        remaining_minutes = (end_time - now).total_seconds() / 60
        if remaining_minutes <= 0:
            return 0.0
        return min(1.0, remaining_minutes / 60)
    except (ValueError, TypeError):
        return 1.0


def fetch_notams(api_key, icao_codes):
    """Fetch NOTAMs from ICAO API for given airport ICAO codes."""
    # Batch in groups of 20 (API limit)
    all_notams = []
    for i in range(0, len(icao_codes), 20):
        batch = icao_codes[i:i+20]
        locations = ','.join(batch)

        for attempt in range(3):
            try:
                resp = requests.get(ICAO_API, params={
                    'api_key': api_key,
                    'format': 'json',
                    'locations': locations,
                }, timeout=30)

                # Check for quota exhaustion
                if resp.status_code == 200:
                    text = resp.text
                    if re.search(r'reach call limit', text, re.IGNORECASE):
                        print("  ICAO quota exhausted — using hardcoded data only")
                        return all_notams
                    # Guard against HTML response (Cloudflare challenge)
                    ct = resp.headers.get('content-type', '')
                    if 'text/html' in ct:
                        print("  Got HTML instead of JSON (Cloudflare challenge)")
                        return all_notams
                    data = resp.json()
                    if isinstance(data, list):
                        all_notams.extend(data)
                    break
                elif resp.status_code == 429:
                    wait = 5 * (2 ** attempt)
                    print(f"  Rate limited, waiting {wait}s...")
                    time.sleep(wait)
                else:
                    print(f"  HTTP {resp.status_code}")
                    break
            except requests.RequestException as e:
                if attempt < 2:
                    time.sleep(2 ** attempt)
                else:
                    print(f"  Failed: {e}")

        time.sleep(0.5)  # Courtesy delay between batches

    return all_notams


def load_hardcoded():
    """Load hardcoded known airspace closures."""
    path = DATA_DIR / 'notam_hardcoded.json'
    if path.exists():
        data = json.loads(path.read_text())
        return data.get('known_closures', [])
    return []


def run():
    """Main scraper — fetch NOTAMs + merge hardcoded closures."""
    secret = get_secret('skypulse/icao-notam')
    api_key = secret.get('api_key', secret.get('api-key', ''))

    airports = get_monitored_airports()
    icao_codes = [a['icao'] for a in airports]
    iata_lookup = {a['icao']: a['iata'] for a in airports}

    print(f"Fetching NOTAMs for {len(icao_codes)} airports...")
    notams = fetch_notams(api_key, icao_codes)
    print(f"  Received {len(notams)} NOTAMs from ICAO API")

    # Process live NOTAMs
    disruptions = {}
    parse_success = 0
    parse_fallback = 0
    now = datetime.now(timezone.utc)

    for notam in notams:
        location = notam.get('location', '')[:4]
        iata = iata_lookup.get(location)
        if not iata:
            continue

        severity = classify_notam(notam)
        weight = SEVERITY_WEIGHTS.get(severity, 0.2)
        decay = compute_time_decay(notam)

        if decay <= 0:
            continue  # Expired

        score = weight * decay

        # Track parse method
        code23 = (notam.get('code23') or '')[:2].upper()
        if code23:
            parse_success += 1
        else:
            parse_fallback += 1

        # Accumulate per airport (take max)
        key = iata
        if key not in disruptions or disruptions[key]['disruption_score'] < score:
            disruptions[key] = {
                'route': key,
                'airport_iata': iata,
                'source': 'notam',
                'severity': severity,
                'disruption_score': round(min(score, 1.0), 3),
                'notam_id': notam.get('id', ''),
                'description': (notam.get('iteme') or notam.get('itema') or '')[:200],
                'start': notam.get('startvalidity', ''),
                'end': notam.get('endvalidity', ''),
                'timestamp': now.isoformat(),
                'ttl': int(now.timestamp()) + 900,  # 15-min TTL
            }

    # Merge hardcoded closures (always active)
    hardcoded = load_hardcoded()
    for closure in hardcoded:
        if closure.get('status') != 'active':
            continue
        for iata in closure.get('iata_airports', []):
            if iata not in disruptions or disruptions[iata]['disruption_score'] < closure['severity_weight']:
                disruptions[iata] = {
                    'route': iata,
                    'airport_iata': iata,
                    'source': 'hardcoded',
                    'severity': closure['severity'],
                    'disruption_score': closure['severity_weight'],
                    'notam_id': closure['id'],
                    'description': closure['description'],
                    'start': closure.get('effective_since', ''),
                    'end': 'PERM',
                    'timestamp': now.isoformat(),
                    'ttl': int(now.timestamp()) + 900,
                }

    # Write to store
    for item in disruptions.values():
        local_store.put_item(TABLE_NAME, item, pk_field='route')

    total_notams = parse_success + parse_fallback
    pct = round(parse_success / total_notams * 100, 1) if total_notams > 0 else 0
    print(f"  Parsed: {parse_success} structured, {parse_fallback} keyword fallback ({pct}% structured)")
    print(f"  Active disruptions: {len(disruptions)} airports affected")

    for iata, d in sorted(disruptions.items()):
        print(f"    {iata}: {d['severity']} score={d['disruption_score']} ({d['source']})")


def lambda_handler(event, context):
    run()
    return {'statusCode': 200, 'body': json.dumps({'message': 'ok'})}


if __name__ == '__main__':
    run()
