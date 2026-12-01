"""
GET /api/carbon/{route}
Reads from carbon data by route key.
Returns co2_equivalent_kg, vs_route_avg_pct, km_equivalent.
"""
import sys
import json
from pathlib import Path
from decimal import Decimal

sys.path.insert(0, str(Path(__file__).parent.parent))
from lib.config import LOCAL_DATA_DIR, USE_AWS
from lib import local_store


class DecimalEncoder(json.JSONEncoder):
    def default(self, o):
        if isinstance(o, Decimal):
            return float(o)
        return super().default(o)


def _load_carbon():
    if USE_AWS:
        return local_store.load_table_data('carbon', pk_field='route')
    path = LOCAL_DATA_DIR / 'carbon.json'
    if path.exists():
        return json.loads(path.read_text())
    return {}


def lambda_handler(event, context):
    path_params = event.get('pathParameters') or {}
    route = path_params.get('route', '') or path_params.get('id', '')

    if not route:
        return {'statusCode': 400, 'headers': {'Content-Type': 'application/json', 'Access-Control-Allow-Origin': '*'}, 'body': json.dumps({'error': 'Missing route'})}

    carbon_data = _load_carbon()
    carbon = carbon_data.get(route)

    if not carbon:
        return {
            'statusCode': 404,
            'headers': {'Content-Type': 'application/json', 'Access-Control-Allow-Origin': '*'},
            'body': json.dumps({'error': f'No carbon data for route {route}'})
        }

    return {
        'statusCode': 200,
        'headers': {'Content-Type': 'application/json', 'Access-Control-Allow-Origin': '*'},
        'body': json.dumps(carbon, cls=DecimalEncoder)
    }
