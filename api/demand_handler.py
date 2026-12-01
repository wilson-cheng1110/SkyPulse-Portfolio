"""
GET /api/demand/{route}
Reads from demand_signals by route key.
Returns load_factor, demand_label, booking_pace, trend.
"""
import sys
import json
from pathlib import Path
from decimal import Decimal

sys.path.insert(0, str(Path(__file__).parent.parent))
from lib import local_store


class DecimalEncoder(json.JSONEncoder):
    def default(self, o):
        if isinstance(o, Decimal):
            return float(o)
        return super().default(o)


def lambda_handler(event, context):
    path_params = event.get('pathParameters') or {}
    route = path_params.get('route', '') or path_params.get('id', '')

    if not route:
        return {'statusCode': 400, 'headers': {'Content-Type': 'application/json', 'Access-Control-Allow-Origin': '*'}, 'body': json.dumps({'error': 'Missing route'})}

    demand = local_store.get_item('demand_signals', route, pk_field='route')

    if not demand:
        # Return placeholder until Job 6 runs
        demand = {
            'route': route,
            'load_factor': 0.78,
            'demand_label': 'NORMAL',
            'booking_pace': 'steady',
            'trend': '+2% YoY',
            'note': 'Placeholder — run Job 6 to populate',
            'placeholder': True,
        }

    return {
        'statusCode': 200,
        'headers': {'Content-Type': 'application/json', 'Access-Control-Allow-Origin': '*'},
        'body': json.dumps(demand, cls=DecimalEncoder)
    }
