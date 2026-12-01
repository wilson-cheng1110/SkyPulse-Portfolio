"""GET /api/aircraft — returns all aircraft intelligence data."""
import json
import sys
from pathlib import Path
from decimal import Decimal

sys.path.insert(0, str(Path(__file__).parent.parent))
from lib import local_store
from lib.config import LOCAL_DATA_DIR, USE_AWS


class DecimalEncoder(json.JSONEncoder):
    def default(self, o):
        if isinstance(o, Decimal):
            return float(o)
        return super().default(o)


def lambda_handler(event, context):
    if USE_AWS:
        data = local_store.load_table_data('aircraft_intel', pk_field='icao_aircraft_type')
    else:
        path = LOCAL_DATA_DIR / 'aircraft_intelligence.json'
        data = json.loads(path.read_text()) if path.exists() else {}

    return {
        'statusCode': 200,
        'headers': {'Content-Type': 'application/json', 'Access-Control-Allow-Origin': '*'},
        'body': json.dumps(data, cls=DecimalEncoder)
    }
