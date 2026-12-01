"""
POST /api/admin/replay
Loads demo session from local_data/demo-sessions/ (local) or S3 (AWS).
Writes snapshots to DynamoDB/local store offset to current time.
Admin Cognito group only (on AWS).
"""
import sys
import json
import os
from pathlib import Path
from datetime import datetime, timezone
from decimal import Decimal

sys.path.insert(0, str(Path(__file__).parent.parent))
from lib import local_store
from lib.config import LOCAL_DATA_DIR, USE_AWS


DEMO_DIR = LOCAL_DATA_DIR / 'demo-sessions'
S3_BUCKET = os.environ.get('DEMO_SESSIONS_BUCKET', 'skypulse-demo-sessions')


def _convert_floats(obj):
    """Convert floats to Decimal for DynamoDB."""
    if isinstance(obj, float):
        return Decimal(str(round(obj, 10)))
    elif isinstance(obj, dict):
        return {k: _convert_floats(v) for k, v in obj.items()}
    elif isinstance(obj, list):
        return [_convert_floats(v) for v in obj]
    return obj


def _list_sessions_s3():
    import boto3
    s3 = boto3.client('s3')
    resp = s3.list_objects_v2(Bucket=S3_BUCKET, Delimiter='/')
    return [p['Prefix'].rstrip('/') for p in resp.get('CommonPrefixes', [])]


def _load_snapshot_s3(session_id):
    import boto3
    s3 = boto3.client('s3')
    # List snapshots in session
    resp = s3.list_objects_v2(Bucket=S3_BUCKET, Prefix=f'{session_id}/snapshot_')
    keys = sorted([obj['Key'] for obj in resp.get('Contents', [])])
    if not keys:
        return None
    # Load first snapshot
    obj = s3.get_object(Bucket=S3_BUCKET, Key=keys[0])
    return json.loads(obj['Body'].read().decode('utf-8')), len(keys)


def lambda_handler(event, context):
    headers = {'Content-Type': 'application/json', 'Access-Control-Allow-Origin': '*'}

    # Verify admin group (defense-in-depth, API Gateway should also check)
    claims = event.get('requestContext', {}).get('authorizer', {}).get('claims', {})
    groups = claims.get('cognito:groups', '')
    if 'admin' not in groups:
        return {'statusCode': 403, 'headers': headers, 'body': json.dumps({'error': 'Admin access required'})}

    body = json.loads(event.get('body', '{}')) if event.get('body') else {}
    session_id = body.get('session_id', '')

    if not session_id:
        # List available sessions
        if USE_AWS:
            sessions = _list_sessions_s3()
        else:
            sessions = [d.name for d in DEMO_DIR.iterdir() if d.is_dir()] if DEMO_DIR.exists() else []
        return {
            'statusCode': 200,
            'headers': {'Content-Type': 'application/json', 'Access-Control-Allow-Origin': '*'},
            'body': json.dumps({'available_sessions': sessions})
        }

    # Load snapshot
    if USE_AWS:
        result = _load_snapshot_s3(session_id)
        if not result:
            return {
                'statusCode': 404,
                'headers': {'Content-Type': 'application/json', 'Access-Control-Allow-Origin': '*'},
                'body': json.dumps({'error': f'Session {session_id} not found in S3'})
            }
        snapshot, num_snapshots = result
    else:
        session_dir = DEMO_DIR / session_id
        if not session_dir.exists():
            return {
                'statusCode': 404,
                'headers': {'Content-Type': 'application/json', 'Access-Control-Allow-Origin': '*'},
                'body': json.dumps({'error': f'Session {session_id} not found'})
            }
        snapshots = sorted(session_dir.glob('snapshot_*.json'))
        if not snapshots:
            return {
                'statusCode': 404,
                'headers': {'Content-Type': 'application/json', 'Access-Control-Allow-Origin': '*'},
                'body': json.dumps({'error': 'Session has no snapshots'})
            }
        snapshot = json.loads(snapshots[0].read_text())
        num_snapshots = len(snapshots)

    # Write snapshot data to live tables
    now = datetime.now(timezone.utc)
    tables_loaded = 0

    for table_name, items in snapshot.items():
        if isinstance(items, dict):
            batch_items = []
            pk = 'id'
            for key, item in items.items():
                item['ttl'] = int(now.timestamp()) + 300
                pk = next((k for k in ['flight_id', 'airport_iata', 'route'] if k in item), 'id')
                batch_items.append(item)
            if batch_items:
                local_store.batch_write(table_name, batch_items, pk_field=pk)
            tables_loaded += 1

    return {
        'statusCode': 200,
        'headers': {'Content-Type': 'application/json', 'Access-Control-Allow-Origin': '*'},
        'body': json.dumps({
            'message': f'Replay started: {session_id}',
            'snapshots_available': num_snapshots,
            'tables_loaded': tables_loaded,
            'loaded_at': now.isoformat(),
        })
    }
