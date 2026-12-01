"""
GET /api/congestion
Reads all records from airport_congestion and live_scores.
Returns { airports: [...], flights: [...] } 
"""
import sys
import json
from pathlib import Path
from decimal import Decimal
from datetime import datetime

sys.path.insert(0, str(Path(__file__).parent.parent))
from lib import local_store
from lib.config import get_monitored_airports


class DecimalEncoder(json.JSONEncoder):
    def default(self, o):
        if isinstance(o, Decimal):
            return float(o)
        return super().default(o)


def lambda_handler(event, context):
    congestion_cache = local_store.scan('airport_congestion')
    live_scores = local_store.scan('live_scores')

    # If congestion aggregator hasn't run yet, build from live_scores safely
    if not congestion_cache:
        airports = get_monitored_airports()
        
        # Count flights per airport
        counts = {}
        for flight in live_scores:
            iata = flight.get('origin_iata', '')
            if iata:
                counts[iata] = counts.get(iata, 0) + 1

        airport_lookup = {a['iata']: a for a in airports}
        congestion_cache = []
        for iata, count in counts.items():
            ap = airport_lookup.get(iata, {})
            # Time-of-day aware historical average
            hour = datetime.now().hour
            if 6 <= hour <= 10 or 17 <= hour <= 21:
                hist_avg = 30 if count > 20 else 20  # peak hours
            elif 22 <= hour or hour <= 5:
                hist_avg = 10 if count > 20 else 8   # late night
            else:
                hist_avg = 20 if count > 20 else 12  # normal
            ratio = round(count / hist_avg, 2) if hist_avg > 0 else 0

            if ratio < 0.7:
                label = 'QUIET'
            elif ratio < 1.3:
                label = 'NORMAL'
            elif ratio < 1.8:
                label = 'BUSY'
            else:
                label = 'CONGESTED'

            # Try to derive top_cause from disruption data in live_scores
            top_cause = 'typical congestion'
            for flight in live_scores:
                if flight.get('origin_iata') == iata and flight.get('disruption', 'none') != 'none':
                    top_cause = flight.get('disruption_description') or flight.get('disruption') or 'disruption'
                    break

            congestion_cache.append({
                'airport_iata': iata,
                'name': ap.get('name', iata),
                'lat': ap.get('lat', 0),
                'lon': ap.get('lon', 0),
                'congestion_label': label,
                'congestion_ratio': ratio,
                'departure_count': count,
                'top_cause': top_cause,
            })
            
    # Purge extremely heavy ML columns from live_scores to keep payload lightweight for frontend map renderer
    flight_locations = []
    for f in live_scores:
        if f.get('latitude') and f.get('longitude'):
            flight_locations.append({
                'flight_id': f.get('flight_id'),
                'callsign': f.get('callsign'),
                'origin_iata': f.get('origin_iata'),
                'latitude': f.get('latitude'),
                'longitude': f.get('longitude'),
                'heading': f.get('heading', 0)
            })

    return {
        'statusCode': 200,
        'headers': {'Content-Type': 'application/json', 'Access-Control-Allow-Origin': '*'},
        'body': json.dumps({
            'airports': congestion_cache,
            'flights': flight_locations
        }, cls=DecimalEncoder)
    }
