"""
Record Session
Snapshots all relevant local_data JSON files every 30s.
Saves sequence to local_data/demo-sessions/session_{timestamp}/.
Run during a period with active disruption for best demo.
"""
import sys
import json
import time
import shutil
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from lib.config import LOCAL_DATA_DIR

TABLES_TO_SNAPSHOT = [
    'live_scores',
    'airport_congestion',
    'disruptions',
    'weather_cache',
    'carbon',
]

DEMO_DIR = LOCAL_DATA_DIR / 'demo-sessions'
SNAPSHOT_INTERVAL = 30  # seconds


def take_snapshot(session_dir, index):
    """Snapshot all tables into a single JSON file."""
    snapshot = {}
    for table in TABLES_TO_SNAPSHOT:
        path = LOCAL_DATA_DIR / f'{table}.json'
        if path.exists():
            snapshot[table] = json.loads(path.read_text())
        else:
            snapshot[table] = {}

    snapshot_path = session_dir / f'snapshot_{index:04d}.json'
    snapshot_path.write_text(json.dumps(snapshot, default=str))
    return snapshot_path


def run(duration_minutes=5, interval=SNAPSHOT_INTERVAL):
    """Record a demo session."""
    now = datetime.now(timezone.utc)
    session_id = f'session_{now.strftime("%Y%m%d_%H%M%S")}'
    session_dir = DEMO_DIR / session_id
    session_dir.mkdir(parents=True, exist_ok=True)

    total_snapshots = int(duration_minutes * 60 / interval)
    print(f"Recording session: {session_id}")
    print(f"  Duration: {duration_minutes} min, interval: {interval}s, snapshots: {total_snapshots}")
    print(f"  Output: {session_dir}")
    print()

    for i in range(total_snapshots):
        path = take_snapshot(session_dir, i)
        size = path.stat().st_size
        print(f"  Snapshot {i+1}/{total_snapshots}: {size:,} bytes")

        if i < total_snapshots - 1:
            time.sleep(interval)

    # Save session metadata
    meta = {
        'session_id': session_id,
        'start': now.isoformat(),
        'end': datetime.now(timezone.utc).isoformat(),
        'snapshots': total_snapshots,
        'interval_seconds': interval,
        'tables': TABLES_TO_SNAPSHOT,
    }
    (session_dir / 'metadata.json').write_text(json.dumps(meta, indent=2))

    print(f"\nSession recorded: {session_id} ({total_snapshots} snapshots)")
    return session_id


def lambda_handler(event, context):
    """Lambda version: take a single snapshot per invocation."""
    body = json.loads(event.get('body', '{}')) if isinstance(event.get('body'), str) else event
    session_id = body.get('session_id', f'session_{datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")}')
    session_dir = DEMO_DIR / session_id
    session_dir.mkdir(parents=True, exist_ok=True)

    existing = len(list(session_dir.glob('snapshot_*.json')))
    path = take_snapshot(session_dir, existing)

    return {
        'statusCode': 200,
        'body': json.dumps({
            'session_id': session_id,
            'snapshot_index': existing,
            'size_bytes': path.stat().st_size,
        })
    }


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description='Record a SkyPulse demo session')
    parser.add_argument('--duration', type=int, default=2, help='Duration in minutes')
    parser.add_argument('--interval', type=int, default=30, help='Snapshot interval in seconds')
    args = parser.parse_args()
    run(args.duration, args.interval)
