"""
Congestion Aggregator
Queries live_scores by origin airport (GSI on AWS, scan locally).
Groups by airport, counts departures in next 90 min, computes congestion
ratio vs historical average. Labels: QUIET/NORMAL/BUSY/CONGESTED.
Writes to airport_congestion (90s TTL). EventBridge: every 30 seconds.
"""
import sys
import json
import time
from datetime import datetime, timezone, timedelta
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from lib import local_store
from lib.config import get_monitored_airports

LIVE_SCORES_TABLE = 'live_scores'
CONGESTION_TABLE = 'airport_congestion'

CONGESTION_THRESHOLDS = [
    ('QUIET', 0, 0.7),
    ('NORMAL', 0.7, 1.3),
    ('BUSY', 1.3, 1.8),
    ('CONGESTED', 1.8, float('inf')),
]

CONGESTION_COLORS = {
    'QUIET': 'green',
    'NORMAL': 'amber',
    'BUSY': 'orange',
    'CONGESTED': 'red',
}

# Approximate historical average departures per 90-min window
HISTORICAL_AVG = {
    # Asia-Pacific — HKG hub and Pearl River Delta cluster
    'HKG': 70, 'CAN': 65, 'SZX': 50, 'MFM': 15,
    # Northeast Asia
    'NRT': 40, 'HND': 55, 'ICN': 45, 'TPE': 30, 'PEK': 60, 'PVG': 55,
    # Southeast Asia
    'SIN': 50, 'BKK': 45, 'KUL': 35, 'MNL': 40, 'CGK': 45, 'SGN': 35,
    # South Asia
    'DEL': 55, 'BOM': 50,
    # Oceania
    'SYD': 45, 'MEL': 40,
    # European long-haul endpoints
    'LHR': 65, 'CDG': 55, 'FRA': 55, 'AMS': 45, 'IST': 50,
    # Americas
    'JFK': 55, 'LAX': 60,
}

# Pearl River Delta cluster: shared airspace spillover effect
PRD_CLUSTER = {'HKG', 'CAN', 'SZX', 'MFM'}
DEFAULT_HIST_AVG = 20


def classify_congestion(ratio):
    """Return congestion label based on ratio vs historical average."""
    for label, low, high in CONGESTION_THRESHOLDS:
        if low <= ratio < high:
            return label
    return 'CONGESTED'


def compute_cause_breakdown(flights, weather_data, disruption_data):
    """Estimate cause breakdown for at-risk flights."""
    if not flights:
        return {'traffic': 100}

    causes = defaultdict(int)
    for flight in flights:
        origin = flight.get('origin_iata', '')

        # Check weather at origin
        wx = weather_data.get(origin, {})
        if isinstance(wx, dict) and float(wx.get('destination_weather_risk', 0)) > 0.2:
            causes['weather'] += 1

        # Check disruption
        dis = disruption_data.get(origin, {})
        if isinstance(dis, dict) and float(dis.get('disruption_score', 0)) > 0.3:
            if 'notam' in dis.get('source', '').lower() or 'ATC' in dis.get('description', ''):
                causes['ATC'] += 1
            else:
                causes['disruption'] += 1

    # Remaining attributed to general traffic
    total_attributed = sum(causes.values())
    if total_attributed < len(flights):
        causes['traffic'] = len(flights) - total_attributed

    # Convert to percentages
    total = sum(causes.values()) or 1
    return {k: round(v / total * 100) for k, v in causes.items()}


