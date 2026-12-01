"""
Local JSON file store — drop-in replacement for DynamoDB during development.
Each 'table' is a JSON file in local_data/.
Supports: get_item, put_item, query (simple key match), scan, batch_write.
Switch to DynamoDB by setting USE_AWS=true.
"""
import json
import os
import time
from pathlib import Path
from lib.config import LOCAL_DATA_DIR, USE_AWS

if not USE_AWS:
    LOCAL_DATA_DIR.mkdir(parents=True, exist_ok=True)

# Table-specific TTLs (seconds)
TABLE_TTLS = {
    'live_scores': 90,
    'weather_cache': 600,
    'airport_congestion': 90,
    'demand_signals': 172800,
    'aircraft_intel': 604800,
    'disruptions': 900,
}
DEFAULT_TTL = 600


def _table_path(table_name):
    return LOCAL_DATA_DIR / f'{table_name}.json'


def _load_table(table_name):
    path = _table_path(table_name)
    if path.exists():
        return json.loads(path.read_text())
    return {}


def _save_table(table_name, data):
    path = _table_path(table_name)
    path.write_text(json.dumps(data, indent=2, default=str))


def _convert_floats(obj):
    """Convert float values to Decimal for DynamoDB compatibility."""
    from decimal import Decimal
    if isinstance(obj, float):
        if obj != obj:  # NaN check
            return 0
        return Decimal(str(round(obj, 10)))
    elif isinstance(obj, dict):
        return {k: _convert_floats(v) for k, v in obj.items()}
    elif isinstance(obj, list):
        return [_convert_floats(v) for v in obj]
    return obj


def put_item(table_name, item, pk_field='id'):
    if USE_AWS:
        import boto3
        table = boto3.resource('dynamodb').Table(table_name)
        table.put_item(Item=_convert_floats(item))
        return

    data = _load_table(table_name)
    key = str(item.get(pk_field, item.get('flight_id', item.get('route', item.get('airport_iata', item.get('carrier', str(time.time())))))))
    if 'ttl' not in item:
        ttl_seconds = TABLE_TTLS.get(table_name, DEFAULT_TTL)
        item['ttl'] = int(time.time()) + ttl_seconds
    data[key] = item
    _save_table(table_name, data)


def get_item(table_name, key_value, pk_field='id'):
    if USE_AWS:
        import boto3
        table = boto3.resource('dynamodb').Table(table_name)
        resp = table.get_item(Key={pk_field: key_value})
        return resp.get('Item')

    data = _load_table(table_name)
    item = data.get(str(key_value))
    if item and item.get('ttl', float('inf')) < time.time():
        return None
    return item


def query(table_name, key_field, key_value, sort_field=None, sort_min=None, sort_max=None):
    if USE_AWS:
        import boto3
        from boto3.dynamodb.conditions import Key
        table = boto3.resource('dynamodb').Table(table_name)
        kce = Key(key_field).eq(key_value)
        if sort_field and sort_min and sort_max:
            kce = kce & Key(sort_field).between(sort_min, sort_max)
        resp = table.query(KeyConditionExpression=kce)
        return resp.get('Items', [])

    data = _load_table(table_name)
    now = time.time()
    results = []
    for item in data.values():
        if item.get(key_field) == key_value:
            if item.get('ttl', float('inf')) < now:
                continue
            if sort_field and sort_min and sort_max:
                val = item.get(sort_field, '')
                if not (sort_min <= val <= sort_max):
                    continue
            results.append(item)
    return results


def scan(table_name):
    if USE_AWS:
        import boto3
        table = boto3.resource('dynamodb').Table(table_name)
        resp = table.scan()
        return resp.get('Items', [])

    data = _load_table(table_name)
    now = time.time()
    return [item for item in data.values() if item.get('ttl', float('inf')) >= now]


def scan_as_dict(table_name, pk_field='id'):
    """Scan and return as dict keyed by pk_field. Used by API handlers."""
    items = scan(table_name)
    return {item.get(pk_field, str(i)): item for i, item in enumerate(items)}


def load_table_data(table_name, pk_field='id'):
    """Load a table as a dict — uses local JSON files or DynamoDB scan."""
    if USE_AWS:
        return scan_as_dict(table_name, pk_field)
    return _load_table(table_name)


def batch_write(table_name, items, pk_field='id'):
    if USE_AWS:
        import boto3
        table = boto3.resource('dynamodb').Table(table_name)
        with table.batch_writer() as batch:
            for item in items:
                batch.put_item(Item=_convert_floats(item))
        return

    data = _load_table(table_name)
    ttl_seconds = TABLE_TTLS.get(table_name, DEFAULT_TTL)
    for item in items:
        key = str(item.get(pk_field, item.get('flight_id', item.get('route', item.get('airport_iata', str(time.time()))))))
        if 'ttl' not in item:
            item['ttl'] = int(time.time()) + ttl_seconds
        data[key] = item
    _save_table(table_name, data)
