"""
GET /api/disruption
GET /api/disruption/<route>
Returns disruption data — all routes or a specific route.
Includes NOTAM severity, disruption score, path intersection status,
and Middle East rerouting info.
"""
import sys
import json
from pathlib import Path
from decimal import Decimal

sys.path.insert(0, str(Path(__file__).parent.parent))
from lib import local_store
from lib.config import DATA_DIR


class DecimalEncoder(json.JSONEncoder):
    def default(self, o):
        if isinstance(o, Decimal):
            return float(o)
        return super().default(o)


def lambda_handler(event, context):
    params = event.get('pathParameters', {}) or {}
    route = params.get('route')

    # Load all disruptions
    disruptions = local_store.scan('disruptions')

    # Load Middle East reroute info
    notam_path = DATA_DIR / 'notam_hardcoded.json'
    mideast_routes = set()
    mideast_delay = 0
    if notam_path.exists():
        notam_data = json.loads(notam_path.read_text())
        mideast_routes = set(notam_data.get('mideast_reroute_affected_routes', []))
        mideast_delay = notam_data.get('mideast_reroute_delay_minutes', 120)

    if route:
        # Single route lookup
        match = None
        for d in disruptions:
            if d.get('route') == route:
                match = d
                break

        if not match:
            # Check if route is affected by Middle East rerouting
            if route in mideast_routes:
                match = {
                    'route': route,
                    'source': 'reroute',
                    'severity': 'restricted_area',
                    'disruption_score': 0.4,
                    'description': f'Middle East airspace rerouting (+{mideast_delay // 60}h)',
                    'path_intersects': False,
                    'mideast_reroute': True,
                    'additional_minutes': mideast_delay,
                }
            else:
                return {
                    'statusCode': 200,
                    'headers': {'Content-Type': 'application/json', 'Access-Control-Allow-Origin': '*'},
                    'body': json.dumps({
                        'route': route,
                        'disruption_score': 0,
                        'severity': 'none',
                        'description': 'No active disruptions',
                    })
                }

        # Enrich with reroute info
        if route in mideast_routes and not match.get('mideast_reroute'):
            match['mideast_reroute'] = True
            match['additional_minutes'] = mideast_delay

        return {
            'statusCode': 200,
            'headers': {'Content-Type': 'application/json', 'Access-Control-Allow-Origin': '*'},
            'body': json.dumps(match, cls=DecimalEncoder)
        }

    # All disruptions
    result = []
    seen_routes = set()

    for d in disruptions:
        d_route = d.get('route', '')
        if d_route in mideast_routes:
            d['mideast_reroute'] = True
            d['additional_minutes'] = mideast_delay
        result.append(d)
        seen_routes.add(d_route)

    # Add reroute-only routes not already in disruptions
    for mr in mideast_routes:
        if mr not in seen_routes:
            result.append({
                'route': mr,
                'source': 'reroute',
                'severity': 'restricted_area',
                'disruption_score': 0.4,
                'description': f'Middle East airspace rerouting (+{mideast_delay // 60}h)',
                'mideast_reroute': True,
                'additional_minutes': mideast_delay,
            })

    # Sort by score descending
    result.sort(key=lambda x: -x.get('disruption_score', 0))

    return {
        'statusCode': 200,
        'headers': {'Content-Type': 'application/json', 'Access-Control-Allow-Origin': '*'},
        'body': json.dumps(result, cls=DecimalEncoder)
    }