def run():
    """Main aggregation loop."""
    airports = get_monitored_airports()
    airport_lookup = {a['iata']: a for a in airports}

    # Load weather and disruption for cause analysis
    from lib.config import LOCAL_DATA_DIR
    weather_data = {}
    disruption_data = {}
    wx_path = LOCAL_DATA_DIR / 'weather_cache.json'
    dis_path = LOCAL_DATA_DIR / 'disruptions.json'
    if wx_path.exists():
        try:
            weather_data = json.loads(wx_path.read_text())
        except (json.JSONDecodeError, OSError):
            pass
    if dis_path.exists():
        try:
            disruption_data = json.loads(dis_path.read_text())
        except (json.JSONDecodeError, OSError):
            pass

    # Query live scores per airport via GSI (not scan)
    by_airport = defaultdict(list)
    total_flights = 0
    for ap in airports:
        iata = ap['iata']
        flights = local_store.query(LIVE_SCORES_TABLE, 'origin_iata', iata)
        if flights:
            by_airport[iata] = flights
            total_flights += len(flights)
    print(f"Processing {total_flights} live flights across {len(by_airport)} airports...")

    now = datetime.now(timezone.utc)
    results = []

    for airport in airports:
        iata = airport['iata']
        flights = by_airport.get(iata, [])
        departure_count = len(flights)

        hist_avg = HISTORICAL_AVG.get(iata, DEFAULT_HIST_AVG)
        congestion_ratio = round(departure_count / hist_avg, 2) if hist_avg > 0 else 0
        congestion_label = classify_congestion(congestion_ratio)

        # Cause breakdown
        causes = compute_cause_breakdown(flights, weather_data, disruption_data)
        top_cause = max(causes, key=causes.get) if causes else 'traffic'

        item = {
            'airport_iata': iata,
            'name': airport['name'],
            'lat': airport['lat'],
            'lon': airport['lon'],
            'congestion_label': congestion_label,
            'congestion_ratio': congestion_ratio,
            'departure_count': departure_count,
            'historical_avg': hist_avg,
            'top_cause': top_cause,
            'cause_breakdown': causes,
            'color': CONGESTION_COLORS[congestion_label],
            'timestamp': now.isoformat(),
            'ttl': int(now.timestamp()) + 90,
        }

        local_store.put_item(CONGESTION_TABLE, item, pk_field='airport_iata')
        results.append(item)

        if congestion_label in ('BUSY', 'CONGESTED'):
            cause_str = ', '.join(f'{k} {v}%' for k, v in sorted(causes.items(), key=lambda x: -x[1]))
            print(f"  {iata}: {congestion_label} ({congestion_ratio}x) "
                  f"{departure_count} flights — {cause_str}")

    # Pearl River Delta cluster spillover: if any PRD airport is BUSY/CONGESTED,
    # boost congestion ratio of sibling PRD airports (shared airspace effect)
    prd_results = {r['airport_iata']: r for r in results if r['airport_iata'] in PRD_CLUSTER}
    prd_stressed = any(r['congestion_label'] in ('BUSY', 'CONGESTED') for r in prd_results.values())
    if prd_stressed:
        for iata, r in prd_results.items():
            if r['congestion_label'] not in ('BUSY', 'CONGESTED'):
                # Boost by 10% of the max sibling congestion ratio
                max_sibling = max(
                    (s['congestion_ratio'] for s in prd_results.values() if s['airport_iata'] != iata),
                    default=1.0
                )
                boosted = round(r['congestion_ratio'] + max_sibling * 0.1, 2)
                r['congestion_ratio'] = boosted
                r['congestion_label'] = classify_congestion(boosted)
                r['color'] = CONGESTION_COLORS[r['congestion_label']]
                local_store.put_item(CONGESTION_TABLE, r, pk_field='airport_iata')

    quiet = sum(1 for r in results if r['congestion_label'] == 'QUIET')
    normal = sum(1 for r in results if r['congestion_label'] == 'NORMAL')
    busy = sum(1 for r in results if r['congestion_label'] == 'BUSY')
    congested = sum(1 for r in results if r['congestion_label'] == 'CONGESTED')
    print(f"Done: {quiet} quiet, {normal} normal, {busy} busy, {congested} congested")


def lambda_handler(event, context):
    run()
    return {'statusCode': 200, 'body': json.dumps({'message': 'ok'})}


if __name__ == '__main__':
    run()
