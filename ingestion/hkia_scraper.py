"""
HKIA Historical Flight Scraper
Scrapes 91 days of departure + arrival data from Hong Kong Airport's open API.
No API key needed. Returns gate, terminal, aisle, baggage belt, hall, stand, status.

Usage: python -m ingestion.hkia_scraper
Output: local_data/hkia_historical.json (~82K records)
"""
import json
import re
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from lib.config import LOCAL_DATA_DIR

BASE_URL = 'https://www.hongkongairport.com/flightinfo-rest/rest/flights/past'
HKT = timezone(timedelta(hours=8))
DAYS_BACK = 91


def _fetch_day(date_str, arrival=False):
    """Fetch one day of HKIA flight data."""
    params = f'date={date_str}&lang=en&cargo=false&arrival={"true" if arrival else "false"}'
    url = f'{BASE_URL}?{params}'
    req = urllib.request.Request(url, headers={'User-Agent': 'SkyPulse/1.0'})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode('utf-8'))
    except Exception as e:
        print(f'  Error fetching {date_str} {"arr" if arrival else "dep"}: {e}')
        return []


def _parse_status_time(status):
    """Extract actual time from status string like 'Dep 07:15' or 'At gate 14:30'."""
    match = re.search(r'(\d{2}:\d{2})', status or '')
    return match.group(1) if match else None


def _gate_area(gate):
    """Map gate number to concourse area."""
    if gate is None:
        return None
    gate = str(gate)
    try:
        num = int(re.sub(r'[^\d]', '', gate))
    except ValueError:
        return gate[0] if gate else None
    if num <= 9:
        return 'A'
    elif num <= 19:
        return 'B'
    elif num <= 29:
        return 'BC'
    elif num <= 39:
        return 'C'
    elif num <= 49:
        return 'D'
    elif num <= 59:
        return 'E'
    elif num <= 69:
        return 'G'
    elif num >= 200:
        return 'D'  # 200-series = Midfield Concourse / D gates
    return None


def _parse_flights(raw_data, date_str, is_arrival):
    """Parse raw HKIA API response into flat records."""
    records = []
    for day_block in raw_data:
        if not isinstance(day_block, dict):
            continue
        for flight in day_block.get('list', []):
            flight_info = flight.get('flight', [{}])
            if not flight_info:
                continue
            primary = flight_info[0]
            flight_no = primary.get('no', '').strip()
            carrier = primary.get('airline', '')

            scheduled_time = flight.get('time', '')
            status = flight.get('status', '')
            actual_time = _parse_status_time(status)

            # Compute delay
            delay_min = None
            if scheduled_time and actual_time:
                try:
                    sched = datetime.strptime(f'{date_str} {scheduled_time}', '%Y-%m-%d %H:%M')
                    actual = datetime.strptime(f'{date_str} {actual_time}', '%Y-%m-%d %H:%M')
                    diff = (actual - sched).total_seconds() / 60
                    if diff < -600:
                        diff += 1440  # crossed midnight
                    delay_min = round(diff)
                except ValueError:
                    pass

            dt = datetime.strptime(f'{date_str} {scheduled_time or "00:00"}', '%Y-%m-%d %H:%M')

            record = {
                'date': date_str,
                'flight_no': flight_no,
                'carrier': carrier,
                'scheduled_time': scheduled_time,
                'actual_time': actual_time,
                'status': status,
                'delay_minutes': delay_min,
                'is_arrival': is_arrival,
                'hour_of_day': dt.hour,
                'day_of_week': dt.weekday(),
                'is_weekend': dt.weekday() >= 5,
            }

            if is_arrival:
                record['origin'] = (flight.get('origin') or [''])[0] if isinstance(flight.get('origin'), list) else flight.get('origin', '')
                record['baggage_belt'] = flight.get('baggage')
                record['hall'] = flight.get('hall', '')
                record['stand'] = flight.get('stand', '')
                record['terminal'] = flight.get('terminal', '')
            else:
                dest = flight.get('destination', [])
                record['destination'] = dest[0] if isinstance(dest, list) and dest else str(dest)
                record['gate'] = flight.get('gate')
                record['gate_area'] = _gate_area(flight.get('gate'))
                record['terminal'] = flight.get('terminal', '')
                record['aisle'] = flight.get('aisle', '')

            # Codeshare flights
            record['codeshares'] = [f.get('no', '') for f in flight_info[1:]] if len(flight_info) > 1 else []

            records.append(record)
    return records


def run():
    """Scrape 91 days of HKIA data."""
    today = datetime.now(HKT).date()
    all_records = []

    print(f'Scraping HKIA historical data: {DAYS_BACK} days')
    print(f'Date range: {today - timedelta(days=DAYS_BACK)} to {today - timedelta(days=1)}')

    for days_ago in range(DAYS_BACK, 0, -1):
        date = today - timedelta(days=days_ago)
        date_str = date.strftime('%Y-%m-%d')

        # Fetch departures
        dep_raw = _fetch_day(date_str, arrival=False)
        dep_records = _parse_flights(dep_raw, date_str, is_arrival=False)

        # Fetch arrivals
        arr_raw = _fetch_day(date_str, arrival=True)
        arr_records = _parse_flights(arr_raw, date_str, is_arrival=True)

        all_records.extend(dep_records)
        all_records.extend(arr_records)

        total = len(dep_records) + len(arr_records)
        print(f'  {date_str}: {len(dep_records)} dep + {len(arr_records)} arr = {total}')

        # Be polite
        time.sleep(0.3)

    # Save
    LOCAL_DATA_DIR.mkdir(parents=True, exist_ok=True)
    output_path = LOCAL_DATA_DIR / 'hkia_historical.json'
    with open(output_path, 'w') as f:
        json.dump(all_records, f, indent=None)  # compact for speed

    dep_count = sum(1 for r in all_records if not r['is_arrival'])
    arr_count = sum(1 for r in all_records if r['is_arrival'])

    print(f'\nDone: {len(all_records)} total records')
    print(f'  Departures: {dep_count}')
    print(f'  Arrivals: {arr_count}')
    print(f'  Saved to {output_path} ({output_path.stat().st_size / 1024 / 1024:.1f} MB)')

    # Stats
    gates = set(r.get('gate_area') for r in all_records if r.get('gate_area'))
    carriers = set(r.get('carrier') for r in all_records)
    print(f'  Gate areas: {sorted(gates)}')
    print(f'  Carriers: {len(carriers)}')


def lambda_handler(event, context):
    """Lambda entry point — scrapes today's data only."""
    today = datetime.now(HKT).date()
    date_str = today.strftime('%Y-%m-%d')

    dep_raw = _fetch_day(date_str, arrival=False)
    arr_raw = _fetch_day(date_str, arrival=True)

    dep = _parse_flights(dep_raw, date_str, is_arrival=False)
    arr = _parse_flights(arr_raw, date_str, is_arrival=True)

    return {
        'statusCode': 200,
        'body': json.dumps({
            'date': date_str,
            'departures': len(dep),
            'arrivals': len(arr),
        })
    }


if __name__ == '__main__':
    run()
